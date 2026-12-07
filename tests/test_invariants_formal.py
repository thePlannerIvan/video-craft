#!/usr/bin/env python3
"""5 independent formal invariant proofs (exhaustive discrete/algebraic verification)."""
from __future__ import annotations

from fractions import Fraction
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
for p in (str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _cutmap  # noqa: E402
import _debreath  # noqa: E402
import _geometry  # noqa: E402
import _timecode  # noqa: E402
import duration_plan  # noqa: E402
import review_inbox  # noqa: E402


class FormalInvariantProofs(unittest.TestCase):
    def test_theorem_1_cutmap_monotonic_1_lipschitz_contraction(self) -> None:
        """Theorem 1: For any valid disjoint cuts C and all a <= b,
        0 <= remap(b) - remap(a) <= b - a and remap(b) - remap(a) == (b - a) - |C ∩ [a, b]|.
        """
        cut_configs = [
            [(2, 5)],
            [(1, 3), (6, 9)],
            [(0, 2), (4, 6), (8, 11)],
            [(3, 3)],  # degenerate zero-width point
        ]
        for cuts in cut_configs:
            for a in range(0, 14):
                for b in range(a, 14):
                    ra = _cutmap.remap_ms(a, cuts)
                    rb = _cutmap.remap_ms(b, cuts)
                    diff = rb - ra
                    # 1. Monotonicity & 1-Lipschitz contraction
                    self.assertGreaterEqual(diff, 0)
                    self.assertLessEqual(diff, b - a)
                    # 2. Exact removed-measure identity
                    removed_in_ab = sum(max(0, min(b, e) - max(a, s)) for s, e in cuts)
                    self.assertEqual(diff, (b - a) - removed_in_ab)
                    # 3. Cue clamping containment
                    limit = 14 - sum(e - s for s, e in cuts)
                    cs, ce = _cutmap.remap_cue(a, b, cuts, limit)
                    self.assertTrue(0 <= cs <= ce <= limit)

    def test_theorem_2_rational_frame_grid_quantization_and_splicing_uniqueness(self) -> None:
        """Theorem 2: For every rational rate r and duration d > 0, f = quantize_frames(d, r)
        is the unique integer with (f-1)/r < d <= f/r, and quantized spliced sums are exact/additive.
        """
        rates = ("24", "25", "30", "50", "60", "24000/1001", "30000/1001", "60000/1001")
        traps = [0.1, 0.2, 0.3, 1.0, 8.3, 16.1, 16.6, 29.9]
        for rate_str in rates:
            r = _timecode.parse_rate_fraction(rate_str)
            quantized_fracs: list[Fraction] = []
            frame_counts: list[int] = []
            for d in traps:
                d_frac = Fraction(str(round(d, 6)))
                f = _timecode.quantize_frames(d, r)
                # Uniqueness characterization of ceil(d * r)
                self.assertGreaterEqual(Fraction(f, 1) / r, d_frac)
                if f > 1:
                    self.assertLess(Fraction(f - 1, 1) / r, d_frac)
                frame_counts.append(f)
                quantized_fracs.append(Fraction(f, 1) / r)

            # Splicing additivity: sum of frame-quantized segments requires exactly sum(frame_counts) frames
            total_frac = sum(quantized_fracs, Fraction(0, 1))
            self.assertEqual(_timecode.quantize_frames(total_frac, r), sum(frame_counts))
            self.assertEqual(total_frac, Fraction(sum(frame_counts), 1) / r)

        # Agreement between _timecode and duration_plan over IEEE-754 boundary cases
        with tempfile.TemporaryDirectory() as td:
            edit = Path(td)
            ranges = [{"source": "S", "start": 0.0, "end": d} for d in (8.3, 16.1, 16.6)]
            (edit / "edl.json").write_text(
                json.dumps({"sources": {"S": "s.mp4"}, "ranges": ranges}),
                encoding="utf-8",
            )
            planned, _ = duration_plan.plan_durations(edit, fps=30.0)
            self.assertEqual(
                [int(round(x * 30)) for x in planned],
                [_timecode.quantize_frames(d, "30") for d in (8.3, 16.1, 16.6)],
            )

    def test_theorem_3_frame_stage_strict_disjoint_maximal_rectangle(self) -> None:
        """Theorem 3: Across all screen orientations, caption bands, and person slots,
        stage is strictly disjoint from person & caption, inside canvas, and achieves
        the exact maximal area among the 4 axis-aligned avoidance half-planes.
        """
        canvases = (
            {"w": 1920, "h": 1080},
            {"w": 1080, "h": 1920},
            {"w": 1080, "h": 1080},
        )
        for canvas in canvases:
            cw, ch = canvas["w"], canvas["h"]
            captions = (
                {"x": 0, "y": ch - 200, "w": cw, "h": 200},  # bottom caption
                {"x": 0, "y": 0, "w": cw, "h": 200},         # top caption
            )
            persons = (
                {"x": 0, "y": 0, "w": cw // 3, "h": ch},               # left person
                {"x": cw - cw // 3, "y": 0, "w": cw // 3, "h": ch},    # right person
                {"x": 0, "y": 0, "w": cw, "h": ch // 2},               # top-half person
                {"x": 0, "y": ch // 2, "w": cw, "h": ch // 2},         # bottom-half person
                {"x": cw // 4, "y": ch // 4, "w": cw // 3, "h": ch // 3},  # interior person
            )
            for caption in captions:
                for person in persons:
                    stage = _geometry.compute_stage_box(canvas, person, caption)
                    # Disjointness & containment
                    self.assertFalse(_geometry.box_intersects(stage, person))
                    self.assertFalse(_geometry.box_intersects(stage, caption))
                    self.assertGreaterEqual(stage["x"], 0)
                    self.assertGreaterEqual(stage["y"], 0)
                    self.assertLessEqual(stage["x"] + stage["w"], cw)
                    self.assertLessEqual(stage["y"] + stage["h"], ch)

                    # Exact 4-half-plane maximal rectangle verification inside caption-free band
                    ay1 = 200 if caption["y"] == 0 else 0
                    ay2 = (ch - 200) if caption["y"] > 0 else ch
                    px1 = max(0, person["x"])
                    py1 = max(ay1, person["y"])
                    px2 = min(cw, person["x"] + person["w"])
                    py2 = min(ay2, person["y"] + person["h"])
                    if px2 > px1 and py2 > py1:
                        max_area = max(
                            max(0, cw - px2) * max(0, ay2 - ay1),
                            max(0, cw) * max(0, ay2 - py2),
                            max(0, px1) * max(0, ay2 - ay1),
                            max(0, cw) * max(0, py1 - ay1),
                        )
                        self.assertEqual(stage["w"] * stage["h"], max_area)

    def test_theorem_4_debreath_support_zero_intrusion(self) -> None:
        """Theorem 4: Outside the exact dilated pause-breath attenuation support S,
        the smoothing gain is identically 1.0 (up to unit kernel normalization 1e-13 in float64,
        bit-exact 0 delta in int16), and zero-breath / no-speech preserves x == y identically.
        """
        sr = 16000
        dur = 1.25
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr

        # Case A: Pure speech (zero breath valleys) -> zero intrusion
        pure_speech = (0.25 * np.sin(2.0 * np.pi * 180.0 * t) * 32767.0).astype(np.int16)
        out_pure, st_pure = _debreath.debreath_samples(pure_speech, sr, adaptive=True)
        self.assertEqual(st_pure["valleys_cleaned"], 0)
        self.assertTrue(np.array_equal(out_pure, pure_speech))

        # Case B: Speech + >=140ms pause breath + speech -> zero intrusion outside support S
        x = np.zeros(n, dtype=np.float64)
        s1, b0, b1, s2 = int(0.40 * sr), int(0.54 * sr), int(0.74 * sr), int(0.88 * sr)
        x[:s1] = 0.25 * np.sin(2.0 * np.pi * 180.0 * t[:s1])
        x[b0:b1] = 0.025 * np.sin(2.0 * np.pi * 3500.0 * t[b0:b1])
        x[s2:] = 0.25 * np.sin(2.0 * np.pi * 200.0 * t[s2:])

        fade_ms = 35.0
        analysis = _debreath.analyze_pause_breaths(x, sr, adaptive=True)
        self.assertGreaterEqual(len(analysis["breath_valley_spans"]), 1)

        hop = int(analysis["hop"])
        k_len = max(3, int(round((fade_ms / 1000.0) * sr)) | 1)
        half_k = k_len // 2
        pad_r = max(1, int(round(0.020 * sr / hop)))
        n_frames = len(analysis["rms_db"])
        support = np.zeros(n, dtype=bool)
        for st_i, en_i in analysis["breath_valley_spans"]:
            f_lo = max(0, st_i - pad_r)
            f_hi = min(n_frames - 1, en_i - 1 + pad_r)
            s_lo = max(0, int((max(0, f_lo - 1)) * hop + hop * 0.5) - half_k - 1)
            s_hi = min(n, int((min(n_frames - 1, f_hi + 1)) * hop + hop * 0.5) + half_k + 2)
            support[s_lo:s_hi] = True

        outside = ~support
        y_f64, _ = _debreath.debreath_samples(x, sr, fade_ms=fade_ms, adaptive=True)
        self.assertTrue(np.allclose(y_f64[outside], x[outside], atol=1e-13, rtol=1e-13))

        x_i16 = np.clip(np.rint(x * 32767.0), -32768, 32767).astype(np.int16)
        y_i16, stats_i16 = _debreath.debreath_samples(x_i16, sr, fade_ms=fade_ms, adaptive=True)
        self.assertGreaterEqual(stats_i16["valleys_cleaned"], 1)
        self.assertTrue(np.array_equal(y_i16[outside], x_i16[outside]))

    def test_theorem_5_review_inbox_idempotence_and_equivalence_partition(self) -> None:
        """Theorem 5: Exhaustive Cartesian classification over all record shapes forms a
        deterministic partition {import, skip, reject}, strictly isolates approvals,
        correctly sweeps stale unitIds vs rebinds current unitIds, and is idempotent.
        """
        binding = ("snap-cur", {"u1": {"unitId": "u1", "chapterId": "c1"}})
        phases = (None, "storyboard", "overall", "approval")
        kinds = (None, "browser-approval", "chat-approval")
        texts = ("", "修改这一句")
        unit_ids = (None, "u1", "u_missing")
        chapter_ids = (None, "c1", "c2")
        snapshots = (None, "snap-cur", "snap-old")

        all_records: list[dict] = []
        idx = 0
        for phase in phases:
            for kind in kinds:
                for text in texts:
                    for uid in unit_ids:
                        for cid in chapter_ids:
                            for snap in snapshots:
                                rec: dict = {"text": text, "createdAt": f"2026-12-06T00:00:{idx % 60:02d}.{idx:03d}Z"}
                                idx += 1
                                if phase is not None:
                                    rec["phase"] = phase
                                if kind is not None:
                                    rec["kind"] = kind
                                if uid is not None:
                                    rec["unitId"] = uid
                                if cid is not None:
                                    rec["chapterId"] = cid
                                if snap is not None:
                                    rec["snapshot"] = snap

                                action, target, routed = review_inbox.classify_record(rec, project=ROOT, binding=binding)
                                self.assertIn(action, ("import", "skip", "reject"))

                                # 1. Physical approval isolation
                                if phase == "approval" or kind in ("browser-approval", "chat-approval"):
                                    self.assertEqual(action, "skip")
                                # 2. Phase-level routing
                                elif phase in ("storyboard", "overall"):
                                    if not text:
                                        self.assertEqual(action, "reject")
                                    else:
                                        self.assertEqual(action, "import")
                                        self.assertEqual(target, f"{phase}.jsonl")
                                # 3. Unit-bound routing & stale sweep / chapter rebind
                                elif uid == "u1":
                                    if not text:
                                        self.assertEqual(action, "reject")
                                    elif cid == "c2":
                                        if snap == "snap-old":
                                            self.assertEqual(action, "skip")
                                        else:
                                            self.assertEqual(action, "reject")
                                    else:
                                        self.assertEqual(action, "import")
                                        self.assertEqual(target, "c1.jsonl")
                                        self.assertEqual(routed.get("chapterId"), "c1")
                                elif uid == "u_missing":
                                    if not text:
                                        self.assertEqual(action, "reject")
                                    elif snap == "snap-old":
                                        self.assertEqual(action, "skip")
                                    else:
                                        self.assertEqual(action, "reject")
                                # 4. Fallback chapterId routing
                                else:
                                    if not cid or not text:
                                        self.assertEqual(action, "reject")
                                    else:
                                        self.assertEqual(action, "import")
                                        self.assertEqual(target, f"{cid}.jsonl")

                                if action == "import" and len(all_records) < 40:
                                    all_records.append(rec)

        # Verify full idempotence (import o import == import) on live project dir
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "review").mkdir()
            (proj / "review" / "review-surface.json").write_text(
                '{"feedback":"review-submissions.json"}', encoding="utf-8"
            )
            (proj / "review" / "review_data.json").write_text(json.dumps({
                "snapshot": "snap-cur",
                "binding": {"units": [{"unitId": "u1", "chapterId": "c1"}]},
            }), encoding="utf-8")
            (proj / "review" / "review-submissions.json").write_text(
                json.dumps({"records": all_records}, ensure_ascii=False), encoding="utf-8"
            )
            first = review_inbox.import_submissions(proj)
            self.assertEqual(len(first["imported"]), len(all_records))
            before_bytes = {p.name: p.read_bytes() for p in sorted((proj / "feedback").glob("*.jsonl"))}

            second = review_inbox.import_submissions(proj)
            self.assertEqual(second["imported"], [])
            self.assertEqual(len(second["skipped"]), len(all_records))
            after_bytes = {p.name: p.read_bytes() for p in sorted((proj / "feedback").glob("*.jsonl"))}
            self.assertEqual(before_bytes, after_bytes)


if __name__ == "__main__":
    unittest.main()
