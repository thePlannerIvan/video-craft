#!/usr/bin/env python3
"""Property tests for Cut-Map time mapping, finiteness validation, and SRT import gap clamping."""
from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _cutmap  # noqa: E402
import _timecode  # noqa: E402
import srt_export  # noqa: E402
from properties import _prop  # noqa: E402


class CutmapSrtPropertyTests(unittest.TestCase):
    def test_cutmap_remap_is_monotone_1_lipschitz_and_bounded(self) -> None:
        gen = _prop.tuples(
            _prop.gen_cut_map_and_srt(min_cues=2, max_cues=6),
            _prop.integers(0, 120_000),
            _prop.integers(0, 120_000),
        )

        def prop(case: tuple[dict, int, int]) -> None:
            data, t_raw1, t_raw2 = case
            a, b = sorted((t_raw1, t_raw2))
            cuts = _cutmap.cuts_ms(data)
            limit = _cutmap.film_limit_ms(data)
            self.assertIsNotNone(limit)
            assert limit is not None
            ma = _cutmap.remap_ms(a, cuts)
            mb = _cutmap.remap_ms(b, cuts)
            self.assertGreaterEqual(ma, 0)
            self.assertGreaterEqual(mb, ma)
            self.assertLessEqual(mb - ma, b - a)

            # remap_cue keeps bounds and non-inverted order
            for cue in data["cues"]:
                s_ms = int(round(cue["start"] * 1000))
                e_ms = int(round(cue["end"] * 1000))
                rs, re = _cutmap.remap_cue(s_ms, e_ms, cuts, limit)
                self.assertGreaterEqual(rs, 0)
                self.assertLessEqual(rs, re)
                self.assertLessEqual(re, limit)

        _prop.forall(gen, prop, examples=70, name="cutmap_monotone_1_lipschitz")

    def test_cutmap_rejects_non_finite_and_swallowed_cues(self) -> None:
        bad_vals = _prop.sampled_from((float("inf"), float("-inf"), float("nan"), -1.0, 0.0))

        def prop(bad: float) -> None:
            payload = {
                "version": 1,
                "masterDuration": bad,
                "cuts": [[0.5, 1.0]],
                "srt": {"source": "a.srt", "film": "b.srt"},
            }
            self.assertIsNone(_cutmap.limit_ms(payload))
            probs = _cutmap.validate(payload, ROOT, check_files=False)
            self.assertTrue(probs)

            if not math.isfinite(bad):
                payload2 = {
                    "version": 1,
                    "masterDuration": 20.0,
                    "cuts": [[1.0, bad]],
                    "srt": {"source": "a.srt", "film": "b.srt"},
                }
                self.assertTrue(_cutmap.validate(payload2, ROOT, check_files=False))

        _prop.forall(bad_vals, prop, examples=30, name="cutmap_non_finite_rejection")

    def test_verify_srt_pair_accepts_exact_remap_and_rejects_swallowed_cues(self) -> None:
        def prop(data: dict) -> None:
            cuts = _cutmap.cuts_ms(data)
            limit = _cutmap.film_limit_ms(data)
            assert limit is not None
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                src = d / "src.srt"
                film = d / "film.srt"
                src_lines = []
                film_lines = []
                any_swallowed = False
                for idx, cue in enumerate(data["cues"], start=1):
                    s0 = int(round(cue["start"] * 1000))
                    e0 = int(round(cue["end"] * 1000))
                    s1, e1 = _cutmap.remap_cue(s0, e0, cuts, limit)
                    if e0 > s0 and e1 <= s1:
                        any_swallowed = True
                    src_lines.append(
                        f"{idx}\n{_timecode.format_time(s0)} --> {_timecode.format_time(e0)}\n{cue['text']}\n"
                    )
                    film_lines.append(
                        f"{idx}\n{_timecode.format_time(s1)} --> {_timecode.format_time(e1)}\n{cue['text']}\n"
                    )
                src.write_text("\n".join(src_lines), encoding="utf-8")
                film.write_text("\n".join(film_lines), encoding="utf-8")
                issues = _cutmap.verify_srt_pair(src, film, data)
                if any_swallowed:
                    self.assertTrue(issues)
                else:
                    self.assertEqual(issues, [])

        _prop.forall(_prop.gen_cut_map_and_srt(min_cues=2, max_cues=6), prop, examples=45, name="verify_srt_pair")

    def test_apply_import_gaps_prevents_overlap_and_preserves_starts_and_order(self) -> None:
        gen = _prop.lists(
            _prop.tuples(
                _prop.floats(0.05, 1.5, decimals=3),  # step to next start
                _prop.floats(0.002, 2.0, decimals=3),  # raw duration (can exceed step)
            ),
            min_size=2,
            max_size=12,
        )

        def prop(deltas: list[tuple[float, float]]) -> None:
            cues = []
            t = 0.0
            for idx, (step, raw_dur) in enumerate(deltas):
                start = round(t, 3)
                end = round(start + raw_dur, 3)
                cues.append({"start": start, "end": end, "line": f"台词{idx}"})
                t = round(start + max(0.02, step), 3)

            orig_starts = [c["start"] for c in cues]
            orig_lines = [c["line"] for c in cues]
            last_end_before = cues[-1]["end"]

            srt_export.apply_import_gaps(cues)

            self.assertEqual([c["start"] for c in cues], orig_starts)
            self.assertEqual([c["line"] for c in cues], orig_lines)
            self.assertEqual(cues[-1]["end"], last_end_before)
            for i in range(len(cues) - 1):
                self.assertGreater(cues[i]["end"], cues[i]["start"])
                self.assertLessEqual(cues[i]["end"], cues[i + 1]["start"] + 1e-9)

        _prop.forall(gen, prop, examples=70, name="apply_import_gaps_non_overlap")


if __name__ == "__main__":
    unittest.main()
