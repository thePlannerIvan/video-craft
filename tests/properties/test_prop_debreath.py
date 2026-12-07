#!/usr/bin/env python3
"""Property tests for _debreath signal invariants, parameter validation, and zero-intrusion."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _debreath  # noqa: E402
from properties import _prop  # noqa: E402


class DebreathPropertyTests(unittest.TestCase):
    def test_ultra_quiet_zero_speech_always_skips_identically(self) -> None:
        gen = _prop.tuples(
            _prop.sampled_from((8000, 16000)),
            _prop.floats(-75.0, -54.0, decimals=2),
            _prop.sampled_from((np.int16, np.float32, np.float64)),
            _prop.sampled_from((1, 2)),
        )

        def prop(case: tuple[int, float, object, int]) -> None:
            sr, db_level, dtype, channels = case
            n = int(sr * 0.25)
            t = np.arange(n, dtype=np.float64) / sr
            mono = (10.0 ** (db_level / 20.0)) * np.sqrt(2.0) * np.sin(2.0 * np.pi * 220.0 * t)
            arr = mono if channels == 1 else np.stack([mono, mono], axis=1)
            if dtype == np.int16:
                pcm = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype(np.int16)
            else:
                pcm = arr.astype(dtype)

            out_pcm, stats = _debreath.debreath_samples(pcm, sr, adaptive=True)
            self.assertEqual(stats.get("skipped_reason"), "no_speech_detected")
            self.assertEqual(out_pcm.shape, pcm.shape)
            self.assertEqual(out_pcm.dtype, pcm.dtype)
            self.assertTrue(np.array_equal(out_pcm, pcm))

        _prop.forall(gen, prop, examples=20, name="debreath_quiet_skip")

    def test_kernel_and_fade_validation_rejects_disjoint_band_violation(self) -> None:
        gen = _prop.one_of(
            _prop.tuples(_prop.just(8000), _prop.floats(-50.0, -0.1, decimals=2)),
            _prop.tuples(_prop.just(8000), _prop.floats(_debreath.PRE_DILATE_MS * 2.0, 500.0, decimals=2)),
            _prop.tuples(_prop.integers(-8000, 0), _prop.just(35.0)),
        )

        def prop(case: tuple[int, float]) -> None:
            sr, fade_ms = case
            pcm = np.zeros(800, dtype=np.int16)
            with self.assertRaises(ValueError):
                _debreath.debreath_samples(pcm, sr, fade_ms=fade_ms)

        _prop.forall(gen, prop, examples=30, name="debreath_invalid_params")

    def test_output_shape_dtype_finiteness_and_support_zero_intrusion(self) -> None:
        def prop(sample: tuple[np.ndarray, int]) -> None:
            pcm, sr = sample
            out_pcm, stats = _debreath.debreath_samples(pcm, sr, adaptive=True)
            self.assertEqual(out_pcm.shape, pcm.shape)
            self.assertEqual(out_pcm.dtype, pcm.dtype)
            self.assertTrue(np.all(np.isfinite(out_pcm)))
            self.assertLessEqual(stats["max_speech_delta_db"], _debreath.MAX_PROTECTED_SPEECH_DELTA_DB)
            if stats.get("valleys_cleaned", 0) == 0:
                if pcm.dtype == np.int16:
                    self.assertTrue(np.array_equal(out_pcm, pcm))
                elif np.issubdtype(pcm.dtype, np.integer):
                    diff = np.max(np.abs(out_pcm.astype(np.int64) - pcm.astype(np.int64)))
                    self.assertLessEqual(int(diff), 1)
                else:
                    self.assertTrue(np.allclose(out_pcm, pcm, atol=1e-6, rtol=1e-6))

        _prop.forall(_prop.gen_audio_pcm(sr_choices=(8000,), min_dur_s=0.14, max_dur_s=0.22), prop, examples=25, name="debreath_shape_dtype_finite")

    def test_float64_and_int16_unmodified_outside_breath_support(self) -> None:
        gen = _prop.tuples(
            _prop.just(12000),
            _prop.floats(10.0, 45.0, decimals=1),
            _prop.floats(0.018, 0.032, decimals=4),
        )

        def prop(case: tuple[int, float, float]) -> None:
            sr, fade_ms, breath_amp = case
            if sr != 12000 or fade_ms <= 0.0 or breath_amp <= 0.01:
                return
            dur = 0.85
            n = int(sr * dur)
            t = np.arange(n, dtype=np.float64) / sr
            x = np.zeros(n, dtype=np.float64)
            # Speech [0..0.22], breathy pause [0.35..0.51], speech [0.65..0.85]
            s1 = int(0.22 * sr)
            b0, b1 = int(0.35 * sr), int(0.51 * sr)
            s2 = int(0.65 * sr)
            x[:s1] = 0.25 * np.sin(2.0 * np.pi * 180.0 * t[:s1])
            x[b0:b1] = breath_amp * np.sin(2.0 * np.pi * 4000.0 * t[b0:b1])
            x[s2:] = 0.25 * np.sin(2.0 * np.pi * 200.0 * t[s2:])

            analysis = _debreath.analyze_pause_breaths(x, sr, adaptive=True)
            self.assertGreaterEqual(len(analysis["breath_valley_spans"]), 1)
            y, stats = _debreath.debreath_samples(x, sr, fade_ms=fade_ms, adaptive=True)
            self.assertGreaterEqual(stats["valleys_cleaned"], 1)

            hop = int(analysis["hop"])
            k_len = max(3, int(round((fade_ms / 1000.0) * sr)) | 1)
            half_k = k_len // 2
            pad_r = max(1, int(round(0.020 * sr / hop)))
            support = np.zeros(n, dtype=bool)
            n_frames = len(analysis["rms_db"])
            for st_i, en_i in analysis["breath_valley_spans"]:
                f_lo = max(0, st_i - pad_r)
                f_hi = min(n_frames - 1, en_i - 1 + pad_r)
                # Linear interpolation touches 1 frame before f_lo and 1 frame after f_hi; convolution widens by half_k
                s_lo = max(0, int((max(0, f_lo - 1)) * hop + hop * 0.5) - half_k - 1)
                s_hi = min(n, int((min(n_frames - 1, f_hi + 1)) * hop + hop * 0.5) + half_k + 2)
                support[s_lo:s_hi] = True

            outside = ~support
            self.assertTrue(np.any(outside))
            self.assertTrue(np.allclose(y[outside], x[outside], atol=1e-13, rtol=1e-13))

            # Integer PCM (int16) rounds 1.0 +/- 1e-16 back to bit-exact original samples outside support
            x_i16 = np.clip(np.rint(x * 32767.0), -32768, 32767).astype(np.int16)
            y_i16, _ = _debreath.debreath_samples(x_i16, sr, fade_ms=fade_ms, adaptive=True)
            self.assertTrue(np.array_equal(y_i16[outside], x_i16[outside]))

        _prop.forall(gen, prop, examples=4, name="debreath_outside_support_exact")


if __name__ == "__main__":
    unittest.main()
