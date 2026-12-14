#!/usr/bin/env python3
"""Seam 3 black-box TDD tests: Welch PSD fast audio diagnosis and two-step sniff-audit / zero-drift duck-windows."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
AUDIO_DIAG = ROOT / "helpers" / "_internal" / "audio_diag.py"
AUDIO_MIX = ROOT / "helpers" / "audio_mix.py"
FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

_INTERNAL = str(ROOT / "helpers" / "_internal")
if _INTERNAL not in sys.path:
    sys.path.insert(0, _INTERNAL)


def _write_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> None:
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        channels = 1
        pcm = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype(np.int16)
    elif arr.ndim == 2:
        channels = arr.shape[1]
        pcm = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype(np.int16)
    else:
        raise ValueError(f"Unexpected sample shape: {arr.shape}")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


@unittest.skipUnless(FFMPEG, "needs ffmpeg and ffprobe")
class AudioWelchDiagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_seven_minute_synthetic_clip_diagnoses_under_one_second(self) -> None:
        """A 7-minute (420s) 48kHz clip must diagnose via Welch PSD in <1s without full-length FFT hang."""
        import audio_diag  # noqa: E402

        sr = 48000
        dur_s = 420
        n = sr * dur_s
        # Periodic 1-second tile repeated 420x so fixture synthesis itself is <20ms.
        t1 = np.arange(sr, dtype=np.float64) / sr
        tile = (
            0.14 * np.sin(2.0 * math.pi * 180.0 * t1)
            + 0.08 * np.sin(2.0 * math.pi * 600.0 * t1)
            + 0.04 * np.sin(2.0 * math.pi * 2200.0 * t1)
            + 0.015 * np.sin(2.0 * math.pi * 5500.0 * t1)
        )
        sig = np.tile(tile, dur_s)
        # Non-power-of-two active length (previously worst case for Bluestein full-length FFT).
        sig[:12345] = 0.0
        sig[-17777:] = 0.0

        # 1. Core spectral diagnosis on 7-min waveform must finish strictly under 1.0s CPU time
        # (matches test_debreath_and_voice_polish.py convention so parallel test-runner CPU contention never flakes).
        voiced = audio_diag.voice_gate(sig)
        t0 = time.process_time()
        rep_inproc = audio_diag.diagnose(
            "7min.wav",
            voiced,
            {"lufs": -15.2, "true_peak": -2.1, "lra": 4.0},
            breath_stats={
                "pause_valleys": 0,
                "breath_valleys": 0,
                "pause_breath_max_db": None,
                "pause_breath_mean_db": None,
            },
        )
        diag_cpu_elapsed = time.process_time() - t0
        self.assertLess(
            diag_cpu_elapsed,
            1.0,
            f"7-min Welch spectral diagnosis took {diag_cpu_elapsed:.3f}s CPU (must be < 1.0s)",
        )
        self.assertIn("bands_rel_300_1k", rep_inproc)
        self.assertAlmostEqual(rep_inproc["bands_rel_300_1k"]["mid   300-1k"], 0.0, delta=0.1)
        self.assertGreater(rep_inproc["bands_rel_300_1k"]["low-mid 120-300"], 2.0)

        # 2. Full CLI seam on 7-min WAV must finish swiftly and emit valid JSON schema.
        wav_7m = self.dir / "speech_7min.wav"
        _write_wav(wav_7m, sig, sr=sr)
        t_cli = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, str(AUDIO_DIAG), str(wav_7m), "--json"],
            capture_output=True,
            text=True,
            timeout=20.0,
            check=True,
        )
        cli_elapsed = time.perf_counter() - t_cli
        self.assertLess(
            cli_elapsed,
            15.0,
            f"7-min audio_diag.py CLI took {cli_elapsed:.3f}s (expected fast Welch execution)",
        )
        rep = json.loads(proc.stdout)
        for key in (
            "label",
            "rms_dbfs",
            "peak_dbfs",
            "spectral_centroid_khz",
            "bands_rel_300_1k",
            "tilt_db_per_oct",
            "crest_1_4k_db",
            "crest_4_8k_db",
            "loudness",
            "pause_valleys",
            "breath_valleys",
            "pause_breath_max_db",
            "pause_breath_mean_db",
            "issues",
        ):
            self.assertIn(key, rep, f"missing key {key} in audio_diag JSON")
        self.assertEqual(rep["label"], "speech_7min.wav")
        self.assertEqual(set(rep["bands_rel_300_1k"].keys()), {name for name, _, _ in audio_diag.BANDS})
        self.assertTrue(all(math.isfinite(v) for v in rep["bands_rel_300_1k"].values()))
        self.assertTrue(math.isfinite(rep["tilt_db_per_oct"]))
        self.assertTrue(math.isfinite(rep["spectral_centroid_khz"]))
        self.assertGreater(rep["spectral_centroid_khz"], 0.1)
        self.assertIsNotNone(rep["loudness"]["lufs"])

    def test_welch_diag_preserves_muddy_dark_and_sibilance_detection_accuracy(self) -> None:
        """Diagnostic metrics and issue triggers accurately classify muddy/dark and sibilant tracks."""
        sr = 48000
        dur_s = 3.0
        n = int(sr * dur_s)
        t = np.arange(n, dtype=np.float64) / sr

        # Track A: Muddy + dark (dominant 200Hz, moderate 600Hz, very weak highs)
        muddy_dark = (
            0.26 * np.sin(2.0 * math.pi * 200.0 * t)
            + 0.08 * np.sin(2.0 * math.pi * 600.0 * t)
            + 0.002 * np.sin(2.0 * math.pi * 2500.0 * t)
        )
        wav_a = self.dir / "muddy_dark.wav"
        _write_wav(wav_a, muddy_dark, sr=sr)

        proc_a = subprocess.run(
            [sys.executable, str(AUDIO_DIAG), str(wav_a), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        rep_a = json.loads(proc_a.stdout)
        # 200Hz (0.26) vs 600Hz (0.08) in bands 120-300 (180Hz wide) vs 300-1000 (700Hz wide):
        # mean power ratio is (0.26/0.08)^2 * (700/180) ≈ +16.1 dB -> clearly muddy (> +2 dB).
        self.assertGreater(rep_a["bands_rel_300_1k"]["low-mid 120-300"], 10.0)
        self.assertLess(rep_a["bands_rel_300_1k"]["presence 1k-4k"], -15.0)
        self.assertTrue(any(i.startswith("muddy:") for i in rep_a["issues"]), rep_a["issues"])
        self.assertTrue(any(i.startswith("dark:") for i in rep_a["issues"]), rep_a["issues"])

        # Track B: Sibilant transients (steady 600Hz + 2kHz presence, spiky 6kHz bursts)
        sib = (
            0.12 * np.sin(2.0 * math.pi * 600.0 * t)
            + 0.08 * np.sin(2.0 * math.pi * 2000.0 * t)
        )
        # Inject three sharp 30ms 6kHz sibilance spikes
        for ts in (0.5, 1.5, 2.5):
            i0, i1 = int(ts * sr), int((ts + 0.03) * sr)
            sib[i0:i1] += 0.20 * np.sin(2.0 * math.pi * 6000.0 * t[i0:i1])
        wav_b = self.dir / "sibilant.wav"
        _write_wav(wav_b, sib, sr=sr)

        proc_b = subprocess.run(
            [sys.executable, str(AUDIO_DIAG), str(wav_b), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        rep_b = json.loads(proc_b.stdout)
        self.assertGreater(rep_b["crest_4_8k_db"] - rep_b["crest_1_4k_db"], 3.0)
        self.assertTrue(any(i.startswith("sibilance:") for i in rep_b["issues"]), rep_b["issues"])

        # Optional --chart path also uses Welch PSD and writes a valid PNG when matplotlib is available.
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            return
        chart_png = self.dir / "diag_chart.png"
        subprocess.run(
            [sys.executable, str(AUDIO_DIAG), str(wav_a), str(wav_b), "--chart", str(chart_png), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(chart_png.is_file())
        self.assertGreater(chart_png.stat().st_size, 1000)


def _band_noise(rng: np.random.Generator, n: int, sr: int, lo_hz: float, hi_hz: float, target_dbfs: float) -> np.ndarray:
    raw = rng.standard_normal(n).astype(np.float64)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    spec = np.fft.rfft(raw)
    mask = (freqs >= lo_hz) & (freqs <= hi_hz)
    spec[~mask] = 0.0
    sig = np.fft.irfft(spec, n=n)
    rms = float(np.sqrt(np.mean(sig * sig))) or 1e-12
    return sig * ((10.0 ** (target_dbfs / 20.0)) / rms)


def _voiced_burst(n: int, sr: int, f0: float, target_dbfs: float) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / sr
    sig = (
        0.55 * np.sin(2.0 * math.pi * f0 * t)
        + 0.30 * np.sin(2.0 * math.pi * (2.0 * f0) * t)
        + 0.15 * np.sin(2.0 * math.pi * (3.0 * f0) * t)
        + 0.08 * np.sin(2.0 * math.pi * (5.0 * f0) * t)
    )
    rms = float(np.sqrt(np.mean(sig * sig))) or 1e-12
    return sig * ((10.0 ** (target_dbfs / 20.0)) / rms)


def _read_wav_pcm(path: Path) -> tuple[np.ndarray, int, int, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        nc = wf.getnchannels()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    pcm = np.frombuffer(raw, dtype=np.int16).reshape(-1, nc)
    return pcm, sr, nc, nf


def _window_rms_db(samples_f64: np.ndarray, sr: int, t0: float, t1: float) -> float:
    i0 = max(0, int(round(t0 * sr)))
    i1 = min(len(samples_f64), int(round(t1 * sr)))
    seg = samples_f64[i0:i1]
    rms = float(np.sqrt(np.mean(seg * seg))) + 1e-12
    return 20.0 * math.log10(rms)


def _build_sniff_audit_fixture(base_dir: Path, *, sr: int = 48000, channels: int = 2) -> tuple[Path, Path, Path]:
    """Create a 5.6s stereo spoken-word WAV + caption_words.json + timeline.json containing:
    - 5 spoken words (including an unvoiced Mandarin fricative onset inside Word 1 and Word 2)
    - Gap 1 (0.75..1.25s): clear nasal sniff airflow at 0.88..1.12s (240ms) -> MUST detect
    - Gap 2 (2.00..2.50s): clean silent room floor -> MUST NOT detect
    - Gap 3 (3.20..3.60s): compact sharp nasal sniff at 3.31..3.47s (160ms, short gap) -> MUST detect
    - Gap 4 (4.25..4.75s): tonal low-frequency hum / soft voiced vowel at 4.38..4.62s -> MUST NOT detect
    """
    rng = np.random.default_rng(2026)
    dur_s = 5.60
    total = int(round(dur_s * sr))
    mono = rng.standard_normal(total).astype(np.float64) * (10.0 ** (-65.0 / 20.0))

    def slen(t0: float, t1: float) -> int:
        return int(round(t1 * sr)) - int(round(t0 * sr))

    def put(t0: float, t1: float, sig: np.ndarray) -> None:
        i0 = int(round(t0 * sr))
        i1 = min(total, i0 + len(sig))
        mono[i0:i1] = sig[: i1 - i0]

    # Word 1: 0.05..0.75 (includes unvoiced fricative onset 'sh' 0.05..0.15 inside word)
    put(0.05, 0.15, _band_noise(rng, slen(0.05, 0.15), sr, 2500.0, 7000.0, -24.0))
    put(0.15, 0.75, _voiced_burst(slen(0.15, 0.75), sr, 155.0, -17.0))

    # Gap 1: nasal sniff candidate #1 at 0.88..1.12 (broadband high-turbulence airflow)
    put(0.88, 1.12, _band_noise(rng, slen(0.88, 1.12), sr, 1200.0, 6500.0, -30.0))

    # Word 2: 1.25..2.00 (includes unvoiced fricative onset 's' 1.25..1.34 inside word)
    put(1.25, 1.34, _band_noise(rng, slen(1.25, 1.34), sr, 3500.0, 7500.0, -25.0))
    put(1.34, 2.00, _voiced_burst(slen(1.34, 2.00), sr, 170.0, -17.0))

    # Gap 2: 2.00..2.50 -> room silence only

    # Word 3: 2.50..3.20
    put(2.50, 3.20, _voiced_burst(slen(2.50, 3.20), sr, 145.0, -17.0))

    # Gap 3: short inter-word gap (400ms) with compact nasal sniff #2 at 3.31..3.47 (160ms)
    put(3.31, 3.47, _band_noise(rng, slen(3.31, 3.47), sr, 1400.0, 7000.0, -32.0))

    # Word 4: 3.60..4.25
    put(3.60, 4.25, _voiced_burst(slen(3.60, 4.25), sr, 165.0, -17.0))

    # Gap 4: 4.25..4.75 -> tonal voiced hum at 4.38..4.62 (periodic, NOT unvoiced airflow)
    put(4.38, 4.62, _voiced_burst(slen(4.38, 4.62), sr, 160.0, -32.0))

    # Word 5: 4.75..5.45
    put(4.75, 5.45, _voiced_burst(slen(4.75, 5.45), sr, 150.0, -17.0))

    wav_path = base_dir / "spoken_with_sniffs.wav"
    samples = np.repeat(mono[:, None], channels, axis=1) if channels > 1 else mono
    _write_wav(wav_path, samples, sr=sr)

    word_spans = [
        ("市", 0.05, 0.75),
        ("场", 1.25, 2.00),
        ("逻", 2.50, 3.20),
        ("辑", 3.60, 4.25),
        ("稳", 4.75, 5.45),
    ]
    words_path = base_dir / "caption_words.json"
    words_path.write_text(
        json.dumps(
            {
                "words": [
                    {"text": txt, "out_start": t0, "out_end": t1}
                    for txt, t0, t1 in word_spans
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    timeline_path = base_dir / "timeline.json"
    timeline_path.write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "index": i,
                        "text": txt,
                        "startMs": int(round(t0 * 1000)),
                        "endMs": int(round(t1 * 1000)),
                    }
                    for i, (txt, t0, t1) in enumerate(word_spans)
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return wav_path, words_path, timeline_path


@unittest.skipUnless(FFMPEG, "needs ffmpeg and ffprobe")
class SniffAuditAndDuckWindowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.voice, self.words, self.timeline = _build_sniff_audit_fixture(self.dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sniff_audit_scans_inter_word_gaps_and_builds_contract_json_and_audition_strip(self) -> None:
        """--sniff-audit detects unvoiced airflow candidates in inter-word gaps, skips silence/tonal/words, and builds audition strip."""
        audit_dir = self.dir / "audit_out"
        proc = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "--sniff-audit",
                "--words",
                str(self.words),
                "--sniff-out",
                str(audit_dir),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info = json.loads(proc.stdout)
        self.assertEqual(info["mode"], "sniff-audit")
        self.assertEqual(info["gap_source"], "words")

        expected_hash = "sha256:" + hashlib.sha256(self.voice.read_bytes()).hexdigest()
        self.assertEqual(info["sourceAudioHash"], expected_hash)

        cand_path = Path(info["candidates_json"])
        strip_path = Path(info["audition_audio"])
        self.assertTrue(cand_path.is_file(), f"missing candidate json: {cand_path}")
        self.assertTrue(strip_path.is_file(), f"missing audition strip: {strip_path}")

        manifest = json.loads(cand_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["sourceAudioHash"], expected_hash)
        windows = manifest["windows"]
        self.assertEqual(len(windows), 2, f"expected exactly 2 sniff candidates (Gap 1 & Gap 3), got: {windows}")

        # Verify Spec window contract & accurate localization inside Gap 1 (0.88..1.12) and Gap 3 (3.31..3.47)
        for idx, (w, exp_center) in enumerate(zip(windows, (1.00, 3.39)), start=1):
            self.assertEqual(w["id"], idx)
            self.assertAlmostEqual(w["attenuation_db"], -24.0, delta=0.01)
            self.assertEqual(w["fade_ms"], 18)
            self.assertLess(w["start_s"], exp_center)
            self.assertGreater(w["end_s"], exp_center)
            self.assertGreater(w["end_s"] - w["start_s"], 0.08)
            # Must stay strictly inside inter-word gap (zero overlap with adjacent words)
            if idx == 1:
                self.assertGreaterEqual(w["start_s"], 0.75)
                self.assertLessEqual(w["end_s"], 1.25)
            else:
                self.assertGreaterEqual(w["start_s"], 3.20)
                self.assertLessEqual(w["end_s"], 3.60)
            self.assertIn("audition_start_s", w)
            self.assertIn("audition_end_s", w)
            self.assertGreater(w["audition_end_s"], w["audition_start_s"])

        # Audition strip is playable mono PCM WAV containing separator tones + context clips
        strip_pcm, strip_sr, strip_nc, strip_nf = _read_wav_pcm(strip_path)
        self.assertEqual(strip_sr, 48000)
        self.assertEqual(strip_nc, 1)
        strip_dur = strip_nf / strip_sr
        self.assertGreater(strip_dur, 1.5)
        self.assertLess(strip_dur, 5.0)
        strip_f64 = strip_pcm[:, 0].astype(np.float64) / 32768.0
        # Separator chime before candidate 1 must carry clear audible energy (> -30 dBFS)
        chime_end = windows[0]["audition_start_s"]
        self.assertGreater(_window_rms_db(strip_f64, strip_sr, 0.0, chime_end), -30.0)

    def test_sniff_audit_supports_timeline_fallback_and_acoustic_no_words_mode(self) -> None:
        """--sniff-audit works with --timeline as well as pure acoustic pause-gap fallback without --words."""
        # 1. Using --timeline (timeline.json startMs/endMs format)
        tl_json = self.dir / "from_timeline.json"
        proc_tl = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "--sniff-audit",
                "--timeline",
                str(self.timeline),
                "--sniff-out",
                str(tl_json),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info_tl = json.loads(proc_tl.stdout)
        self.assertEqual(Path(info_tl["candidates_json"]).resolve(), tl_json.resolve())
        self.assertEqual(info_tl["gap_source"], "words")
        self.assertEqual(info_tl["candidate_count"], 2)
        self.assertTrue(Path(info_tl["audition_audio"]).is_file())

        # 2. Pure acoustic mode (no --words / no --timeline) still detects the 2 unvoiced sniffs
        ac_dir = self.dir / "acoustic_audit"
        proc_ac = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "--sniff-audit",
                "--sniff-out",
                str(ac_dir),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info_ac = json.loads(proc_ac.stdout)
        self.assertEqual(info_ac["gap_source"], "acoustic")
        self.assertGreaterEqual(info_ac["candidate_count"], 2)
        self.assertTrue(Path(info_ac["audition_audio"]).is_file())

        # 3. Clean speech with zero sniffs emits empty windows list and valid stub audition WAV
        clean_wav = self.dir / "clean_no_sniffs.wav"
        sr = 48000
        clean = np.zeros(sr * 2, dtype=np.float64)
        clean[int(0.1 * sr): int(0.8 * sr)] = _voiced_burst(int(0.7 * sr), sr, 160.0, -17.0)
        clean[int(1.2 * sr): int(1.9 * sr)] = _voiced_burst(int(0.7 * sr), sr, 170.0, -17.0)
        _write_wav(clean_wav, clean, sr=sr)
        clean_out = self.dir / "clean_audit"
        proc_clean = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(clean_wav),
                "--sniff-audit",
                "--sniff-out",
                str(clean_out),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info_clean = json.loads(proc_clean.stdout)
        self.assertEqual(info_clean["candidate_count"], 0)
        self.assertEqual(info_clean["windows"], [])
        self.assertTrue(Path(info_clean["candidates_json"]).is_file())
        self.assertTrue(Path(info_clean["audition_audio"]).is_file())

    def test_duck_windows_selective_attenuation_zero_drift_and_strict_outside_preservation(self) -> None:
        """--duck-windows attenuates ONLY selected windows by ~24 dB with 0.000s sample drift and bit-exact untouched audio outside."""
        audit_dir = self.dir / "audit_sel"
        audit_proc = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "--sniff-audit",
                "--words",
                str(self.words),
                "--sniff-out",
                str(audit_dir),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        audit_info = json.loads(audit_proc.stdout)
        cand_path = Path(audit_info["candidates_json"])
        manifest = json.loads(cand_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["windows"]), 2)
        w1, w2 = manifest["windows"]

        # Step 2a: Select ONLY candidate #1 via --duck-ids 1 in standalone raw/no-debreath mode
        out_id1 = self.dir / "ducked_id1.wav"
        p1 = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "-o",
                str(out_id1),
                "--raw-voice",
                "--no-debreath",
                "--duck-windows",
                str(cand_path),
                "--duck-ids",
                "1",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info1 = json.loads(p1.stdout)
        self.assertEqual(info1["duck_windows_applied"], 1)

        src_pcm, sr, nc, nf_src = _read_wav_pcm(self.voice)
        out1_pcm, sr1, nc1, nf1 = _read_wav_pcm(out_id1)
        self.assertEqual((sr1, nc1, nf1), (sr, nc, nf_src), "sample rate/channels/count must match exactly (0.000s drift)")

        src_mono = src_pcm.astype(np.float64).mean(axis=1) / 32768.0
        out1_mono = out1_pcm.astype(np.float64).mean(axis=1) / 32768.0

        # Window #1 attenuated by ~24.0 dB
        drop1 = _window_rms_db(src_mono, sr, w1["start_s"], w1["end_s"]) - _window_rms_db(out1_mono, sr, w1["start_s"], w1["end_s"])
        self.assertGreaterEqual(drop1, 22.5, f"expected ~24 dB drop in window #1, got {drop1:.2f} dB")
        self.assertLessEqual(drop1, 25.5, f"expected ~24 dB drop in window #1, got {drop1:.2f} dB")

        # Strictly zero modification outside [w1.start_s - fade, w1.end_s + fade]
        fade_s = float(w1["fade_ms"]) / 1000.0
        lo1 = max(0, int(math.floor((w1["start_s"] - fade_s) * sr)) - 1)
        hi1 = min(nf_src, int(math.ceil((w1["end_s"] + fade_s) * sr)) + 1)
        outside1 = np.ones(nf_src, dtype=bool)
        outside1[lo1:hi1] = False
        self.assertTrue(
            np.array_equal(out1_pcm[outside1], src_pcm[outside1]),
            "samples outside [start_s - fade, end_s + fade] must be bit-for-bit identical",
        )

        # Step 2b: Pass a trimmed Spec-contract JSON containing ONLY window #2 with --dry
        confirmed_w2 = self.dir / "confirmed_w2.json"
        confirmed_w2.write_text(
            json.dumps(
                {
                    "version": 1,
                    "sourceAudioHash": manifest["sourceAudioHash"],
                    "windows": [
                        {
                            "id": 2,
                            "start_s": w2["start_s"],
                            "end_s": w2["end_s"],
                            "attenuation_db": -24.0,
                            "fade_ms": 18,
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        out_id2 = self.dir / "ducked_w2_dry.wav"
        p2 = subprocess.run(
            [
                sys.executable,
                str(AUDIO_MIX),
                str(self.voice),
                "-o",
                str(out_id2),
                "--dry",
                "--duck-windows",
                str(confirmed_w2),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info2 = json.loads(p2.stdout)
        self.assertEqual(info2["duck_windows_applied"], 1)

        out2_pcm, sr2, nc2, nf2 = _read_wav_pcm(out_id2)
        self.assertEqual((sr2, nc2, nf2), (sr, nc, nf_src))
        out2_mono = out2_pcm.astype(np.float64).mean(axis=1) / 32768.0

        drop2 = _window_rms_db(src_mono, sr, w2["start_s"], w2["end_s"]) - _window_rms_db(out2_mono, sr, w2["start_s"], w2["end_s"])
        self.assertGreaterEqual(drop2, 22.5, f"expected ~24 dB drop in window #2, got {drop2:.2f} dB")
        self.assertLessEqual(drop2, 25.5, f"expected ~24 dB drop in window #2, got {drop2:.2f} dB")

        lo2 = max(0, int(math.floor((w2["start_s"] - 0.018) * sr)) - 1)
        hi2 = min(nf_src, int(math.ceil((w2["end_s"] + 0.018) * sr)) + 1)
        outside2 = np.ones(nf_src, dtype=bool)
        outside2[lo2:hi2] = False
        self.assertTrue(np.array_equal(out2_pcm[outside2], src_pcm[outside2]))

    def test_duck_windows_chains_cleanly_with_podcast_warm_while_default_debreath_stays_conservative(self) -> None:
        """Default --debreath stays conservative on compact inter-word sniffs; chaining --duck-windows with podcast-warm ducks them ~24 dB with 0.000s drift."""
        sr = 48000
        rng = np.random.default_rng(99)
        dur_s = 3.20
        total = int(round(dur_s * sr))
        mono = rng.standard_normal(total).astype(np.float64) * (10.0 ** (-65.0 / 20.0))

        def slen(t0: float, t1: float) -> int:
            return int(round(t1 * sr)) - int(round(t0 * sr))

        def put(t0: float, t1: float, sig: np.ndarray) -> None:
            i0 = int(round(t0 * sr))
            mono[i0: i0 + len(sig)] = sig

        # Word 1: 0.10..1.10, compact 240ms gap (1.10..1.34) with 110ms sniff (1.16..1.27), Word 2: 1.34..3.00
        # Because 240ms gap < 110ms+140ms+110ms=360ms, conservative default --debreath MUST leave it untouched!
        put(0.10, 1.10, _voiced_burst(slen(0.10, 1.10), sr, 155.0, -17.0))
        put(1.16, 1.27, _band_noise(rng, slen(1.16, 1.27), sr, 1500.0, 6800.0, -30.0))
        put(1.34, 3.00, _voiced_burst(slen(1.34, 3.00), sr, 165.0, -17.0))

        wav = self.dir / "compact_sniff.wav"
        _write_wav(wav, np.repeat(mono[:, None], 2, axis=1), sr=sr)
        words = self.dir / "compact_words.json"
        words.write_text(
            json.dumps({
                "words": [
                    {"text": "前", "out_start": 0.10, "out_end": 1.10},
                    {"text": "后", "out_start": 1.34, "out_end": 3.00},
                ]
            }),
            encoding="utf-8",
        )

        # Step 1: sniff-audit finds the compact inter-word sniff
        audit_json = self.dir / "compact_candidates.json"
        p_aud = subprocess.run(
            [sys.executable, str(AUDIO_MIX), str(wav), "--sniff-audit", "--words", str(words), "--sniff-out", str(audit_json), "--json"],
            capture_output=True, text=True, check=True,
        )
        aud_info = json.loads(p_aud.stdout)
        self.assertEqual(aud_info["candidate_count"], 1)
        w = aud_info["windows"][0]

        # Step 2: Compare default podcast-warm (no duck-windows) vs podcast-warm + --duck-windows
        base_out = self.dir / "polished_base.wav"
        duck_out = self.dir / "polished_ducked.wav"
        subprocess.run(
            [sys.executable, str(AUDIO_MIX), str(wav), "-o", str(base_out), "--words", str(words), "--json"],
            capture_output=True, text=True, check=True,
        )
        p_duck = subprocess.run(
            [
                sys.executable, str(AUDIO_MIX), str(wav), "-o", str(duck_out),
                "--words", str(words), "--duck-windows", str(audit_json), "--duck-ids", "1", "--json",
            ],
            capture_output=True, text=True, check=True,
        )
        duck_info = json.loads(p_duck.stdout)
        self.assertEqual(duck_info["voice_preset"], "podcast-warm")
        self.assertTrue(duck_info["debreath"])
        self.assertEqual(duck_info["duck_windows_applied"], 1)
        self.assertLess(abs(duck_info["output_lufs"] - (-14.0)), 1.0)

        _, _, _, nf_src = _read_wav_pcm(wav)
        base_pcm, sr_b, _, nf_b = _read_wav_pcm(base_out)
        duck_pcm, sr_d, _, nf_d = _read_wav_pcm(duck_out)
        self.assertEqual(nf_b, nf_src)
        self.assertEqual(nf_d, nf_src)

        base_m = base_pcm.astype(np.float64).mean(axis=1) / 32768.0
        duck_m = duck_pcm.astype(np.float64).mean(axis=1) / 32768.0

        # Conservative default debreath left the compact sniff intact (> -38 dBFS)
        base_sniff_db = _window_rms_db(base_m, sr_b, w["start_s"], w["end_s"])
        duck_sniff_db = _window_rms_db(duck_m, sr_d, w["start_s"], w["end_s"])
        self.assertGreater(base_sniff_db, -38.0)
        drop = base_sniff_db - duck_sniff_db
        self.assertGreaterEqual(drop, 22.0, f"expected ~24 dB drop over podcast-warm baseline, got {drop:.2f} dB")
        self.assertLessEqual(drop, 26.0, f"expected ~24 dB drop over podcast-warm baseline, got {drop:.2f} dB")

        # Speech outside duck window + fade is untouched relative to podcast-warm baseline
        for t0, t1 in ((0.15, 1.05), (1.40, 2.95)):
            delta = abs(_window_rms_db(duck_m, sr_d, t0, t1) - _window_rms_db(base_m, sr_b, t0, t1))
            self.assertLessEqual(delta, 0.05)

    def test_duck_windows_rejects_malformed_out_of_range_and_invalid_ids_cleanly(self) -> None:
        """Malformed JSON, bad version, out-of-range times, positive attenuation, and bad IDs fail cleanly without tracebacks."""
        bad_cases: list[tuple[str, dict | str | None, list[str]]] = [
            ("missing_file", None, []),
            ("invalid_json", "{not-json", []),
            ("wrong_version", {"version": 99, "windows": []}, []),
            ("missing_windows", {"version": 1}, []),
            ("negative_start", {"version": 1, "windows": [{"id": 1, "start_s": -0.2, "end_s": 0.5}]}, []),
            ("inverted_bounds", {"version": 1, "windows": [{"id": 1, "start_s": 1.2, "end_s": 1.0}]}, []),
            ("past_duration", {"version": 1, "windows": [{"id": 1, "start_s": 1.0, "end_s": 999.0}]}, []),
            ("positive_attenuation", {"version": 1, "windows": [{"id": 1, "start_s": 0.8, "end_s": 1.1, "attenuation_db": 6.0}]}, []),
            ("negative_fade", {"version": 1, "windows": [{"id": 1, "start_s": 0.8, "end_s": 1.1, "fade_ms": -5}]}, []),
            ("unknown_id", {"version": 1, "windows": [{"id": 1, "start_s": 0.8, "end_s": 1.1}]}, ["--duck-ids", "99"]),
            ("malformed_ids", {"version": 1, "windows": [{"id": 1, "start_s": 0.8, "end_s": 1.1}]}, ["--duck-ids", "abc"]),
        ]
        for name, payload, extra in bad_cases:
            with self.subTest(case=name):
                out = self.dir / f"bad_{name}.wav"
                if payload is None:
                    win_path = self.dir / "does_not_exist.json"
                else:
                    win_path = self.dir / f"bad_{name}.json"
                    if isinstance(payload, str):
                        win_path.write_text(payload, encoding="utf-8")
                    else:
                        win_path.write_text(json.dumps(payload), encoding="utf-8")
                proc = subprocess.run(
                    [
                        sys.executable, str(AUDIO_MIX), str(self.voice), "-o", str(out),
                        "--raw-voice", "--no-debreath", "--duck-windows", str(win_path), *extra,
                    ],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"{name} should fail")
                self.assertNotIn("Traceback", proc.stderr, f"{name} leaked traceback:\n{proc.stderr}")
                self.assertNotIn("unrecognized arguments", proc.stderr, f"{name} hit argparse error instead of validator:\n{proc.stderr}")
                self.assertFalse(out.exists(), f"{name} must not write output file on failure")

        # --duck-ids without --duck-windows must also fail cleanly
        orphan = subprocess.run(
            [
                sys.executable, str(AUDIO_MIX), str(self.voice), "-o", str(self.dir / "orphan.wav"),
                "--raw-voice", "--no-debreath", "--duck-ids", "1",
            ],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(orphan.returncode, 0)
        self.assertNotIn("Traceback", orphan.stderr)
        self.assertNotIn("unrecognized arguments", orphan.stderr)

    def test_duck_windows_rejects_stale_source_audio_hash_without_writing_output(self) -> None:
        """Stale or mismatched sourceAudioHash in --duck-windows manifest must exit non-zero before touching output."""
        audit_json = self.dir / "stale_check_candidates.json"
        subprocess.run(
            [
                sys.executable, str(AUDIO_MIX), str(self.voice),
                "--sniff-audit", "--words", str(self.words),
                "--sniff-out", str(audit_json), "--json",
            ],
            capture_output=True, text=True, check=True,
        )

        # Modify voice audio by 1 sample (same duration) so manifest sourceAudioHash becomes stale.
        pcm, sr, nc, _ = _read_wav_pcm(self.voice)
        mutated = pcm.copy()
        mutated[100, 0] = np.int16(1234 if mutated[100, 0] != 1234 else 2345)
        mutated_wav = self.dir / "mutated_voice.wav"
        with wave.open(str(mutated_wav), "wb") as wf:
            wf.setnchannels(nc)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(mutated.tobytes())

        stale_out = self.dir / "should_not_exist.wav"
        res = subprocess.run(
            [
                sys.executable, str(AUDIO_MIX), str(mutated_wav), "-o", str(stale_out),
                "--raw-voice", "--no-debreath", "--duck-windows", str(audit_json),
            ],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(res.returncode, 0, "stale sourceAudioHash must be rejected")
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("--sniff-audit", res.stderr)
        self.assertFalse(stale_out.exists(), "output must not be created when sourceAudioHash mismatches")

    def test_audition_strip_emits_distinct_per_candidate_number_cues_and_dsp_fallback(self) -> None:
        """Audition strip precedes each candidate with a distinct numbered cue (say or DSP pip fallback) and records cue_start_s."""
        import _sniff_audit  # noqa: E402
        from unittest import mock

        audit_dir = self.dir / "audit_cues"
        proc = subprocess.run(
            [
                sys.executable, str(AUDIO_MIX), str(self.voice),
                "--sniff-audit", "--words", str(self.words),
                "--sniff-out", str(audit_dir), "--json",
            ],
            capture_output=True, text=True, check=True,
        )
        info = json.loads(proc.stdout)
        windows = info["windows"]
        self.assertEqual(len(windows), 2)
        w1, w2 = windows

        for w in (w1, w2):
            self.assertIn("cue_start_s", w, w)
            self.assertLess(w["cue_start_s"], w["audition_start_s"], w)
            self.assertLess(w["audition_start_s"], w["audition_end_s"], w)
        self.assertGreaterEqual(w2["cue_start_s"], w1["audition_end_s"])

        strip_pcm, strip_sr, _, _ = _read_wav_pcm(Path(info["audition_audio"]))
        strip_f64 = strip_pcm[:, 0].astype(np.float64) / 32768.0
        cue1 = strip_f64[int(round(w1["cue_start_s"] * strip_sr)): int(round(w1["audition_start_s"] * strip_sr))]
        cue2 = strip_f64[int(round(w2["cue_start_s"] * strip_sr)): int(round(w2["audition_start_s"] * strip_sr))]
        self.assertGreater(_window_rms_db(cue1, strip_sr, 0.0, len(cue1) / strip_sr), -30.0)
        self.assertGreater(_window_rms_db(cue2, strip_sr, 0.0, len(cue2) / strip_sr), -30.0)

        def _are_distinct(a: np.ndarray, b: np.ndarray) -> bool:
            if abs(len(a) - len(b)) > int(0.02 * strip_sr):
                return True
            m = min(len(a), len(b))
            if m == 0:
                return False
            na = a[:m] / (np.linalg.norm(a[:m]) + 1e-12)
            nb = b[:m] / (np.linalg.norm(b[:m]) + 1e-12)
            return float(np.dot(na, nb)) < 0.85

        self.assertTrue(
            _are_distinct(cue1, cue2),
            "candidate #1 and #2 pre-clip cues must be audibly distinct (not identical chimes)",
        )

        # Deterministic pure-DSP fallback when `say` is unavailable: fast (<0.5s for 10 candidates) and distinct per ID
        sr = 48000
        mono = np.zeros(sr * 12, dtype=np.float64)
        cands_10 = [{"id": i, "start_s": float(i), "end_s": float(i) + 0.15} for i in range(1, 11)]
        dsp_wav = self.dir / "dsp_fallback_10.wav"
        with mock.patch.object(_sniff_audit.shutil, "which", return_value=None):
            t0 = time.perf_counter()
            dur_10 = _sniff_audit.build_audition_strip(mono, sr, cands_10, dsp_wav)
            dt = time.perf_counter() - t0
        self.assertLess(dt, 1.0, f"DSP fallback for 10 candidates took {dt:.3f}s")
        self.assertGreater(dur_10, 4.0)
        dsp_pcm, dsp_sr, _, _ = _read_wav_pcm(dsp_wav)
        dsp_f64 = dsp_pcm[:, 0].astype(np.float64) / 32768.0
        c1 = dsp_f64[int(round(cands_10[0]["cue_start_s"] * dsp_sr)): int(round(cands_10[0]["audition_start_s"] * dsp_sr))]
        c2 = dsp_f64[int(round(cands_10[1]["cue_start_s"] * dsp_sr)): int(round(cands_10[1]["audition_start_s"] * dsp_sr))]
        c3 = dsp_f64[int(round(cands_10[2]["cue_start_s"] * dsp_sr)): int(round(cands_10[2]["audition_start_s"] * dsp_sr))]
        self.assertTrue(_are_distinct(c1, c2), "DSP fallback cue #1 vs #2 must be distinct")
        self.assertTrue(_are_distinct(c2, c3), "DSP fallback cue #2 vs #3 must be distinct")


if __name__ == "__main__":
    unittest.main()
