#!/usr/bin/env python3
"""Black-box Seam 1 tests: declarative frame presets, bgColor passthrough, and per-shot hybrid Remotion render."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
FRAME_SCRIPT = HELPERS / "frame.py"
DELIVER_SCRIPT = HELPERS / "deliver.py"
FILM_SCRIPT = HELPERS / "film.py"

for _p in (str(HELPERS), str(INTERNAL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _geometry  # noqa: E402
import deliver  # noqa: E402
import remotion_gates  # noqa: E402
import remotion_runtime  # noqa: E402
import verify_delivery  # noqa: E402
from _edl import edl_digest  # noqa: E402


def _have_media_tools() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _make_color_video(path: Path, *, size: str, dur: float, color: str, fps: int = 30,
                      vf: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
        "-i", f"color=c={color}:s={size}:r={fps}:d={dur:.3f}",
    ]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)


def _make_person_video(path: Path, *, size: str = "720x1280", dur: float = 2.0, fps: int = 30) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
        "-i", f"testsrc2=s={size}:r={fps}:d={dur:.3f}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
    ], check=True)


def _make_tone_audio(path: Path, *, dur: float, freq: int = 330) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
        "-i", f"sine=frequency={freq}:duration={dur:.3f}",
        "-ar", "48000", "-ac", "2", "-c:a", "aac", "-b:a", "192k", str(path),
    ], check=True)


def _seed_edl(project: Path, dur: float) -> None:
    edit = project / "edit"
    edit.mkdir(parents=True, exist_ok=True)
    edl = edit / "edl.json"
    edl.write_text(json.dumps({"ranges": [{"start": 0.0, "end": dur}]}), encoding="utf-8")
    (edit / "segment_durations.json").write_text(json.dumps({
        "final": {"durations": [dur], "total_s": dur, "edl_sha256": edl_digest(edl)},
    }), encoding="utf-8")


def _sample_rgb(video: Path, at_sec: float, x: int, y: int) -> tuple[int, int, int]:
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", f"{at_sec:.3f}", "-i", str(video),
            "-vf", f"format=rgb24,crop=1:1:{x}:{y}", "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        capture_output=True,
        check=True,
    )
    raw = proc.stdout
    if len(raw) < 3:
        raise AssertionError(f"failed to sample pixel at ({x},{y}) t={at_sec}: got {len(raw)} bytes")
    return raw[0], raw[1], raw[2]


def _run_deliver(project: Path, *extra: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, DSH_TEST="1")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(DELIVER_SCRIPT), str(project), "--skip-gate", "--json", *extra],
        env=env, capture_output=True, text=True, check=False,
    )


def _run_frame(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAME_SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class DeclarativeFramePresetTests(unittest.TestCase):
    def test_builtin_declarative_preset_files_exist_and_resolve_via_cli(self) -> None:
        frames_dir = ROOT / "assets" / "frames"
        for name in ("vertical-zine-head", "vertical-portrait", "landscape-16x9"):
            self.assertTrue((frames_dir / f"{name}.json").is_file(), f"missing preset JSON: {name}.json")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1) vertical-zine-head (omitting canvas still picks preset's 1080x1920 + breathing stage)
            tok_zine = root / "zine.json"
            tok_zine.write_text(json.dumps({"framePreset": "vertical-zine-head"}), encoding="utf-8")
            p_zine = _run_frame("resolve", "--tokens", str(tok_zine), "--json")
            self.assertEqual(p_zine.returncode, 0, p_zine.stdout + p_zine.stderr)
            g_zine = json.loads(p_zine.stdout)
            self.assertEqual((g_zine["width"], g_zine["height"], g_zine["fps"]), (1080, 1920, 30))
            self.assertEqual(g_zine["bgColor"], "#0A0B0E")
            self.assertEqual(g_zine["personSlot"], {"x": 412, "y": 42, "w": 256, "h": 256})
            self.assertEqual(g_zine["captionSafe"], {"x": 0, "y": 1440, "w": 1080, "h": 480})
            self.assertEqual(g_zine["stage"], {"x": 0, "y": 430, "w": 1080, "h": 880})
            self.assertFalse(_geometry.box_intersects(g_zine["stage"], g_zine["personSlot"]))
            self.assertFalse(_geometry.box_intersects(g_zine["stage"], g_zine["captionSafe"]))

            # 2) vertical-portrait (comfortable breathing stage y=430..1310 inside 1080x1920)
            tok_port = root / "portrait.json"
            tok_port.write_text(json.dumps({"framePreset": "vertical-portrait"}), encoding="utf-8")
            p_port = _run_frame("resolve", "--tokens", str(tok_port), "--json")
            self.assertEqual(p_port.returncode, 0, p_port.stdout + p_port.stderr)
            g_port = json.loads(p_port.stdout)
            self.assertEqual((g_port["width"], g_port["height"], g_port["fps"]), (1080, 1920, 30))
            self.assertEqual(g_port["bgColor"], "#0A0B0E")
            self.assertEqual(g_port["stage"], {"x": 0, "y": 430, "w": 1080, "h": 880})
            self.assertFalse(_geometry.box_intersects(g_port["stage"], g_port["personSlot"]))
            self.assertFalse(_geometry.box_intersects(g_port["stage"], g_port["captionSafe"]))

            # 3) landscape-16x9
            tok_land = root / "land.json"
            tok_land.write_text(json.dumps({"framePreset": "landscape-16x9"}), encoding="utf-8")
            p_land = _run_frame("resolve", "--tokens", str(tok_land), "--json")
            self.assertEqual(p_land.returncode, 0, p_land.stdout + p_land.stderr)
            g_land = json.loads(p_land.stdout)
            self.assertEqual((g_land["width"], g_land["height"], g_land["fps"]), (1920, 1080, 30))
            self.assertEqual(g_land["bgColor"], "#0A0B0E")
            self.assertEqual(g_land["personSlot"], {"x": 0, "y": 0, "w": 620, "h": 1080})
            self.assertEqual(g_land["captionSafe"], {"x": 0, "y": 885, "w": 1920, "h": 195})
            self.assertEqual(g_land["stage"], {"x": 620, "y": 0, "w": 1300, "h": 885})

    def test_preset_linear_scaling_and_project_level_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            # Half-resolution vertical-portrait @ 60fps + custom bgColor override (#abc -> #AABBCC)
            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 60},
                "bgColor": "#1e3a5f",
            }), encoding="utf-8")
            proc = _run_frame("resolve", str(proj), "--json")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            geo = json.loads(proc.stdout)
            self.assertEqual((geo["width"], geo["height"], geo["fps"]), (540, 960, 60))
            self.assertEqual(geo["bgColor"], "#1E3A5F")
            self.assertEqual(geo["stage"], {"x": 0, "y": 215, "w": 540, "h": 440})
            self.assertEqual(geo["captionSafe"], {"x": 0, "y": 720, "w": 540, "h": 240})
            self.assertFalse(_geometry.box_intersects(geo["stage"], geo["personSlot"]))
            self.assertFalse(_geometry.box_intersects(geo["stage"], geo["captionSafe"]))

            # Project-level explicit valid stage + 3-digit hex bgColor override
            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-zine-head",
                "bgColor": "#246",
                "stage": {"x": 40, "y": 380, "w": 1000, "h": 960},
            }), encoding="utf-8")
            proc2 = _run_frame("resolve", str(proj), "--json")
            self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
            geo2 = json.loads(proc2.stdout)
            self.assertEqual(geo2["bgColor"], "#224466")
            self.assertEqual(geo2["stage"], {"x": 40, "y": 380, "w": 1000, "h": 960})

    def test_kernel_has_no_hardcoded_preset_name_branch_and_loads_arbitrary_preset_json(self) -> None:
        src = (INTERNAL / "_geometry.py").read_text(encoding="utf-8")
        self.assertNotIn("vertical-zine-head", src, "_geometry.py must not hardcode specific preset names")
        self.assertNotIn("is_vertical_zine", src)

        # Adding a brand-new declarative preset JSON works without touching kernel code
        with tempfile.TemporaryDirectory() as td:
            presets_dir = Path(td) / "frames"
            presets_dir.mkdir()
            (presets_dir / "square-zine-1x1.json").write_text(json.dumps({
                "framePreset": "square-zine-1x1",
                "canvas": {"w": 1080, "h": 1080, "fps": 25},
                "bgColor": "#151922",
                "personSlot": {"x": 0, "y": 0, "w": 1080, "h": 180},
                "captionSafe": {"x": 0, "y": 900, "w": 1080, "h": 180},
                "stage": {"x": 60, "y": 240, "w": 960, "h": 600},
            }), encoding="utf-8")
            geo = _geometry.resolve_project_frame(
                frame_tokens={"framePreset": "square-zine-1x1", "canvas": {"w": 540, "h": 540, "fps": 25}},
                presets_dir=presets_dir,
            )
            self.assertEqual((geo["width"], geo["height"], geo["fps"]), (540, 540, 25))
            self.assertEqual(geo["bgColor"], "#151922")
            self.assertEqual(geo["personSlot"], {"x": 0, "y": 0, "w": 540, "h": 90})
            self.assertEqual(geo["captionSafe"], {"x": 0, "y": 450, "w": 540, "h": 90})
            self.assertEqual(geo["stage"], {"x": 30, "y": 120, "w": 480, "h": 300})

    def test_invalid_explicit_stage_and_bg_color_are_deterministically_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            invalid_cases = (
                (
                    "overlap_person",
                    {
                        "framePreset": "vertical-zine-head",
                        "stage": {"x": 0, "y": 150, "w": 1080, "h": 800},
                    },
                    "personSlot",
                ),
                (
                    "overlap_caption",
                    {
                        "framePreset": "vertical-portrait",
                        "stageBox": {"x": 0, "y": 500, "w": 1080, "h": 1100},
                    },
                    "captionSafe",
                ),
                (
                    "out_of_bounds",
                    {
                        "framePreset": "landscape-16x9",
                        "stage": {"x": 700, "y": 0, "w": 1400, "h": 800},
                    },
                    "画布边界",
                ),
                (
                    "non_positive_stage",
                    {
                        "framePreset": "landscape-16x9",
                        "stage": {"x": 700, "y": 0, "w": 0, "h": 500},
                    },
                    "大于 0",
                ),
                (
                    "invalid_bg_color",
                    {
                        "framePreset": "vertical-portrait",
                        "bgColor": "not-a-hex",
                    },
                    "bgColor",
                ),
                (
                    "traversal_preset",
                    {
                        "framePreset": "../etc/passwd",
                    },
                    "framePreset",
                ),
                (
                    "unknown_preset_without_overrides",
                    {
                        "framePreset": "vertical-typo-nonexistent",
                    },
                    "vertical-zine-head",
                ),
            )
            for label, doc, expected_hint in invalid_cases:
                with self.subTest(case=label):
                    tok = root / f"{label}.json"
                    tok.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        _geometry.resolve_project_frame(frame_tokens=doc)
                    cli = _run_frame("resolve", "--tokens", str(tok), "--json")
                    self.assertNotEqual(cli.returncode, 0, cli.stdout + cli.stderr)
                    self.assertIn(expected_hint, cli.stderr)

            # Unknown preset label alongside explicit personSlot/captionSafe resolves honestly as "custom"
            custom_geo = _geometry.resolve_project_frame(frame_tokens={
                "framePreset": "my-custom-label",
                "canvas": {"w": 1080, "h": 1920, "fps": 30},
                "personSlot": {"x": 0, "y": 0, "w": 1080, "h": 400},
                "captionSafe": {"x": 0, "y": 1500, "w": 1080, "h": 420},
            })
            self.assertEqual(custom_geo["framePreset"], "custom")
            self.assertEqual(custom_geo["stage"], {"x": 0, "y": 400, "w": 1080, "h": 1100})

            # Legacy retired recompose.json must NOT be loaded by _geometry, state_fingerprint, or deliver
            import state_fingerprint  # noqa: E402
            legacy_proj = root / "legacy_recompose_ignored"
            legacy_proj.mkdir()
            (legacy_proj / "project.yaml").write_text("slug: legacy\ncapabilities: []\n", encoding="utf-8")
            (legacy_proj / "recompose.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 1080, "h": 1920, "fps": 30},
            }), encoding="utf-8")
            leg_geo = _geometry.resolve_project_frame(legacy_proj)
            self.assertNotEqual(leg_geo["source"], "recompose.json")
            self.assertNotIn("recompose.json", state_fingerprint.source_paths(legacy_proj))
            self.assertTrue(deliver._is_pure_talking_project(legacy_proj))

            # Overriding personSlot without explicit stage keeps disjoint invariant automatically
            proj = root / "override_person_only"
            proj.mkdir()
            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "personSlot": {"x": 0, "y": 0, "w": 1080, "h": 520},
            }), encoding="utf-8")
            ok_cli = _run_frame("resolve", str(proj), "--json")
            self.assertEqual(ok_cli.returncode, 0, ok_cli.stdout + ok_cli.stderr)
            ok_geo = json.loads(ok_cli.stdout)
            self.assertFalse(_geometry.box_intersects(ok_geo["stage"], ok_geo["personSlot"]))
            self.assertFalse(_geometry.box_intersects(ok_geo["stage"], ok_geo["captionSafe"]))
            self.assertEqual(ok_geo["stage"], {"x": 0, "y": 520, "w": 1080, "h": 920})

            # deliver.py also cleanly blocks invalid frame.json with non-zero exit & structured JSON report
            bad_proj = root / "bad_frame_deliver"
            (bad_proj / "edit").mkdir(parents=True)
            (bad_proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "stage": {"x": 0, "y": 100, "w": 1080, "h": 1500},
            }), encoding="utf-8")
            env = dict(os.environ, DSH_TEST="1")
            deliv = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(bad_proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(deliv.returncode, 1, deliv.stdout + deliv.stderr)
            payload = json.loads(deliv.stdout)
            self.assertFalse(payload["ok"])
            self.assertTrue(any(not c["ok"] and "画框" in c["name"] for c in payload["checks"]), payload)


@unittest.skipUnless(_have_media_tools(), "需要 ffmpeg/ffprobe")
class DeliverBgColorPassthroughTests(unittest.TestCase):
    def test_deliver_has_no_hardcoded_11131a_and_passes_resolved_bg_color_to_output_pixels(self) -> None:
        deliver_src = (HELPERS / "deliver.py").read_text(encoding="utf-8").lower()
        self.assertNotIn("11131a", deliver_src, "deliver.py must consume resolved bgColor instead of hardcoded #11131a")

        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "bg_passthrough").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "material").mkdir(parents=True)

            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0, freq=330)
            # 16:9 orange clip letterboxed inside 540x960 vertical-portrait stage (y=215..655)
            _make_color_video(proj / "material" / "clip.mp4", size="640x360", dur=2.0, color="0xFF9933")
            _seed_edl(proj, 2.0)

            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "framePreset": "vertical-portrait",
                "shots": [
                    {"id": "T01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 1.0},
                    {
                        "id": "V01", "kind": "footage", "engine": "ffmpeg-cut",
                        "startSec": 1.0, "endSec": 2.0,
                        "clip": "material/clip.mp4", "clipIn": 0.0, "clipOut": 1.0,
                    },
                ],
            }), encoding="utf-8")

            # Run 1: custom steel-blue bgColor (#1E5A8F -> RGB 30, 90, 143)
            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
                "bgColor": "#1E5A8F",
            }), encoding="utf-8")
            p1 = _run_deliver(proj)
            self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
            vis_out = proj / "成品" / f"{proj.name}_画面成片.mp4"

            # Check talk-only pixel (t=0.5s, center) & footage breathing-band pixel (t=1.5s, y=60) & stage-pad pixel (t=1.5s, y=230)
            for label, t_sec, px, py in (
                ("talk-only", 0.5, 270, 480),
                ("breathing-top", 1.5, 270, 60),
                ("footage-letterbox-pad", 1.5, 270, 230),
            ):
                r, g, b = _sample_rgb(vis_out, t_sec, px, py)
                self.assertAlmostEqual(r, 30, delta=12, msg=f"{label} R mismatch: {(r, g, b)}")
                self.assertAlmostEqual(g, 90, delta=12, msg=f"{label} G mismatch: {(r, g, b)}")
                self.assertAlmostEqual(b, 143, delta=12, msg=f"{label} B mismatch: {(r, g, b)}")

            # Run 2: changing bgColor to plum (#782850 -> RGB 120, 40, 80) invalidates segment cache and updates pixels
            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
                "bgColor": "#782850",
            }), encoding="utf-8")
            p2 = _run_deliver(proj)
            self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
            for label, t_sec, px, py in (
                ("talk-only-updated", 0.5, 270, 480),
                ("breathing-top-updated", 1.5, 270, 60),
            ):
                r, g, b = _sample_rgb(vis_out, t_sec, px, py)
                self.assertAlmostEqual(r, 120, delta=12, msg=f"{label} R mismatch: {(r, g, b)}")
                self.assertAlmostEqual(g, 40, delta=12, msg=f"{label} G mismatch: {(r, g, b)}")
                self.assertAlmostEqual(b, 80, delta=12, msg=f"{label} B mismatch: {(r, g, b)}")


def _probe_nb_frames(video: Path) -> int:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-count_frames",
            "-select_streams", "v:0",
            "-show_entries", "stream=nb_read_frames",
            "-of", "default=nokey=1:noprint_wrappers=1",
            str(video),
        ],
        capture_output=True, text=True, check=True,
    )
    return int(proc.stdout.strip())


def _seed_minimal_remotion_project(proj: Path, *, width: int = 540, height: int = 960,
                                   fps: int = 30, duration_frames: int = 90,
                                   steps_ts: str = "") -> None:
    (proj / "remotion" / "src" / "data").mkdir(parents=True, exist_ok=True)
    (proj / "remotion" / "public").mkdir(parents=True, exist_ok=True)
    (proj / "remotion" / "package.json").write_text(json.dumps({
        "name": "hybrid-test",
        "version": "1.0.0",
        "private": True,
        "dependencies": {"remotion": "4.0.547", "react": "18.3.1"},
    }, indent=2) + "\n", encoding="utf-8")
    (proj / "remotion" / "tsconfig.json").write_text(json.dumps({
        "compilerOptions": {
            "target": "ES2022",
            "module": "ES2022",
            "moduleResolution": "bundler",
            "jsx": "react-jsx",
            "strict": True,
            "esModuleInterop": True,
            "skipLibCheck": True,
            "noEmit": True,
        },
        "include": ["src"],
    }, indent=2) + "\n", encoding="utf-8")
    if steps_ts:
        (proj / "remotion" / "src" / "data" / "anchors.ts").write_text(steps_ts, encoding="utf-8")
    (proj / "remotion" / "src" / "Main.tsx").write_text(
        'import React from "react";\n'
        'import { AbsoluteFill, useCurrentFrame } from "remotion";\n'
        'export const MainComp: React.FC = () => {\n'
        '  const frame = useCurrentFrame();\n'
        '  return (\n'
        '    <AbsoluteFill style={{ backgroundColor: "#142030", alignItems: "center", justifyContent: "center" }}>\n'
        '      <div style={{ width: 320, height: 180, backgroundColor: "#F5EFE6", color: "#0F172A",\n'
        '        display: "flex", alignItems: "center", justifyContent: "center", fontSize: 36, fontWeight: 700 }}>\n'
        '        SHOT {frame}\n'
        '      </div>\n'
        '    </AbsoluteFill>\n'
        '  );\n'
        '};\n',
        encoding="utf-8",
    )
    (proj / "remotion" / "src" / "Root.tsx").write_text(
        'import React from "react";\n'
        'import { Composition } from "remotion";\n'
        'import { MainComp } from "./Main";\n'
        'export const RemotionRoot: React.FC = () => (\n'
        f'  <Composition id="HybridMain" component={{MainComp}} durationInFrames={{{duration_frames}}} '
        f'fps={{{fps}}} width={{{width}}} height={{{height}}} />\n'
        ');\n',
        encoding="utf-8",
    )
    (proj / "remotion" / "src" / "index.ts").write_text(
        'import { registerRoot } from "remotion";\n'
        'import { RemotionRoot } from "./Root";\n'
        'registerRoot(RemotionRoot);\n',
        encoding="utf-8",
    )


@unittest.skipUnless(_have_media_tools(), "需要 ffmpeg/ffprobe")
class HybridPerShotRemotionRenderTests(unittest.TestCase):
    def test_render_remotion_passes_frames_flag_and_rejects_invalid_span(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            _seed_minimal_remotion_project(proj, duration_frames=90)
            rem_dir = proj / "remotion"
            out_mp4 = proj / "shot.mp4"

            with self.assertRaises(ValueError):
                remotion_gates.render_remotion(proj, rem_dir, out_mp4, comp_id="HybridMain", frames=(50, 30))
            with self.assertRaises(ValueError):
                remotion_gates.render_remotion(proj, rem_dir, out_mp4, comp_id="HybridMain", frames=(-1, 10))

            captured_cmds: list[list[str]] = []

            def fake_subproc(cmd, **kwargs):
                captured_cmds.append(list(cmd))
                # Write a dummy output file at the temp path argument (index 4: remotion render entry comp out)
                Path(cmd[4]).write_bytes(b"fake-mp4-bytes")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            fake_home = proj / "rt"
            (fake_home / "node_modules" / ".bin").mkdir(parents=True)
            fake_bin = fake_home / "node_modules" / ".bin" / "remotion"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            with patch.object(remotion_runtime, "ensure_runtime", return_value=fake_home), \
                 patch.object(remotion_runtime, "resolve_browser_executable", return_value=(None, "remotion-managed")), \
                 patch.object(remotion_runtime, "bin_path", return_value=fake_bin), \
                 patch.object(remotion_runtime, "runtime_env", return_value=dict(os.environ)), \
                 patch.object(remotion_gates.subprocess, "run", side_effect=fake_subproc):
                remotion_gates.render_remotion(proj, rem_dir, out_mp4, comp_id="HybridMain", frames=(30, 59))

            self.assertEqual(len(captured_cmds), 1)
            self.assertIn("--frames=30-59", captured_cmds[0])
            self.assertTrue(out_mp4.is_file())

    def test_hybrid_storyboard_renders_only_remotion_shot_frames_and_hits_cache_on_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "hybrid_cache").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "material").mkdir(parents=True)
            _seed_minimal_remotion_project(proj, width=540, height=960, fps=30, duration_frames=90)

            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=3.0)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=3.0, freq=330)
            _make_color_video(proj / "material" / "clip_a.mp4", size="640x360", dur=2.0, color="0xFF7A33")
            _make_color_video(proj / "material" / "clip_b.mp4", size="640x360", dur=2.0, color="0x38BDF8")
            _seed_edl(proj, 3.0)

            frame_path = proj / "frame.json"
            frame_path.write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
                "bgColor": "#142030",
            }), encoding="utf-8")

            sb_path = proj / "storyboard.json"
            sb_doc = {
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "framePreset": "vertical-portrait",
                "capabilities": ["footage", "motion"],
                "shots": [
                    {
                        "id": "V01", "kind": "footage", "engine": "ffmpeg-cut",
                        "startSec": 0.0, "endSec": 1.0,
                        "clip": "material/clip_a.mp4", "clipIn": 0.0, "clipOut": 1.0,
                    },
                    {
                        "id": "M01", "kind": "motion", "engine": "remotion",
                        "startSec": 1.0, "endSec": 2.0,
                    },
                    {
                        "id": "V02", "kind": "footage", "engine": "ffmpeg-cut",
                        "startSec": 2.0, "endSec": 3.0,
                        "clip": "material/clip_b.mp4", "clipIn": 0.0, "clipOut": 1.0,
                    },
                ],
            }
            sb_path.write_text(json.dumps(sb_doc, indent=2), encoding="utf-8")

            calls: list[dict] = []

            def fake_render(project, remotion_dir, out_path, comp_id=None, *, runtime_home=None, frames=None):
                calls.append({"frames": frames, "out_path": Path(out_path)})
                n_fr = (frames[1] - frames[0] + 1) if frames is not None else 90
                dur_s = n_fr / 30.0
                _make_color_video(
                    Path(out_path), size="540x960", dur=dur_s, color="0x142030", fps=30,
                    vf="drawbox=x=110:y=360:w=320:h=220:color=0xF5EFE6@1:t=fill",
                )
                return Path(out_path)

            # Run 0: without --render, missing hybrid shot cache is cleanly rejected
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc0 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=False)
            self.assertEqual(rc0, 1)
            self.assertEqual(calls, [])

            # Run 1: --render invokes Remotion ONLY for M01 frames=(30, 59), never full visuals.mp4
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc1 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc1, 0)
            self.assertEqual([c["frames"] for c in calls], [(30, 59)])
            self.assertFalse((proj / "remotion" / "_render" / "visuals.mp4").exists())

            rep1 = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(rep1["ok"], rep1)
            self.assertTrue(rep1["delivery_ok"], rep1)
            self.assertEqual(rep1["hybrid_remotion"]["mode"], "per-shot")
            self.assertEqual(rep1["hybrid_remotion"]["rendered_count"], 1)
            self.assertEqual(rep1["hybrid_remotion"]["cache_hit_count"], 0)
            shot_meta1 = rep1["hybrid_remotion"]["shots"][0]
            self.assertEqual((shot_meta1["startFrame"], shot_meta1["endFrame"]), (30, 59))
            self.assertTrue(Path(shot_meta1["cachePath"]).is_file())
            self.assertIn("edit/_engineering/.cache/remotion-shots/", Path(shot_meta1["cachePath"]).as_posix())
            self.assertTrue(Path(shot_meta1["clipPath"]).is_file())

            vis_out = proj / "成品" / f"{proj.name}_画面成片.mp4"
            self.assertEqual(_probe_nb_frames(vis_out), 90)
            self.assertAlmostEqual(deliver._duration(vis_out), 3.0, delta=0.05)
            self.assertEqual(verify_delivery.black_spans(vis_out), [])
            # Verify all 3 shots landed at expected timestamps (orange V01, bone M01, cyan V02) & bgColor in breathing band
            r_bg, g_bg, b_bg = _sample_rgb(vis_out, 0.5, 270, 60)
            self.assertAlmostEqual((r_bg, g_bg, b_bg)[0], 20, delta=12)
            self.assertAlmostEqual((r_bg, g_bg, b_bg)[2], 48, delta=12)
            self.assertGreater(deliver._frame_luma(vis_out, 1.5, (200, 150, 170, 400)), 180.0)

            # Run 2: warm rerun hits cache -> 0 new Remotion renders!
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc2 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc2, 0)
            self.assertEqual(len(calls), 1, "second run must reuse cached Remotion shot")
            rep2 = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertEqual(rep2["hybrid_remotion"]["rendered_count"], 0)
            self.assertEqual(rep2["hybrid_remotion"]["cache_hit_count"], 1)

            # Run 3: editing ONLY an ffmpeg-cut footage shot still hits Remotion shot cache!
            sb_doc["shots"][0]["clipIn"] = 0.5
            sb_doc["shots"][0]["clipOut"] = 1.5
            sb_path.write_text(json.dumps(sb_doc, indent=2), encoding="utf-8")
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc3 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc3, 0)
            self.assertEqual(len(calls), 1, "editing footage shot must not invalidate Remotion shot cache")

            # Run 4: editing Remotion source invalidates cache and re-renders M01
            main_tsx = proj / "remotion" / "src" / "Main.tsx"
            main_tsx.write_text(main_tsx.read_text(encoding="utf-8") + "\n// v2\n", encoding="utf-8")
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc4 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc4, 0)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[-1]["frames"], (30, 59))
            rep4 = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertNotEqual(rep4["hybrid_remotion"]["shots"][0]["cacheKey"], shot_meta1["cacheKey"])

            # Run 5: editing frame.json geometry/bgColor also invalidates Remotion shot cache
            frame_path.write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
                "bgColor": "#203040",
            }), encoding="utf-8")
            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_render), \
                 redirect_stdout(io.StringIO()):
                rc5 = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc5, 0)
            self.assertEqual(len(calls), 3)

    def test_pure_remotion_storyboard_uses_full_composition_render_and_rational_non_integer_cuts_close_zero_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()

            # A) Pure-Remotion storyboard -> full composition render (frames=None) into remotion/_render/visuals.mp4
            pure = root / "pure_remotion"
            (pure / "edit" / "_engineering").mkdir(parents=True)
            _seed_minimal_remotion_project(pure, width=540, height=960, fps=30, duration_frames=60)
            _make_person_video(pure / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(pure / "edit" / "_engineering" / "review_audio.m4a", dur=2.0)
            _seed_edl(pure, 2.0)
            (pure / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
            }), encoding="utf-8")
            (pure / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "capabilities": ["motion"],
                "shots": [
                    {"id": "S01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": 1.0},
                    {"id": "S02", "kind": "model", "engine": "remotion", "startSec": 1.0, "endSec": 2.0},
                ],
            }), encoding="utf-8")

            pure_calls: list[object] = []

            def fake_pure_render(project, remotion_dir, out_path, comp_id=None, *, runtime_home=None, frames=None):
                pure_calls.append(frames)
                _make_color_video(
                    Path(out_path), size="540x960", dur=2.0, color="0x0A0B0E", fps=30,
                    vf="drawbox=x=100:y=350:w=340:h=240:color=0xF5EFE6@1:t=fill",
                )
                return Path(out_path)

            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_pure_render), \
                 redirect_stdout(io.StringIO()):
                rc_pure = deliver.deliver(pure, None, None, None, None, pure / "成品", False, True, True, render=True)
            self.assertEqual(rc_pure, 0)
            self.assertEqual(pure_calls, [None], "pure-remotion project must render full composition with frames=None")
            self.assertTrue((pure / "remotion" / "_render" / "visuals.mp4").is_file())
            self.assertEqual(_probe_nb_frames(pure / "成品" / f"{pure.name}_画面成片.mp4"), 60)

            # B) Rational Fraction timeline splicing on non-integer decimal cuts (0.333 / 0.667 / 1.333 / 2.0) -> 0 drift (exact 60 frames)
            frac_proj = root / "rational_hybrid"
            (frac_proj / "edit" / "_engineering").mkdir(parents=True)
            (frac_proj / "material").mkdir(parents=True)
            _seed_minimal_remotion_project(frac_proj, width=540, height=960, fps=30, duration_frames=60)
            _make_person_video(frac_proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(frac_proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0)
            _make_color_video(frac_proj / "material" / "clip.mp4", size="640x360", dur=2.0, color="0xF59E0B")
            _seed_edl(frac_proj, 2.0)
            (frac_proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
            }), encoding="utf-8")
            (frac_proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "capabilities": ["footage", "motion"],
                "shots": [
                    {"id": "V01", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 0.333, "clip": "material/clip.mp4", "clipIn": 0.0, "clipOut": 0.4},
                    {"id": "M01", "kind": "motion", "engine": "remotion", "startSec": 0.333, "endSec": 0.667},
                    {"id": "V02", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 0.667, "endSec": 1.333, "clip": "material/clip.mp4", "clipIn": 0.4, "clipOut": 1.2},
                    {"id": "M02", "kind": "model", "engine": "remotion", "startSec": 1.333, "endSec": 2.0},
                ],
            }), encoding="utf-8")

            frac_calls: list[tuple[int, int] | None] = []

            def fake_frac_render(project, remotion_dir, out_path, comp_id=None, *, runtime_home=None, frames=None):
                frac_calls.append(frames)
                n_fr = (frames[1] - frames[0] + 1) if frames is not None else 60
                _make_color_video(
                    Path(out_path), size="540x960", dur=n_fr / 30.0, color="0x0A0B0E", fps=30,
                    vf="drawbox=x=100:y=350:w=340:h=240:color=0xF5EFE6@1:t=fill",
                )
                return Path(out_path)

            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=fake_frac_render), \
                 redirect_stdout(io.StringIO()):
                rc_frac = deliver.deliver(frac_proj, None, None, None, None, frac_proj / "成品", False, True, True, render=True)
            self.assertEqual(rc_frac, 0)
            self.assertEqual(frac_calls, [(10, 19), (40, 59)])
            vis_frac = frac_proj / "成品" / f"{frac_proj.name}_画面成片.mp4"
            self.assertEqual(_probe_nb_frames(vis_frac), 60)
            self.assertAlmostEqual(deliver._duration(vis_frac), 2.0, delta=0.04)

    def test_real_remotion_cli_hybrid_per_shot_render_and_cache_hit_end_to_end(self) -> None:
        rt = remotion_runtime.inspect_runtime()
        checks = {c["name"]: c["ok"] for c in (rt.get("checks") or [])}
        browser_bin, _ = remotion_runtime.resolve_browser_executable()
        if not (checks.get("node") and checks.get("runtime_packages") and browser_bin):
            self.skipTest("needs local Remotion External Runtime Shell and headless browser")

        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "real_hybrid_e2e").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "material").mkdir(parents=True)
            steps_ts = (
                "export const FPS = 30;\n"
                "export const TOTAL_FRAMES = 60;\n"
                "export const STEPS = {\n"
                "  M01: { start: 0.5, end: 1.5, dur: 1.0 },\n"
                "};\n"
            )
            _seed_minimal_remotion_project(proj, width=540, height=960, fps=30, duration_frames=60, steps_ts=steps_ts)
            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0, freq=330)
            _make_color_video(proj / "material" / "clip_a.mp4", size="640x360", dur=1.0, color="0xFF7A33")
            _make_color_video(proj / "material" / "clip_b.mp4", size="640x360", dur=1.0, color="0x38BDF8")
            _seed_edl(proj, 2.0)

            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
                "bgColor": "#142030",
            }), encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "framePreset": "vertical-portrait",
                "capabilities": ["footage", "motion"],
                "shots": [
                    {"id": "V01", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 0.5, "clip": "material/clip_a.mp4", "clipIn": 0.0, "clipOut": 0.5},
                    {"id": "M01", "kind": "motion", "engine": "remotion", "startSec": 0.5, "endSec": 1.5},
                    {"id": "V02", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 1.5, "endSec": 2.0, "clip": "material/clip_b.mp4", "clipIn": 0.0, "clipOut": 0.5},
                ],
            }, indent=2), encoding="utf-8")

            env_extra = {"REMOTION_BROWSER_EXECUTABLE": str(browser_bin)}
            p1 = _run_deliver(proj, "--render", env_extra=env_extra)
            self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
            rep1 = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(rep1["ok"], rep1)
            self.assertTrue(rep1["delivery_ok"], rep1)
            self.assertEqual(rep1["hybrid_remotion"]["rendered_count"], 1)
            self.assertEqual(rep1["hybrid_remotion"]["cache_hit_count"], 0)
            self.assertEqual((rep1["hybrid_remotion"]["shots"][0]["startFrame"], rep1["hybrid_remotion"]["shots"][0]["endFrame"]), (15, 44))
            self.assertFalse((proj / "remotion" / "_render" / "visuals.mp4").exists())
            cs_path = proj / "edit" / "_engineering" / "delivery_contact_sheet.jpg"
            self.assertEqual(rep1.get("delivery_contact_sheet"), str(cs_path))
            self.assertTrue(cs_path.is_file())
            self.assertEqual((rep1.get("delivery_contact_sheet_info") or {}).get("frameCount"), 8)

            vis_out = proj / "成品" / f"{proj.name}_画面成片.mp4"
            self.assertEqual(_probe_nb_frames(vis_out), 60)
            self.assertAlmostEqual(deliver._duration(vis_out), 2.0, delta=0.04)
            self.assertEqual(verify_delivery.black_spans(vis_out), [])

            # Second CLI run hits cache cleanly
            p2 = _run_deliver(proj, "--render", env_extra=env_extra)
            self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
            rep2 = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(rep2["ok"], rep2)
            self.assertEqual(rep2["hybrid_remotion"]["rendered_count"], 0)
            self.assertEqual(rep2["hybrid_remotion"]["cache_hit_count"], 1)

            # Delivery fingerprint verifies cleanly
            fp = subprocess.run(
                [sys.executable, str(INTERNAL / "state_fingerprint.py"), "verify", str(proj)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(fp.returncode, 0, fp.stdout + fp.stderr)

    def test_mid_render_source_change_prevents_hybrid_shot_cache_poisoning(self) -> None:
        self.assertFalse(
            hasattr(deliver, "_remotion_shot_source_hash"),
            "deliver.py should reuse remotion_stage.remotion_source_hash instead of duplicating it",
        )
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "hybrid_poison_guard").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "material").mkdir(parents=True)
            _seed_minimal_remotion_project(proj, width=540, height=960, fps=30, duration_frames=60)
            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0, freq=330)
            _make_color_video(proj / "material" / "clip_a.mp4", size="640x360", dur=1.0, color="0xFF7A33")
            _seed_edl(proj, 2.0)

            (proj / "frame.json").write_text(json.dumps({
                "framePreset": "vertical-portrait",
                "canvas": {"w": 540, "h": 960, "fps": 30},
            }), encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 540, "height": 960, "fps": 30},
                "framePreset": "vertical-portrait",
                "capabilities": ["footage", "motion"],
                "shots": [
                    {"id": "V01", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 1.0,
                     "clip": "material/clip_a.mp4", "clipIn": 0.0, "clipOut": 1.0},
                    {"id": "M01", "kind": "motion", "engine": "remotion", "startSec": 1.0, "endSec": 2.0},
                ],
            }), encoding="utf-8")

            main_tsx = proj / "remotion" / "src" / "Main.tsx"
            cache_dir = proj / "edit" / "_engineering" / ".cache" / "remotion-shots"

            def mutating_render(project, remotion_dir, out_path, comp_id=None, *, runtime_home=None, frames=None):
                n_fr = (frames[1] - frames[0] + 1) if frames is not None else 60
                _make_color_video(
                    Path(out_path), size="540x960", dur=n_fr / 30.0, color="0x0A0B0E", fps=30,
                    vf="drawbox=x=100:y=350:w=340:h=240:color=0xF5EFE6@1:t=fill",
                )
                # Mutate Remotion source mid-render before cache commit
                main_tsx.write_text(main_tsx.read_text(encoding="utf-8") + "\n// mid-render drift\n", encoding="utf-8")
                return Path(out_path)

            with patch.object(deliver, "_preflight", return_value=(True, 1)), \
                 patch.object(remotion_gates, "render_remotion", side_effect=mutating_render), \
                 redirect_stdout(io.StringIO()):
                rc = deliver.deliver(proj, None, None, None, None, proj / "成品", False, True, True, render=True)
            self.assertEqual(rc, 1)
            cached_mp4s = list(cache_dir.glob("*.mp4")) if cache_dir.is_dir() else []
            self.assertEqual(cached_mp4s, [], f"mid-render source drift must NOT poison shot cache: {cached_mp4s}")


if __name__ == "__main__":
    unittest.main()
