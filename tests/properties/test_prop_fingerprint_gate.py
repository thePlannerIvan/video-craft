#!/usr/bin/env python3
"""Property tests for state_fingerprint sensitivity, render_gate blocking, and storyboard span overlaps."""
from __future__ import annotations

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

import deliver  # noqa: E402
import render_gate  # noqa: E402
import state_fingerprint  # noqa: E402
from properties import _prop  # noqa: E402


class FingerprintGatePropertyTests(unittest.TestCase):
    def test_state_fingerprint_detects_edits_to_any_tracked_plan_file(self) -> None:
        tracked = _prop.sampled_from((
            "frame.json",
            "edit/cut-map.json",
            "edit/edl.json",
            "storyboard.json",
            "edit/sfx-plan.json",
            "edit/subtitles.srt",
        ))
        gen = _prop.tuples(tracked, _prop.integers(1, 100000))

        def prop(case: tuple[str, int]) -> None:
            rel_target, nonce = case
            with tempfile.TemporaryDirectory() as td:
                proj = Path(td)
                (proj / "edit").mkdir()
                (proj / "frame.json").write_text('{"canvas":{"w":1920,"h":1080}}', encoding="utf-8")
                (proj / "edit/cut-map.json").write_text('{"version":1,"cuts":[[1,2]]}', encoding="utf-8")
                (proj / "edit/edl.json").write_text('{"sources":{},"ranges":[]}', encoding="utf-8")
                (proj / "storyboard.json").write_text('{"version":"storyboard/3","shots":[]}', encoding="utf-8")
                (proj / "edit/sfx-plan.json").write_text('{"events":[]}', encoding="utf-8")
                (proj / "edit/subtitles.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")

                d1 = state_fingerprint.source_digest(proj)
                snap1 = state_fingerprint.capture(proj)
                self.assertEqual(state_fingerprint.compare(snap1, snap1), [])

                target_path = proj / rel_target
                if rel_target.endswith(".srt"):
                    target_path.write_text(f"1\n00:00:00,000 --> 00:00:02,000\nhi-{nonce}\n", encoding="utf-8")
                else:
                    target_path.write_text(json.dumps({"nonce": nonce}), encoding="utf-8")

                d2 = state_fingerprint.source_digest(proj)
                snap2 = state_fingerprint.capture(proj)
                self.assertNotEqual(d1, d2)
                self.assertTrue(state_fingerprint.compare(snap1, snap2))

        _prop.forall(gen, prop, examples=25, name="state_fingerprint_sensitivity")

    def test_render_gate_rejects_feedback_only_stale_snapshot_and_drifted_source(self) -> None:
        gen = _prop.tuples(
            _prop.sampled_from(("no_review", "feedback_only", "wrong_snapshot", "drifted_browser", "valid_browser", "valid_chat")),
            _prop.text("abcdefghijklmnopqrstuvwxyz", min_size=5, max_size=12),
        )

        def prop(case: tuple[str, str]) -> None:
            mode, fb_text = case
            with tempfile.TemporaryDirectory() as td:
                proj = Path(td)
                (proj / "edit").mkdir()
                (proj / "review").mkdir()
                edl = proj / "edit" / "edl.json"
                edl.write_text('{"sources":{},"ranges":[]}', encoding="utf-8")
                (proj / "review" / "review-surface.json").write_text(
                    '{"feedback":"review-submissions.json"}', encoding="utf-8"
                )
                if mode == "no_review":
                    rep = render_gate.evaluate(proj, None, False)
                    self.assertFalse(rep["ok"])
                    return

                (proj / "review" / "review_data.json").write_text(json.dumps({
                    "snapshot": "snap-cur",
                    "sourceManifest": [{
                        "path": "edit/edl.json",
                        "sha256": state_fingerprint.sha256(edl),
                        "size": edl.stat().st_size,
                    }],
                }), encoding="utf-8")

                if mode == "feedback_only":
                    (proj / "review" / "review-submissions.json").write_text(
                        json.dumps({"records": [{"snapshot": "snap-cur", "chapterId": "c1", "text": fb_text}]}),
                        encoding="utf-8",
                    )
                    self.assertFalse(render_gate.evaluate(proj, None, False)["ok"])
                elif mode == "wrong_snapshot":
                    (proj / "review" / "approvals.json").write_text(
                        json.dumps({"records": [{"snapshot": "snap-old", "kind": "browser-approval"}]}),
                        encoding="utf-8",
                    )
                    self.assertFalse(render_gate.evaluate(proj, None, False)["ok"])
                elif mode == "drifted_browser":
                    rep = render_gate.record_browser_approval(proj)
                    self.assertTrue(rep["ok"])
                    edl.write_text('{"sources":{},"ranges":[{"start":0,"end":1,"source":"S"}]}', encoding="utf-8")
                    self.assertFalse(render_gate.evaluate(proj, None, False)["ok"])
                elif mode == "valid_browser":
                    rep = render_gate.record_browser_approval(proj)
                    self.assertTrue(rep["ok"])
                elif mode == "valid_chat":
                    edl.write_text('{"sources":{},"ranges":[{"start":0,"end":1,"source":"S"}]}', encoding="utf-8")
                    rep = render_gate.record_chat_approval(proj, f"修改第1镜后导出成片:{fb_text}")
                    self.assertTrue(rep["ok"])
                    # Subsequent drift after chat approval must block again
                    edl.write_text('{"sources":{},"ranges":[{"start":0,"end":2,"source":"S"}]}', encoding="utf-8")
                    self.assertFalse(render_gate.evaluate(proj, None, False)["ok"])

        _prop.forall(gen, prop, examples=25, name="render_gate_modes")

    def test_storyboard_timeline_spans_rejects_overlap_over_2ms_and_covers_contiguous(self) -> None:
        gen = _prop.tuples(
            _prop.floats(0.5, 4.0, decimals=3),
            _prop.floats(-1.0, 2.0, decimals=3),  # gap/overlap relative to shot1 end
            _prop.floats(0.5, 4.0, decimals=3),
        )

        def prop(case: tuple[float, float, float]) -> None:
            d1, delta, d2 = case
            s1_end = round(d1, 3)
            s2_start = round(max(0.0, s1_end + delta), 3)
            s2_end = round(s2_start + d2, 3)
            total = round(max(s2_end, s1_end) + 0.5, 3)
            sb = {
                "totalSec": total,
                "shots": [
                    {"id": "s1", "kind": "footage", "startSec": 0.0, "endSec": s1_end},
                    {"id": "s2", "kind": "motion", "startSec": s2_start, "endSec": s2_end},
                ],
            }
            if s2_start < s1_end - 0.002:
                with self.assertRaises(ValueError):
                    deliver._storyboard_timeline_spans(sb, total)
            else:
                spans = deliver._storyboard_timeline_spans(sb, total)
                self.assertTrue(spans)
                self.assertAlmostEqual(spans[0]["t0"], 0.0, places=4)
                self.assertAlmostEqual(spans[-1]["t1"], total, places=3)
                for i in range(len(spans) - 1):
                    self.assertLessEqual(abs(spans[i]["t1"] - spans[i + 1]["t0"]), 0.003)

        _prop.forall(gen, prop, examples=70, name="storyboard_span_overlap_gate")


if __name__ == "__main__":
    unittest.main()
