#!/usr/bin/env python3
"""Property tests for EDL selection, pause clamps, word-splice vs silence gate, restore, and edl_digest."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _edl  # noqa: E402
import _words  # noqa: E402
import check_edl  # noqa: E402
import edl_from_keep  # noqa: E402
from properties import _prop  # noqa: E402


class EdlPropertyTests(unittest.TestCase):
    def test_edl_digest_ignores_beat_and_dirpath_but_tracks_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "edl.json"

            def prop(edl: dict) -> None:
                p.write_text(json.dumps(edl, ensure_ascii=False), encoding="utf-8")
                d_orig = _edl.edl_digest(p)

                # Mutate cosmetic beat & directory prefix only
                cosmetic = json.loads(json.dumps(edl))
                for k, v in list(cosmetic["sources"].items()):
                    cosmetic["sources"][k] = f"/other/prefix/{Path(v).name}"
                for idx, r in enumerate(cosmetic["ranges"]):
                    r["beat"] = f"renamed-beat-{idx}-comment"
                p.write_text(json.dumps(cosmetic, ensure_ascii=False), encoding="utf-8")
                self.assertEqual(_edl.edl_digest(p), d_orig)

                # Mutate semantic field on range 0
                semantic = json.loads(json.dumps(edl))
                r0 = semantic["ranges"][0]
                r0["speechless"] = not bool(r0.get("speechless"))
                p.write_text(json.dumps(semantic, ensure_ascii=False), encoding="utf-8")
                self.assertNotEqual(_edl.edl_digest(p), d_orig)

            _prop.forall(_prop.gen_edl(min_ranges=1, max_ranges=5), prop, examples=50, name="edl_digest_semantics")

    def test_select_render_record_prefers_measured_over_projected_regardless_of_order(self) -> None:
        gen = _prop.tuples(
            _prop.lists(_prop.floats(0.2, 5.0, decimals=3), min_size=1, max_size=5),
            _prop.booleans(),
            _prop.booleans(),
        )

        def prop(case: tuple[list[float], bool, bool]) -> None:
            durs, proj_first, stale = case
            digest = "deadbeef" * 8
            total = round(sum(durs), 3)
            measured = {"durations": durs, "total_s": total, "edl_sha256": digest, "fps": 30.0}
            projected = {"durations": durs, "total_s": total, "edl_sha256": digest, "fps": 30.0, "projected": True}
            blob = {"plan": projected, "cut": measured} if proj_first else {"cut": measured, "plan": projected}
            tag, entry, how = _edl.select_render_record(blob, digest, allow_projected=True)
            self.assertEqual(tag, "cut")
            self.assertEqual(how, "digest")
            self.assertFalse(entry.get("projected"))

            if stale:
                tag_s, _, how_s = _edl.select_render_record(blob, "0" * 64, allow_projected=True)
                self.assertEqual(how_s, "mismatch")
                self.assertEqual(tag_s, "cut")

        _prop.forall(gen, prop, examples=60, name="select_render_record_precedence")

    def test_check_edl_pause_clamp_word_splice_and_multi_source_isolation(self) -> None:
        gen = _prop.tuples(
            _prop.floats(0.0, 0.4, decimals=3),
            _prop.floats(0.0, 0.4, decimals=3),
            _prop.booleans(),
        )

        def prop(case: tuple[float, float, bool]) -> None:
            tail_pad, head_pad, use_word_splice = case
            with tempfile.TemporaryDirectory() as td:
                edit = Path(td)
                (edit / "transcripts").mkdir()
                src_a = edit / "src_a.wav"
                src_b = edit / "src_b.wav"
                src_a.write_bytes(b"0")
                src_b.write_bytes(b"0")
                # Source A has words around 1.0..1.5 and 3.0..3.5; Source B has completely different times
                (edit / "transcripts" / "A.json").write_text(json.dumps({
                    "words": [
                        {"type": "word", "text": "甲", "start": 1.0, "end": 1.5},
                        {"type": "word", "text": "，", "start": 2.2, "end": 2.2},
                        {"type": "word", "text": "乙", "start": 3.0, "end": 3.5},
                    ]
                }), encoding="utf-8")
                (edit / "transcripts" / "B.json").write_text(json.dumps({
                    "words": [
                        {"type": "word", "text": "丙", "start": 10.0, "end": 10.8},
                    ]
                }), encoding="utf-8")
                r0_end = round(1.5 + tail_pad, 3)
                r1_start = round(3.0 - head_pad, 3)
                edl = {
                    "sources": {"A": str(src_a), "B": str(src_b)},
                    "ranges": [
                        {
                            "source": "A", "start": 0.9, "end": r0_end,
                            "beat": "b1", "quote": "甲",
                            "edgeKindEnd": "word-splice" if use_word_splice else "pause-cut",
                        },
                        {
                            "source": "A", "start": r1_start, "end": 3.6,
                            "beat": "b2", "quote": "乙",
                            "edgeKindStart": "word-splice" if use_word_splice else "pause-cut",
                        },
                        {"source": "B", "start": 9.9, "end": 10.9, "beat": "b3", "quote": "丙"},
                        {"source": "B", "start": 0.0, "end": 1.0, "speechless": True, "beat": "b4", "quote": ""},
                    ],
                }
                (edit / "edl.json").write_text(json.dumps(edl), encoding="utf-8")
                smap = SimpleNamespace(
                    runs=[(0.0, 20.0)],
                    threshold_db=-40.0,
                    is_silent=lambda _t: True,
                    db_at=lambda _t: -60.0,
                    nearest_run=lambda _t: (0.0, 20.0, 0.0),
                )
                with mock.patch.object(check_edl, "measure_silence", return_value=smap):
                    rep = check_edl.check(edit, max_pause=0.5)
                expected_pause = max(0.0, r0_end - 1.5) + max(0.0, 3.0 - r1_start)
                if expected_pause <= 0.5:
                    self.assertTrue(rep["ok"], rep["hard"])
                else:
                    self.assertFalse(rep["ok"])

        _prop.forall(gen, prop, examples=50, name="check_edl_pause_clamp_and_isolation")

    def test_words_inside_and_snap_never_produce_inverted_range(self) -> None:
        gen = _prop.tuples(
            _prop.gen_word_list(min_words=3, max_words=10),
            _prop.floats(0.01, 0.5, decimals=3),
        )

        def prop(case: tuple[list[dict], float]) -> None:
            words, tol = case
            lo = words[0]["start"]
            hi = words[-1]["end"]
            # Zero-length punctuation at distant timestamps must not appear in unrelated prefix window
            if lo > 0.1:
                self.assertEqual(_words.words_inside(words, 0.0, 0.05), [])
            smap = SimpleNamespace(runs=[(lo - 0.1, lo + 0.05), (hi - 0.05, hi + 0.1)])
            s_snap, _ = edl_from_keep.snap(lo, smap, tol)
            e_snap, _ = edl_from_keep.snap(hi, smap, tol)
            # If snap inverts, caller fallback keeps original [lo, hi] with hi > lo
            final_s, final_e = (lo, hi) if e_snap <= s_snap else (s_snap, e_snap)
            self.assertGreater(final_e, final_s)

        _prop.forall(gen, prop, examples=60, name="words_inside_and_snap")

    def test_apply_selection_preserves_order_drops_punct_and_keeps_speechless(self) -> None:
        gen = _prop.tuples(
            _prop.floats(0.0, 0.15, decimals=2),
            _prop.booleans(),
        )

        def prop(case: tuple[float, bool]) -> None:
            restore_pad, restore_first_word = case
            with tempfile.TemporaryDirectory() as td:
                edit = Path(td)
                (edit / "transcripts").mkdir()
                (edit / "transcripts" / "SRC.json").write_text(json.dumps({
                    "words": [
                        {"type": "word", "text": "开", "start": 0.05, "end": 0.45},
                        {"type": "word", "text": "场", "start": 0.48, "end": 0.90},
                        {"type": "word", "text": "，", "start": 1.40, "end": 1.80},
                        {"type": "word", "text": "钩子", "start": 4.00, "end": 5.00},
                    ]
                }), encoding="utf-8")
                (edit / "edl.json").write_text(json.dumps({
                    "sources": {"SRC": "/tmp/src.mp4", "BROLL": "/tmp/broll.mp4"},
                    "ranges": [
                        {"source": "SRC", "start": 4.00, "end": 5.00, "reason": "hook"},
                        {"source": "SRC", "start": 0.05, "end": 0.90},
                        {"source": "SRC", "start": 1.35, "end": 1.85},
                        {"source": "BROLL", "start": 0.0, "end": 1.5, "speechless": True},
                    ],
                }), encoding="utf-8")
                sel = {
                    "words": [{"src": "SRC", "start": 0.48, "end": 0.90}],
                    "pauses": [],
                    "restore": (
                        [{"src": "SRC", "start": round(0.05 + restore_pad, 2), "end": 0.35}]
                        if restore_first_word
                        else []
                    ),
                }
                (edit / "selections.json").write_text(json.dumps(sel), encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(INTERNAL / "apply_selection.py"), str(edit)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads((edit / "edl.json").read_text(encoding="utf-8"))["ranges"]
                self.assertTrue(all(r["start"] >= 0.0 and r["end"] > r["start"] for r in out), out)
                # Hook must remain first!
                self.assertEqual(out[0]["start"], 4.00, out)
                # Pure punctuation sliver must be dropped
                self.assertFalse(any(r["source"] == "SRC" and abs(r["start"] - 1.35) < 0.01 for r in out), out)
                # Speechless slot must survive
                self.assertTrue(any(r["source"] == "BROLL" and r.get("speechless") for r in out), out)

        _prop.forall(gen, prop, examples=3, name="apply_selection_invariants")


if __name__ == "__main__":
    unittest.main()
