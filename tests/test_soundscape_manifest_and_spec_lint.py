#!/usr/bin/env python3
"""Black-box TDD tests for Ticket #06:
- Seam 4 (Soundscape): data-driven cue_presets in assets/sfx/manifest.json + positional <project> CLI
- Dynamic style parsing in helpers/_internal/spec_lint.py
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOUND_DESIGN = ROOT / "helpers" / "sound_design.py"
SFX_DIR = ROOT / "assets" / "sfx"
SFX_MANIFEST = SFX_DIR / "manifest.json"
FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

SR = 48000


def _write_stereo_wav(path: Path, stereo: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(np.round(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return path


def _make_tone_wav(path: Path, dur_s: float, freq_hz: float, amp: float = 0.222) -> Path:
    n = int(round(dur_s * SR))
    t = np.arange(n, dtype=np.float64) / SR
    mono = (amp * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)
    return _write_stereo_wav(path, np.column_stack([mono, mono]))


def _read_stereo_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0


def _window_rms_db(wav_path: Path, start_s: float, dur_s: float) -> float:
    arr = _read_stereo_wav(wav_path)
    i0 = max(0, int(round(start_s * SR)))
    i1 = min(len(arr), i0 + int(round(dur_s * SR)))
    if i1 <= i0:
        return -120.0
    seg = arr[i0:i1]
    rms = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2)))
    return 20.0 * math.log10(max(1e-9, rms))


def _dominant_freq_hz(wav_path: Path, start_s: float, dur_s: float) -> float:
    arr = _read_stereo_wav(wav_path)
    i0 = max(0, int(round(start_s * SR)))
    i1 = min(len(arr), i0 + int(round(dur_s * SR)))
    mono = np.mean(arr[i0:i1], axis=1).astype(np.float64)
    if len(mono) < 64:
        return 0.0
    spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
    freqs = np.fft.rfftfreq(len(mono), 1.0 / SR)
    return float(freqs[int(np.argmax(spec))])


class SoundscapeManifestPresetsTests(unittest.TestCase):
    def test_manifest_contains_cue_presets_and_list_sfx_exposes_them(self) -> None:
        doc = json.loads(SFX_MANIFEST.read_text(encoding="utf-8"))
        self.assertIn("cue_presets", doc)
        presets = doc["cue_presets"]
        self.assertIsInstance(presets, dict)
        self.assertEqual(len(presets), 20)

        item_ids = {
            item["id"]
            for item in [*(doc.get("items") or []), *(doc.get("soundscape_items") or [])]
        }
        for key, spec in presets.items():
            self.assertIn("id", spec, f"cue_preset {key!r} missing id")
            self.assertIn(spec["id"], item_ids, f"cue_preset {key!r} references unknown id {spec['id']!r}")
            self.assertIn(spec.get("role"), ("lead", "land", "detail"), f"cue_preset {key!r} invalid role")

        # Public CLI --list-sfx --json exposes cue_presets loaded from manifest
        proc = subprocess.run(
            [sys.executable, str(SOUND_DESIGN), "--list-sfx", "--json"],
            capture_output=True, text=True, check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertIn("cue_presets", payload)
        self.assertEqual(set(payload["cue_presets"].keys()), set(presets.keys()))

        # Backward-compat module access returns manifest presets with zero hardcoded dict literal
        sys.path.insert(0, str(ROOT / "helpers"))
        import sound_design  # noqa: E402

        loaded = sound_design.load_cue_presets()
        self.assertEqual(loaded, presets)
        self.assertEqual(sound_design.CUE_PRESETS, presets)

    @unittest.skipUnless(FFMPEG, "needs ffmpeg")
    def test_custom_manifest_preset_drives_synthesis_without_code_edits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sfx_custom_dir = root / "custom_sfx"
            sfx_custom_dir.mkdir()
            _make_tone_wav(sfx_custom_dir / "beacon_880.wav", dur_s=0.6, freq_hz=880.0, amp=0.5)

            # Trimmed manifest containing ONLY our custom preset (omitting built-in "riser" etc.)
            custom_manifest = sfx_custom_dir / "manifest.json"
            manifest_doc = {
                "version": 1,
                "license": "CC0-1.0",
                "items": [],
                "soundscape_items": [
                    {
                        "id": "custom-beacon-880",
                        "file": "beacon_880.wav",
                        "kind": "custom",
                        "duration_s": 0.6,
                        "license": "CC0-1.0",
                    }
                ],
                "cue_presets": {
                    "beacon-880": {
                        "id": "custom-beacon-880",
                        "role": "land",
                        "target_peak_db": -30.0,
                        "fade_in": 0.01,
                        "fade_out": 0.05,
                    }
                },
            }
            custom_manifest.write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")

            # 1) --list-sfx with --sfx-manifest reflects ONLY the custom manifest
            list_proc = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "--list-sfx", "--sfx-manifest", str(custom_manifest), "--json"],
                capture_output=True, text=True, check=True,
            )
            list_payload = json.loads(list_proc.stdout)
            self.assertEqual(list(list_payload["cue_presets"].keys()), ["beacon-880"])

            # 2) Build using the custom preset -> 880 Hz energy lands at shot startSec=2.0s
            proj = root / "proj"
            (proj / "edit").mkdir(parents=True)
            voice = _make_tone_wav(proj / "edit" / "voice_polish.wav", dur_s=6.0, freq_hz=220.0, amp=0.222)
            sb = proj / "storyboard.json"
            sb.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 6.0,
                "shots": [
                    {"id": "M01", "kind": "motion", "startSec": 2.0, "endSec": 5.0, "soundCues": ["beacon-880"]},
                ],
            }), encoding="utf-8")

            out_loud = proj / "edit" / "out_loud.wav"
            proc_loud = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb),
                "--voice", str(voice),
                "--out", str(out_loud),
                "--sfx-manifest", str(custom_manifest),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertEqual(proc_loud.returncode, 0, proc_loud.stderr + proc_loud.stdout)
            self.assertAlmostEqual(_dominant_freq_hz(out_loud, 2.05, 0.45), 880.0, delta=15.0)
            rms_loud = _window_rms_db(out_loud, 2.05, 0.45)

            # 3) Edit ONLY manifest.json target_peak_db (-30 -> -42 dB) with ZERO code edits
            manifest_doc["cue_presets"]["beacon-880"]["target_peak_db"] = -42.0
            custom_manifest.write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")

            out_soft = proj / "edit" / "out_soft.wav"
            proc_soft = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb),
                "--voice", str(voice),
                "--out", str(out_soft),
                "--sfx-manifest", str(custom_manifest),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertEqual(proc_soft.returncode, 0, proc_soft.stderr + proc_soft.stdout)
            rms_soft = _window_rms_db(out_soft, 2.05, 0.45)
            self.assertGreater(rms_loud - rms_soft, 9.0, f"Expected ~12 dB drop, got {rms_loud:.2f} vs {rms_soft:.2f}")

            # 4) Requesting an omitted preset ("riser") fails — proves zero hardcoded fallback dict
            sb_missing = proj / "sb_missing.json"
            sb_missing.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 6.0,
                "shots": [
                    {"id": "M02", "kind": "motion", "startSec": 2.0, "endSec": 5.0, "soundCues": ["riser"]},
                ],
            }), encoding="utf-8")
            proc_missing = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb_missing),
                "--voice", str(voice),
                "--out", str(proj / "edit" / "out_missing.wav"),
                "--sfx-manifest", str(custom_manifest),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertNotEqual(proc_missing.returncode, 0, "Omitted preset must not resolve from hardcoded fallback")

            # 5) Broken manifest referencing nonexistent SFX id fails validation cleanly
            bad_manifest = sfx_custom_dir / "bad_manifest.json"
            bad_manifest.write_text(json.dumps({
                "version": 1,
                "items": [],
                "soundscape_items": [],
                "cue_presets": {
                    "broken": {"id": "does-not-exist", "role": "land", "target_peak_db": -20.0}
                },
            }), encoding="utf-8")
            sys.path.insert(0, str(ROOT / "helpers"))
            import sound_design  # noqa: E402

            with self.assertRaises(ValueError):
                sound_design.load_cue_presets(bad_manifest)

            proc_bad = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb),
                "--voice", str(voice),
                "--out", str(proj / "edit" / "out_bad.wav"),
                "--sfx-manifest", str(bad_manifest),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertNotEqual(proc_bad.returncode, 0)

    @unittest.skipUnless(FFMPEG, "needs ffmpeg")
    def test_lead_offset_is_data_driven_from_manifest_with_zero_name_branching(self) -> None:
        # 1) All built-in lead presets explicitly declare numeric lead_offset in assets/sfx/manifest.json
        doc = json.loads(SFX_MANIFEST.read_text(encoding="utf-8"))
        lead_presets = {k: v for k, v in doc["cue_presets"].items() if v.get("role") == "lead"}
        self.assertEqual(set(lead_presets.keys()), {"swell", "warm-swell", "riser", "motion-riser-warm"})
        self.assertAlmostEqual(lead_presets["riser"]["lead_offset"], 1.15)
        self.assertAlmostEqual(lead_presets["motion-riser-warm"]["lead_offset"], 1.15)
        self.assertAlmostEqual(lead_presets["swell"]["lead_offset"], 0.30)
        self.assertAlmostEqual(lead_presets["warm-swell"]["lead_offset"], 0.30)

        # 2) Custom manifest lead_offset shifts cue placement; preset containing 'riser' without lead_offset uses default 0.30
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sfx_dir = root / "lead_sfx"
            sfx_dir.mkdir()
            _make_tone_wav(sfx_dir / "ping_1200.wav", dur_s=0.35, freq_hz=1200.0, amp=0.5)
            custom_manifest = sfx_dir / "manifest.json"
            custom_manifest.write_text(json.dumps({
                "version": 1,
                "license": "CC0-1.0",
                "items": [],
                "soundscape_items": [
                    {"id": "ping-1200", "file": "ping_1200.wav", "kind": "lead", "duration_s": 0.35, "license": "CC0-1.0"},
                ],
                "cue_presets": {
                    "early-lead": {
                        "id": "ping-1200",
                        "role": "lead",
                        "lead_offset": 1.60,
                        "target_peak_db": -28.0,
                        "fade_in": 0.01,
                        "fade_out": 0.04,
                    },
                    "custom-riser-default": {
                        "id": "ping-1200",
                        "role": "lead",
                        "target_peak_db": -28.0,
                        "fade_in": 0.01,
                        "fade_out": 0.04,
                    },
                },
            }, indent=2), encoding="utf-8")

            proj = root / "proj"
            (proj / "edit").mkdir(parents=True)
            voice = _make_tone_wav(proj / "edit" / "voice_polish.wav", dur_s=6.0, freq_hz=220.0, amp=0.222)

            # A) early-lead (lead_offset=1.60) on shot startSec=3.0 -> cue starts at 1.40s (1.40..1.75s)
            sb_early = proj / "sb_early.json"
            sb_early.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 6.0,
                "shots": [
                    {"id": "M01", "kind": "motion", "startSec": 3.0, "endSec": 5.5, "soundCues": ["early-lead"]},
                ],
            }), encoding="utf-8")
            out_early = proj / "edit" / "out_early.wav"
            p_early = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb_early), "--voice", str(voice), "--out", str(out_early),
                "--sfx-manifest", str(custom_manifest), "--broll-bed", "off", "--allow-quiet", "--json",
            ], capture_output=True, text=True)
            self.assertEqual(p_early.returncode, 0, p_early.stderr + p_early.stdout)
            self.assertGreater(_window_rms_db(out_early, 1.45, 0.25), -45.0)
            self.assertLess(_window_rms_db(out_early, 2.50, 0.35), -80.0)

            # B) custom-riser-default (contains 'riser' in name, omits lead_offset) -> uses default 0.30 -> starts at 2.70s, NOT 1.85s
            sb_def = proj / "sb_def.json"
            sb_def.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 6.0,
                "shots": [
                    {"id": "M01", "kind": "motion", "startSec": 3.0, "endSec": 5.5, "soundCues": ["custom-riser-default"]},
                ],
            }), encoding="utf-8")
            out_def = proj / "edit" / "out_def.wav"
            p_def = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "--storyboard", str(sb_def), "--voice", str(voice), "--out", str(out_def),
                "--sfx-manifest", str(custom_manifest), "--broll-bed", "off", "--allow-quiet", "--json",
            ], capture_output=True, text=True)
            self.assertEqual(p_def.returncode, 0, p_def.stderr + p_def.stdout)
            self.assertGreater(_window_rms_db(out_def, 2.75, 0.25), -45.0)
            self.assertLess(_window_rms_db(out_def, 1.85, 0.30), -80.0)


def _make_clean_music_wav(path: Path, dur_s: float) -> Path:
    n = int(round(dur_s * SR))
    t = np.arange(n, dtype=np.float64) / SR
    mono = (
        0.22 * np.sin(2.0 * math.pi * 110.0 * t)
        + 0.22 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.16 * np.sin(2.0 * math.pi * 330.0 * t)
    ).astype(np.float32)
    return _write_stereo_wav(path, np.column_stack([mono, mono]))


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class SoundscapePositionalProjectCliTests(unittest.TestCase):
    def test_build_with_positional_project_resolves_defaults_and_passes_loudness_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Layout A: <project>/storyboard.json + edit/_engineering/voice_polish.wav -> edit/_engineering/soundscape.wav
            proj_a = root / "proj_a"
            (proj_a / "material").mkdir(parents=True)
            (proj_a / "edit" / "_engineering").mkdir(parents=True)
            _make_tone_wav(proj_a / "edit" / "_engineering" / "voice_polish.wav", dur_s=8.0, freq_hz=220.0, amp=0.222)
            _make_clean_music_wav(proj_a / "material" / "bed.wav", dur_s=6.0)
            (proj_a / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 8.0,
                "shots": [
                    {"id": "V01", "kind": "footage", "startSec": 0.0, "endSec": 5.0, "clip": "material/bed.wav", "clipIn": 0.0, "clipOut": 5.0},
                    {"id": "M01", "kind": "motion", "startSec": 5.0, "endSec": 8.0, "soundCues": ["riser", "sub-drop", "reveal-chime"]},
                ],
            }), encoding="utf-8")

            proc_a = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "build", str(proj_a), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_a.returncode, 0, proc_a.stderr + proc_a.stdout)
            info_a = json.loads(proc_a.stdout)
            expected_out_a = (proj_a / "edit" / "_engineering" / "soundscape.wav").resolve()
            self.assertTrue(info_a["ok"])
            self.assertEqual(Path(info_a["out"]).resolve(), expected_out_a)
            self.assertTrue(expected_out_a.is_file())
            self.assertTrue(-37.0 <= info_a["stem"]["lufs"] <= -30.0, info_a["stem"])
            self.assertLessEqual(info_a["stem"]["true_peak_dbtp"], -13.5)
            self.assertTrue(-14.2 <= info_a["combined"]["lufs"] <= -13.4, info_a["combined"])
            self.assertLessEqual(info_a["combined"]["true_peak_dbtp"], -1.0)

            # Layout B: <project>/edit/storyboard.json + <project>/edit/voice_polish.wav
            proj_b = root / "proj_b"
            (proj_b / "edit").mkdir(parents=True)
            _make_tone_wav(proj_b / "edit" / "voice_polish.wav", dur_s=5.0, freq_hz=220.0, amp=0.222)
            (proj_b / "edit" / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 5.0,
                "shots": [
                    {"id": "M01", "kind": "motion", "startSec": 1.0, "endSec": 4.5, "soundCues": ["whoosh", "card-snap"]},
                ],
            }), encoding="utf-8")

            proc_b = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "build", str(proj_b), "--broll-bed", "off", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_b.returncode, 0, proc_b.stderr + proc_b.stdout)
            info_b = json.loads(proc_b.stdout)
            self.assertTrue(info_b["ok"])
            self.assertEqual(
                Path(info_b["out"]).resolve(),
                (proj_b / "edit" / "_engineering" / "soundscape.wav").resolve(),
            )

            # Layout C: fallback to edit/cut.mp4 when no voice_polish.wav exists
            proj_c = root / "proj_c"
            (proj_c / "edit").mkdir(parents=True)
            tmp_voice = _make_tone_wav(root / "tmp_cut_audio.wav", dur_s=5.0, freq_hz=220.0, amp=0.222)
            cut_mp4 = proj_c / "edit" / "cut.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=32x32:r=10:d=5.0",
                "-i", str(tmp_voice),
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-shortest", str(cut_mp4),
            ], check=True)
            (proj_c / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 5.0,
                "shots": [
                    {"id": "M01", "kind": "motion", "startSec": 1.0, "endSec": 4.5, "soundCues": ["sub-drop"]},
                ],
            }), encoding="utf-8")

            proc_c = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "build", str(proj_c), "--broll-bed", "off", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_c.returncode, 0, proc_c.stderr + proc_c.stdout)
            info_c = json.loads(proc_c.stdout)
            self.assertTrue(info_c["ok"])
            self.assertEqual(Path(info_c["combined"]["voice"]).resolve(), cut_mp4.resolve())
            self.assertEqual(
                Path(info_c["out"]).resolve(),
                (proj_c / "edit" / "_engineering" / "soundscape.wav").resolve(),
            )

    def test_build_positional_project_allows_overrides_and_keeps_named_flags_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj"
            (proj / "edit" / "_engineering").mkdir(parents=True)
            default_voice = _make_tone_wav(proj / "edit" / "_engineering" / "voice_polish.wav", dur_s=5.0, freq_hz=220.0, amp=0.222)
            alt_voice = _make_tone_wav(root / "alt_voice.wav", dur_s=5.0, freq_hz=240.0, amp=0.222)
            default_sb = proj / "storyboard.json"
            default_sb.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 5.0,
                "shots": [{"id": "M01", "kind": "motion", "startSec": 1.0, "endSec": 4.0, "soundCues": ["whoosh"]}],
            }), encoding="utf-8")
            alt_sb = root / "alt_sb.json"
            alt_sb.write_text(json.dumps({
                "version": "storyboard/3",
                "totalSec": 5.0,
                "shots": [{"id": "M99", "kind": "motion", "startSec": 1.0, "endSec": 4.0, "soundCues": ["card-snap", "chime"]}],
            }), encoding="utf-8")

            # 1) Positional project with explicit --storyboard / --voice / --out overrides
            custom_out = root / "override_soundscape.wav"
            proc_override = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build", str(proj),
                "--storyboard", str(alt_sb),
                "--voice", str(alt_voice),
                "--out", str(custom_out),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertEqual(proc_override.returncode, 0, proc_override.stderr + proc_override.stdout)
            info_ov = json.loads(proc_override.stdout)
            self.assertEqual(Path(info_ov["out"]).resolve(), custom_out.resolve())
            self.assertEqual(Path(info_ov["combined"]["voice"]).resolve(), alt_voice.resolve())
            self.assertEqual(info_ov["sfx_cue_count"], 2)
            self.assertTrue(custom_out.is_file())
            self.assertFalse((proj / "edit" / "_engineering" / "soundscape.wav").exists())

            # 2) Backward-compatible named-flag invocation without positional project
            legacy_out = root / "legacy_out.wav"
            proc_legacy = subprocess.run([
                sys.executable, str(SOUND_DESIGN), "build",
                "-s", str(default_sb),
                "-v", str(default_voice),
                "-o", str(legacy_out),
                "--broll-bed", "off",
                "--json",
            ], capture_output=True, text=True)
            self.assertEqual(proc_legacy.returncode, 0, proc_legacy.stderr + proc_legacy.stdout)
            self.assertTrue(legacy_out.is_file())

            # 3) Missing positional project AND missing required named flags -> exit 2
            proc_missing = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "build", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_missing.returncode, 2)

            # 4) Nonexistent positional project directory -> exit 2
            proc_nodir = subprocess.run(
                [sys.executable, str(SOUND_DESIGN), "build", str(root / "does_not_exist"), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_nodir.returncode, 2)


SPEC_LINT = ROOT / "helpers" / "_internal" / "spec_lint.py"
REFS_DIR = ROOT / "references"


def _make_style_section(
    slug: str,
    *,
    title: str = "动态新风格",
    leading_words: int = 3,
    grammar_bullets: int = 1,
    rules: int = 2,
    extra_lines: int = 0,
    include_grammar: bool = True,
) -> str:
    lines = [
        f"## {slug} · {title}",
        "",
        "### 风格领词（Style Leading Words）",
    ]
    for i in range(1, leading_words + 1):
        lines.append(f"- **Dynamic Concept {i}**：第 {i} 组视觉先验词描述。")
    lines.append("")
    if include_grammar:
        lines.append("### 镜头与声画语法")
        for i in range(1, grammar_bullets + 1):
            lines.append(f"- 镜头与声画联动语法条目 {i}。")
        lines.append("")
    lines.append("### 高频规则")
    for i in range(1, rules + 1):
        lines.append(f"- **规则 {i}**：可核查的正向执行准则。")
    for i in range(extra_lines):
        lines.append(f"- 附加冗余行 {i + 1}")
    return "\n".join(lines) + "\n"


def _run_spec_lint(spec_dir: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SPEC_LINT), "--spec-dir", str(spec_dir), "--skill-root", str(ROOT), "--json"],
        capture_output=True, text=True,
    )
    payload = json.loads(proc.stdout)
    return proc.returncode, payload


class DynamicSpecLintTests(unittest.TestCase):
    def test_spec_lint_dynamically_accepts_added_and_removed_styles_without_code_edits(self) -> None:
        sys.path.insert(0, str(ROOT / "helpers" / "_internal"))
        import spec_lint  # noqa: E402

        self.assertFalse(hasattr(spec_lint, "STYLE_SLUGS"), "STYLE_SLUGS hardcoded tuple must be removed")

        with tempfile.TemporaryDirectory() as td:
            spec_dir = Path(td)
            author_text = (REFS_DIR / "author-spec.md").read_text(encoding="utf-8")
            style_text = (REFS_DIR / "style-spec.md").read_text(encoding="utf-8")
            (spec_dir / "author-spec.md").write_text(author_text, encoding="utf-8")
            (spec_dir / "style-spec.md").write_text(style_text, encoding="utf-8")

            # 1) Baseline repo copy passes and reports all 6 declared styles
            rc0, res0 = _run_spec_lint(spec_dir)
            self.assertEqual(rc0, 0, res0)
            self.assertTrue(res0["ok"])
            self.assertEqual(
                res0["styles"],
                ["line-art", "business-report", "collage", "concept-film", "lifestyle-cult", "studio-motion-ui"],
            )

            # 2) Add a brand-new 7th style `kinetic-editorial` (table + section) -> passes dynamically
            added_table = style_text.replace(
                "| `studio-motion-ui` | 物理交互界面 | 明暗双极工作室光场、物理弹簧触感与声谱响应 |",
                "| `studio-motion-ui` | 物理交互界面 | 明暗双极工作室光场、物理弹簧触感与声谱响应 |\n"
                "| `kinetic-editorial` | 动态杂志 | 高反差版式编排与节奏推进 |",
            )
            added_full = added_table.replace(
                "## 边界：元素级处理不进这里",
                _make_style_section("kinetic-editorial", title="动态杂志") + "\n## 边界：元素级处理不进这里",
            )
            (spec_dir / "style-spec.md").write_text(added_full, encoding="utf-8")
            rc1, res1 = _run_spec_lint(spec_dir)
            self.assertEqual(rc1, 0, res1)
            self.assertIn("kinetic-editorial", res1["styles"])
            self.assertEqual(len(res1["styles"]), 7)

            # 3) Remove an existing style (`collage`) from table + body -> passes dynamically
            lines = added_full.splitlines()
            trimmed_lines: list[str] = []
            skipping_collage = False
            for ln in lines:
                if ln.startswith("| `collage` |"):
                    continue
                if ln.startswith("## collage "):
                    skipping_collage = True
                    continue
                if skipping_collage and ln.startswith("## "):
                    skipping_collage = False
                if not skipping_collage:
                    trimmed_lines.append(ln)
            (spec_dir / "style-spec.md").write_text("\n".join(trimmed_lines) + "\n", encoding="utf-8")
            rc2, res2 = _run_spec_lint(spec_dir)
            self.assertEqual(rc2, 0, res2)
            self.assertNotIn("collage", res2["styles"])
            self.assertIn("kinetic-editorial", res2["styles"])
            self.assertEqual(len(res2["styles"]), 6)

            # 4) Standalone style-spec.md without `## 风格清单` table declaring a new style -> passes
            (spec_dir / "style-spec.md").write_text(
                "# 风格规范\n\n" + _make_style_section("paper-lab", title="纸本实验室"),
                encoding="utf-8",
            )
            rc3, res3 = _run_spec_lint(spec_dir)
            self.assertEqual(rc3, 0, res3)
            self.assertEqual(res3["styles"], ["paper-lab"])

    def test_spec_lint_rejects_zero_styles_malformed_dynamic_styles_and_inventory_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spec_dir = Path(td)
            author_text = (REFS_DIR / "author-spec.md").read_text(encoding="utf-8")
            (spec_dir / "author-spec.md").write_text(author_text, encoding="utf-8")

            # 1) Zero declared styles -> fails cleanly
            (spec_dir / "style-spec.md").write_text("# 风格规范\n\n## 边界：说明\n\n无风格定义。\n", encoding="utf-8")
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("未定义任何风格节" in p for p in res["problems"]), res)

            # 2) New dynamic style with too few Style Leading Words (2 < 3) -> fails
            (spec_dir / "style-spec.md").write_text(
                "# 风格规范\n\n" + _make_style_section("short-words", leading_words=2),
                encoding="utf-8",
            )
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("short-words" in p and "Style Leading Words" in p for p in res["problems"]), res)

            # 3) New dynamic style with too many Style Leading Words (6 > 5) -> fails
            (spec_dir / "style-spec.md").write_text(
                "# 风格规范\n\n" + _make_style_section("many-words", leading_words=6),
                encoding="utf-8",
            )
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("many-words" in p and "Style Leading Words" in p for p in res["problems"]), res)

            # 4) New dynamic style with empty grammar section -> fails
            (spec_dir / "style-spec.md").write_text(
                "# 风格规范\n\n" + _make_style_section("empty-grammar", grammar_bullets=0),
                encoding="utf-8",
            )
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("empty-grammar" in p and "镜头与声画语法" in p for p in res["problems"]), res)

            # 5) New dynamic style exceeding rule budget (>4) or line cap (>45) -> fails
            (spec_dir / "style-spec.md").write_text(
                "# 风格规范\n\n" + _make_style_section("over-budget", rules=5, extra_lines=35),
                encoding="utf-8",
            )
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("高频规则" in p and "上限" in p for p in res["problems"]), res)
            self.assertTrue(any("行" in p and "上限" in p for p in res["problems"]), res)

            # 6) Duplicate style section -> fails
            dup = _make_style_section("fresh-style") + "\n" + _make_style_section("fresh-style")
            (spec_dir / "style-spec.md").write_text("# 风格规范\n\n" + dup, encoding="utf-8")
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("重复风格节" in p and "fresh-style" in p for p in res["problems"]), res)

            # 7) Malformed style heading syntax (non kebab-case ASCII identifier) -> fails
            bad_heading = _make_style_section("fresh-style") + "\n" + _make_style_section("Bad_Style")
            (spec_dir / "style-spec.md").write_text("# 风格规范\n\n" + bad_heading, encoding="utf-8")
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("Bad_Style" in p for p in res["problems"]), res)

            # 8) Inventory table vs section mismatch (unlisted section & missing declared section) -> fails
            drift = (
                "## 风格清单\n\n"
                "| slug | 风格 |\n"
                "|---|---|\n"
                "| `declared-ok` | 正常 |\n"
                "| `ghost-style` | 缺少正文 |\n\n"
                + _make_style_section("declared-ok")
                + "\n"
                + _make_style_section("unlisted-style")
            )
            (spec_dir / "style-spec.md").write_text(drift, encoding="utf-8")
            rc, res = _run_spec_lint(spec_dir)
            self.assertEqual(rc, 1)
            self.assertTrue(any("unlisted-style" in p for p in res["problems"]), res)
            self.assertTrue(any("ghost-style" in p for p in res["problems"]), res)


if __name__ == "__main__":
    unittest.main()
