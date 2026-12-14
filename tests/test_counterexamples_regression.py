#!/usr/bin/env python3
"""Regression suite for all 13 proven counterexamples (C1-C13) from v3.2 audit."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
for p in (str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _cutmap  # noqa: E402
import _debreath  # noqa: E402
import _edl  # noqa: E402
import _geometry  # noqa: E402
import _timecode  # noqa: E402
import check_edl  # noqa: E402
import check_visual_quality  # noqa: E402
import deliver  # noqa: E402
import duration_plan  # noqa: E402
import edl_from_keep  # noqa: E402
import render  # noqa: E402
import render_gate  # noqa: E402
import review_inbox  # noqa: E402
import srt_export  # noqa: E402
import state_fingerprint  # noqa: E402
import timeline_derive  # noqa: E402


class CounterexampleRegressionTests(unittest.TestCase):
    def test_c1_rational_frame_quantization_matches_between_plan_and_render(self) -> None:
        # Previously dur=8.3, 16.1, 16.6 @ 30fps differed by 1 frame due to IEEE-754 +1 ULP.
        with tempfile.TemporaryDirectory() as td:
            edit = Path(td)
            ranges = [
                {"source": "S", "start": 0.0, "end": 8.3},
                {"source": "S", "start": 10.0, "end": 26.1},
                {"source": "S", "start": 30.0, "end": 46.6},
            ]
            (edit / "edl.json").write_text(
                json.dumps({"sources": {"S": "s.mp4"}, "ranges": ranges}),
                encoding="utf-8",
            )
            durations, rate = duration_plan.plan_durations(edit, fps=30.0)
            self.assertEqual(rate, 30.0)
            self.assertEqual(
                [round(d * 30) for d in durations],
                [249, 483, 498],
            )
            # And render_gate / render.py shared quantizer agrees on every tenth 0.1..29.9
            for tenth in range(1, 300):
                dur = round(tenth * 0.1, 4)
                f_q = _timecode.quantize_frames(dur, "30")
                tv = math.floor(float(_timecode.Fraction(f_q, _timecode.parse_rate_fraction("30"))) * 1000) / 1000
                self.assertGreaterEqual(tv + 1e-3, dur)
                self.assertEqual(f_q, round(dur * 30))

    def test_c2_chat_approval_and_feedback_are_physically_separated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "edit").mkdir()
            (proj / "review").mkdir()
            edl = proj / "edit" / "edl.json"
            edl.write_text('{"sources":{},"ranges":[]}', encoding="utf-8")
            (proj / "review" / "review-surface.json").write_text(
                '{"feedback":"review-submissions.json"}',
                encoding="utf-8",
            )
            (proj / "review" / "review_data.json").write_text(
                json.dumps({
                    "snapshot": "snap-1",
                    "sourceManifest": [{
                        "path": "edit/edl.json",
                        "sha256": state_fingerprint.sha256(edl),
                        "size": edl.stat().st_size,
                    }],
                    "binding": {"units": [{"unitId": "u1", "chapterId": "c1"}]},
                }),
                encoding="utf-8",
            )
            # 1) Pure feedback in review-submissions.json must NOT pass render_gate!
            (proj / "review" / "review-submissions.json").write_text(
                json.dumps({"records": [{"snapshot": "snap-1", "chapterId": "c1", "unitId": "u1", "text": "重做这一段"}]}),
                encoding="utf-8",
            )
            gate_before = render_gate.evaluate(proj, None, False)
            self.assertFalse(gate_before["ok"], "pure feedback must not unlock render_gate")

            # 2) record_chat_approval writes approvals.json (never review-submissions.json) and passes gate
            rep = render_gate.record_chat_approval(proj, "把第3镜改快后直接导出成片")
            self.assertTrue(rep["ok"], rep)
            self.assertTrue((proj / "review" / "approvals.json").is_file())

            # 3) review_inbox remains 100% green and unaffected
            inbox = review_inbox.import_submissions(proj)
            self.assertTrue(inbox["ok"], inbox)
            self.assertEqual(inbox["rejected"], [])
            self.assertEqual(len(inbox["imported"]), 1)

    def test_c3_state_fingerprint_tracks_frame_montage_and_cutmap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "edit").mkdir()
            (proj / "edit" / "edl.json").write_text('{"sources":{},"ranges":[]}', encoding="utf-8")
            (proj / "frame.json").write_text('{"canvas":{"w":1920,"h":1080}}', encoding="utf-8")
            (proj / "edit" / "montage-plan.json").write_text('{"shots":[]}', encoding="utf-8")
            (proj / "edit" / "cut-map.json").write_text('{"version":1,"cuts":[[1,2]]}', encoding="utf-8")
            h1 = state_fingerprint.source_digest(proj)

            (proj / "frame.json").write_text('{"canvas":{"w":1080,"h":1920}}', encoding="utf-8")
            h2 = state_fingerprint.source_digest(proj)
            self.assertNotEqual(h1, h2)

            (proj / "edit" / "montage-plan.json").write_text('{"shots":[{"id":"s1"}]}', encoding="utf-8")
            h3 = state_fingerprint.source_digest(proj)
            self.assertNotEqual(h2, h3)

            (proj / "edit" / "cut-map.json").write_text('{"version":1,"cuts":[[1,3]]}', encoding="utf-8")
            h4 = state_fingerprint.source_digest(proj)
            self.assertNotEqual(h3, h4)

    def test_c4_apply_selection_preserves_hook_order_nonneg_drops_punct_and_survives_broll(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            edit = Path(td)
            (edit / "transcripts").mkdir()
            (edit / "transcripts" / "SRC.json").write_text(json.dumps({
                "words": [
                    {"type": "word", "text": "A", "start": 0.02, "end": 0.40},
                    {"type": "word", "text": "B", "start": 0.42, "end": 0.48},
                    {"type": "word", "text": "C", "start": 0.50, "end": 1.00},
                    {"type": "word", "text": "，", "start": 1.50, "end": 1.80},
                    {"type": "word", "text": "D", "start": 5.00, "end": 6.00},
                ]
            }), encoding="utf-8")
            # Hook [5..6] first, then [0.02..0.40], [0.50..1.00], pure-punct [1.45..1.85], and speechless B-roll
            (edit / "edl.json").write_text(json.dumps({
                "sources": {"SRC": "/tmp/src.mp4", "BROLL": "/tmp/broll.mp4"},
                "ranges": [
                    {"source": "SRC", "start": 5.00, "end": 6.00, "reason": "hook"},
                    {"source": "SRC", "start": 0.02, "end": 0.40},
                    {"source": "SRC", "start": 0.50, "end": 1.00},
                    {"source": "SRC", "start": 1.45, "end": 1.85},
                    {"source": "BROLL", "start": 0.0, "end": 2.0, "speechless": True},
                ]
            }), encoding="utf-8")
            (edit / "selections.json").write_text(json.dumps({
                "words": [],
                "pauses": [],
                "restore": [{"src": "SRC", "start": 0.02, "end": 0.10}],
            }), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(INTERNAL / "apply_selection.py"), str(edit)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads((edit / "edl.json").read_text(encoding="utf-8"))["ranges"]
            # 1) Non-negative starts
            self.assertTrue(all(r["start"] >= 0.0 for r in out), out)
            # 2) Hook remains first!
            self.assertEqual(out[0]["start"], 5.00, out)
            # 3) Deleted 0.40..0.50 gap was NOT resurrected
            self.assertFalse(any(r["source"] == "SRC" and r["start"] <= 0.40 and r["end"] >= 0.50 for r in out), out)
            # 4) Punctuation-only sliver 1.45..1.85 was dropped
            self.assertFalse(any(r["source"] == "SRC" and abs(r["start"] - 1.45) < 0.01 for r in out), out)
            # 5) Speechless B-roll without transcript survived
            self.assertTrue(any(r["source"] == "BROLL" and r.get("speechless") for r in out), out)

    def test_c4_word_splice_allowed_by_check_edl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            edit = Path(td)
            (edit / "transcripts").mkdir()
            (edit / "transcripts" / "SRC.json").write_text(json.dumps({
                "words": [
                    {"type": "word", "text": "我们", "start": 0.50, "end": 0.90},
                    {"type": "word", "text": "就是", "start": 0.90, "end": 1.20},
                    {"type": "word", "text": "要做", "start": 1.20, "end": 1.70},
                ]
            }), encoding="utf-8")
            src = edit / "src.wav"
            # Generate 2.2s audio: silence [0..0.52], continuous speech-level tone [0.52..1.68], silence [1.68..2.2]
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                "-i", "sine=frequency=220:duration=2.2",
                "-af", "volume=enable='lt(t,0.52)+gt(t,1.68)':volume=0",
                "-ar", "48000", str(src),
            ], check=True)
            (edit / "edl.json").write_text(json.dumps({
                "sources": {"SRC": str(src)},
                "ranges": [
                    {"source": "SRC", "start": 0.50, "end": 0.90, "edgeKindEnd": "word-splice", "beat": "b1", "quote": "我们"},
                    {"source": "SRC", "start": 1.20, "end": 1.70, "edgeKindStart": "word-splice", "beat": "b1", "quote": "要做"},
                ],
            }), encoding="utf-8")
            rep = check_edl.check(edit)
            self.assertTrue(rep["ok"], rep["hard"])

    def test_c5_c6_geometry_disjoint_stage_and_fit_in_band_bounds(self) -> None:
        for person in (
            {"x": 0, "y": 0, "w": 1080, "h": 960},
            {"x": 100, "y": 0, "w": 880, "h": 700},
            {"x": 0, "y": 0, "w": 620, "h": 1080},
            {"x": 1300, "y": 0, "w": 620, "h": 1080},
        ):
            canvas = {"w": 1080, "h": 1920} if person["w"] >= 800 else {"w": 1920, "h": 1080}
            caption = {"x": 0, "y": canvas["h"] - 200, "w": canvas["w"], "h": 200}
            stage = _geometry.compute_stage_box(canvas, person, caption)
            self.assertFalse(_geometry.box_intersects(stage, person), (person, stage))
            self.assertFalse(_geometry.box_intersects(stage, caption), (caption, stage))
            self.assertGreater(stage["w"] * stage["h"], 0)
        with self.assertRaises(ValueError):
            _geometry.fit_in_band(1920, 1080, 1, 1080)

    def test_c7_c8_timeline_ordering_speechless_slot_and_srt_import_gaps(self) -> None:
        entries = [
            {"index": 0, "startMs": 1000, "endMs": 2000, "durationMs": 1000, "text": "A", "segment": 0,
             "sourceRange": [1.0, 2.0], "wordIndices": [0], "transcriptIndices": [0], "source": "S"},
            {"index": 1, "startMs": 3000, "endMs": 4000, "durationMs": 1000, "text": "B", "segment": 0,
             "sourceRange": [3.0, 4.0], "wordIndices": [1], "transcriptIndices": [1], "source": "S"},
            {"index": 2, "startMs": 5000, "endMs": 6000, "durationMs": 1000, "text": "C", "segment": 0,
             "sourceRange": [5.0, 6.0], "wordIndices": [2], "transcriptIndices": [2], "source": "S"},
        ]
        bad_grouping = {"chapters": [{"id": "c1", "steps": [
            {"id": "s1", "cueIndices": [0]},
            {"id": "s2", "cueIndices": [2]},
            {"id": "s3", "cueIndices": [1]},
        ]}]}
        with self.assertRaises(ValueError):
            timeline_derive.build_timeline(entries, bad_grouping, measured_total_ms=7000)

        # Shorter measured_total_ms must govern last step end (not stale max())
        ok_grouping = {"chapters": [{"id": "c1", "steps": [
            {"id": "intro", "speechless": True, "startMs": 0, "endMs": 800, "caption": ""},
            {"id": "s1", "cueIndices": [0]},
            {"id": "s2", "cueIndices": [1]},
        ]}]}
        tl, _ = timeline_derive.build_timeline(entries, ok_grouping, measured_total_ms=4200)
        steps = tl["chapters"][0]["steps"]
        self.assertEqual([s["id"] for s in steps], ["intro", "s1", "s2"])
        self.assertEqual(steps[-1]["endMs"], 4200)
        self.assertTrue(all(s["durationMs"] > 0 for s in steps))

        # C8: apply_import_gaps never overlaps adjacent cues
        cues = [{"start": 1.000, "end": 1.005, "line": "啊"}, {"start": 1.005, "end": 2.000, "line": "好的"}]
        srt_export.apply_import_gaps(cues)
        self.assertLessEqual(cues[0]["end"], cues[1]["start"])
        self.assertGreater(cues[0]["end"], cues[0]["start"])

    def test_c9_edl_from_keep_never_writes_inverted_range(self) -> None:
        smap = SimpleNamespace(runs=[(9.8, 10.2), (10.25, 10.6)])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "S.mp4"
            src.write_bytes(b"0")
            keeps = root / "keeps.json"
            keeps.write_text(json.dumps({
                "sources": {"S": "S.mp4"},
                "keeps": [{"source": "S", "start": 10.05, "end": 10.18}],
            }), encoding="utf-8")
            import unittest.mock as mock
            with mock.patch.object(edl_from_keep._silence, "measure", return_value=smap):
                rc = edl_from_keep.main_argv([str(keeps), "--edit-dir", str(root / "edit")]) if hasattr(edl_from_keep, "main_argv") else None
                if rc is None:
                    old_argv = sys.argv
                    try:
                        sys.argv = ["edl_from_keep.py", str(keeps), "--edit-dir", str(root / "edit")]
                        edl_from_keep.main()
                    finally:
                        sys.argv = old_argv
            edl = json.loads((root / "edit" / "edl.json").read_text(encoding="utf-8"))
            r0 = edl["ranges"][0]
            self.assertGreater(r0["end"], r0["start"])

    def test_c10_edl_measured_precedence_and_semantic_digest(self) -> None:
        blob = {
            "cut": {"durations": [1.0, 2.0], "total_s": 3.0, "edl_sha256": "abc", "fps": 30.0},
            "plan": {"durations": [1.0, 2.0], "total_s": 3.0, "edl_sha256": "abc", "fps": 30.0, "projected": True},
        }
        tag, _entry, how = _edl.select_render_record(blob, "abc", allow_projected=True)
        self.assertEqual(tag, "cut")
        self.assertEqual(how, "digest")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "edl.json"
            p.write_text(json.dumps({
                "sources": {"S": "/a/raw.mp4"},
                "ranges": [{"source": "S", "start": 0.0, "end": 2.0, "beat": "old-beat"}],
            }), encoding="utf-8")
            d1 = _edl.edl_digest(p)
            p.write_text(json.dumps({
                "sources": {"S": "/a/raw.mp4"},
                "ranges": [{"source": "S", "start": 0.0, "end": 2.0, "beat": "renamed-beat"}],
            }), encoding="utf-8")
            d2 = _edl.edl_digest(p)
            self.assertEqual(d1, d2, "cosmetic beat rename must not change edl_digest")
            p.write_text(json.dumps({
                "sources": {"S": "/a/raw.mp4"},
                "ranges": [{"source": "S", "start": 0.0, "end": 2.0, "speechless": True}],
            }), encoding="utf-8")
            d3 = _edl.edl_digest(p)
            self.assertNotEqual(d2, d3, "semantic field speechless must change edl_digest")

    def test_c11_cutmap_finiteness_and_zero_duration_cue_rejection(self) -> None:
        self.assertIsNone(_cutmap.limit_ms({"masterDuration": float("inf")}))
        probs = _cutmap.validate({"version": 1, "masterDuration": float("inf"), "cuts": [[1, 2]], "srt": {"source": "a", "film": "b"}}, ROOT, check_files=False)
        self.assertTrue(probs)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "src.srt"
            film = d / "film.srt"
            src.write_text("1\n00:00:10,500 --> 00:00:11,500\n吞没句\n\n", encoding="utf-8")
            film.write_text("1\n00:00:10,000 --> 00:00:10,000\n吞没句\n\n", encoding="utf-8")
            issues = _cutmap.verify_srt_pair(src, film, {"masterDuration": 20.0, "cuts": [[10.0, 12.0]]})
            self.assertTrue(issues, "swallowed zero-duration cue must fail verification")

    def test_c12_debreath_quiet_guard_and_text_anchor_safezone(self) -> None:
        sr = 48000
        t = np.arange(sr * 2, dtype=np.float64) / sr
        sig = (10 ** (-53 / 20)) * np.sqrt(2) * np.sin(2 * np.pi * 200 * t)
        pcm = (sig * 32767).astype(np.int16)
        out_pcm, stats = _debreath.debreath_samples(pcm, sr, adaptive=True)
        self.assertTrue(np.array_equal(out_pcm, pcm))
        self.assertEqual(stats.get("skipped_reason"), "no_speech_detected")

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;\n", encoding="utf-8")
            (proj / "remotion" / "src" / "Scene.tsx").write_text(
                'export const Scene = () => (\n'
                '  <svg width={1920} height={1080}>\n'
                '    <g transform="translate(640, 400)">\n'
                '      <text x={0} y={0} fontSize={20} textAnchor="middle">加速剪辑与嵌套变换不应触发正则误报</text>\n'
                '    </g>\n'
                '  </svg>\n'
                ');\n',
                encoding="utf-8",
            )
            rep = check_visual_quality.run_checks(proj)
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(rep["errors"], [], rep)

    def test_c13_deliver_overlapping_storyboard_shots_fail_fast(self) -> None:
        sb = {
            "totalSec": 6.0,
            "shots": [
                {"id": "s1", "kind": "footage", "startSec": 0.0, "endSec": 3.5},
                {"id": "s2", "kind": "footage", "startSec": 2.8, "endSec": 6.0},
            ],
        }
        with self.assertRaises(ValueError):
            deliver._storyboard_timeline_spans(sb, 6.0)


if __name__ == "__main__":
    unittest.main()
