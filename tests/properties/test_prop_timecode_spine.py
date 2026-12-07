#!/usr/bin/env python3
"""Property tests for rational frame-grid quantization, timecode roundtrips, and timeline spine."""
from __future__ import annotations

from fractions import Fraction
import json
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

import _timecode  # noqa: E402
import duration_plan  # noqa: E402
import timeline_derive  # noqa: E402
from properties import _prop  # noqa: E402


class TimecodeSpinePropertyTests(unittest.TestCase):
    def test_timecode_format_parse_roundtrip(self) -> None:
        def prop(ms: int) -> None:
            for sep in (",", "."):
                formatted = _timecode.format_time(ms, sep=sep)
                self.assertEqual(_timecode.parse_time(formatted), ms)

        _prop.forall(_prop.gen_time_ms(0, 359_999_999), prop, examples=80, name="timecode_roundtrip")

    def test_quantize_frames_exact_ceil_and_duration_plan_agreement(self) -> None:
        gen = _prop.tuples(
            _prop.lists(_prop.floats(0.05, 18.0, decimals=3), min_size=1, max_size=5),
            _prop.gen_rational_fps(),
        )

        def prop(case: tuple[list[float], Fraction]) -> None:
            durs, rate = case
            rate_f = float(rate)
            with tempfile.TemporaryDirectory() as td:
                edit = Path(td)
                t = 0.0
                ranges = []
                for d in durs:
                    ranges.append({"source": "S", "start": round(t, 4), "end": round(t + d, 4)})
                    t += d + 0.5
                (edit / "edl.json").write_text(
                    json.dumps({"sources": {"S": "s.mp4"}, "ranges": ranges}),
                    encoding="utf-8",
                )
                planned, used_rate = duration_plan.plan_durations(edit, fps=rate_f)
                self.assertAlmostEqual(used_rate, rate_f, places=5)
                parsed_rate = _timecode.parse_rate_fraction(used_rate)
                for raw_d, p_d in zip(durs, planned):
                    f_q = _timecode.quantize_frames(raw_d, parsed_rate)
                    self.assertGreaterEqual(Fraction(f_q, 1) / parsed_rate, Fraction(str(round(raw_d, 6))))
                    if f_q > 1:
                        self.assertLess(Fraction(f_q - 1, 1) / parsed_rate, Fraction(str(round(raw_d, 6))))
                    expected_s = round(float(Fraction(f_q, 1) / parsed_rate), 6)
                    self.assertAlmostEqual(p_d, expected_s, places=6)

        _prop.forall(gen, prop, examples=60, name="rational_quantize_agreement")

    def test_timeline_spine_contiguous_positive_measured_priority_and_speechless(self) -> None:
        gen = _prop.tuples(
            _prop.lists(_prop.integers(250, 2000), min_size=2, max_size=6),
            _prop.booleans(),
            _prop.integers(100, 1200),
        )

        def prop(case: tuple[list[int], bool, int]) -> None:
            step_durs, include_speechless, tail_delta = case
            entries = []
            steps = []
            cur = 200 if not include_speechless else 600
            if include_speechless:
                steps.append({
                    "id": "intro",
                    "speechless": True,
                    "startMs": 0,
                    "endMs": 500,
                    "caption": "",
                })
            for idx, d in enumerate(step_durs):
                s_ms = cur
                e_ms = cur + d
                entries.append({
                    "index": idx,
                    "startMs": s_ms,
                    "endMs": e_ms,
                    "durationMs": d,
                    "text": f"词{idx}",
                    "segment": 0,
                    "sourceRange": [s_ms / 1000.0, e_ms / 1000.0],
                    "wordIndices": [idx],
                    "transcriptIndices": [idx],
                    "source": "S",
                })
                steps.append({"id": f"s{idx}", "cueIndices": [idx]})
                cur = e_ms + 80

            last_start = entries[-1]["startMs"]
            # Measured total strictly after last step start (both shorter and longer than raw end)
            measured_total = max(last_start + 50, entries[-1]["endMs"] - 100 + tail_delta)
            grouping = {"chapters": [{"id": "c1", "steps": steps}]}

            tl, dur_map = timeline_derive.build_timeline(entries, grouping, measured_total_ms=measured_total)
            out_steps = tl["chapters"][0]["steps"]

            self.assertEqual(tl["totalDurationMs"], measured_total)
            self.assertEqual(out_steps[-1]["endMs"], measured_total)
            self.assertEqual(dur_map["c1"], [st["durationMs"] for st in out_steps])
            if include_speechless:
                self.assertTrue(out_steps[0].get("speechless"))
                self.assertEqual(out_steps[0]["cueIndices"], [])

            for i, st in enumerate(out_steps):
                self.assertGreater(st["durationMs"], 0)
                self.assertEqual(st["durationMs"], st["endMs"] - st["startMs"])
                if i > 0:
                    self.assertEqual(out_steps[i - 1]["endMs"], st["startMs"])

        _prop.forall(gen, prop, examples=60, name="timeline_spine_contiguity")


if __name__ == "__main__":
    unittest.main()
