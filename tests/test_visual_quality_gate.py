#!/usr/bin/env python3
"""Tests for thin deterministic build-time Remotion visual quality gate (fonts + screen-demo routing)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HELPERS = Path(__file__).parents[1] / "helpers"
INTERNAL = HELPERS / "_internal"
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(INTERNAL))

import check_visual_quality as vq    # noqa: E402


class StoryboardVisualRoutingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 ffmpeg/ffprobe")
    def test_storyboard_v3_routes_motion_tier_and_screen_demo_checks(self):
        with tempfile.TemporaryDirectory() as td:
            proj = _make_clean_remotion_project(Path(td), duration_s=10.0)
            main_tsx = proj / "remotion" / "src" / "Main.tsx"
            main_tsx.write_text(
                main_tsx.read_text(encoding="utf-8")
                .replace("fontSize: 48", "fontSize: 14")
                .replace("const s = spring({ frame, fps });", "const s = 1;"),
                encoding="utf-8",
            )
            rec = proj / "recordings" / "demo.mp4"
            rec.parent.mkdir(parents=True)
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                "-i", "color=c=0x38BDF8:s=1280x720:r=30:d=3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(rec),
            ], check=True)
            (proj / "edit").mkdir(exist_ok=True)
            # A) screen-demo + talk-only in edit/storyboard.json -> exempts 14px & static, validates demo bounds
            sb_path = proj / "edit" / "storyboard.json"
            sb_path.write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "T1", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 5.0},
                    {"id": "D1", "kind": "screen-demo", "engine": "ffmpeg-cut", "startSec": 5.0, "endSec": 10.0,
                     "demo": {"source": "recordings/demo.mp4", "inSec": 0.2, "outSec": 2.5}},
                ],
            }), encoding="utf-8")
            (proj / "storyboard.json").unlink(missing_ok=True)
            ok_rep = vq.run_checks(proj)
            self.assertTrue(ok_rep["ok"], ok_rep)

            # B) Out-of-bounds demo in storyboard.json -> fails DEMO_RANGE
            sb_path.write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "D1", "kind": "screen-demo", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 5.0,
                     "demo": {"source": "recordings/demo.mp4", "inSec": 0.2, "outSec": 6.0}},
                ],
            }), encoding="utf-8")
            bad_demo = vq.run_checks(proj)
            self.assertFalse(bad_demo["ok"])
            self.assertTrue(any(e["rule"] == "DEMO_RANGE" for e in bad_demo["errors"]), bad_demo)

            # C) motion/model/card-deck shot with unregistered font activates deterministic font check (not retired Q1)
            main_tsx.write_text(
                main_tsx.read_text(encoding="utf-8").replace('fontFamily: "Inter"', 'fontFamily: "MissingCustomFont"'),
                encoding="utf-8",
            )
            sb_path.write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "M1", "kind": "model", "engine": "remotion", "startSec": 0.0, "endSec": 10.0},
                ],
            }), encoding="utf-8")
            bad_motion = vq.run_checks(proj)
            self.assertFalse(bad_motion["ok"])
            rules = {e["rule"] for e in bad_motion["errors"]}
            self.assertIn("Q5_UNREGISTERED_FONT", rules, bad_motion)


def _make_clean_remotion_project(root: Path, *, duration_s: float = 10.0) -> Path:
    fps = 30
    total_frames = int(round(duration_s * fps))
    (root / "remotion" / "src" / "data").mkdir(parents=True, exist_ok=True)
    (root / "remotion" / "public" / "assets").mkdir(parents=True, exist_ok=True)
    (root / "remotion" / "package.json").write_text(
        json.dumps({"name": "remotion-vq-test", "version": "1.0.0", "private": True}, indent=2),
        encoding="utf-8",
    )
    (root / "remotion" / "tsconfig.json").write_text(
        json.dumps(
            {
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
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "data" / "anchors.ts").write_text(
        f"""export const FPS = {fps};
export const TOTAL_FRAMES = {total_frames};
export const STEPS = {{
  S01: {{ start: 0.0, end: {duration_s}, dur: {duration_s} }},
}};
""",
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "Main.tsx").write_text(
        """import React from "react";
import { AbsoluteFill, spring, useCurrentFrame, useVideoConfig } from "remotion";

export const MainComp: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame, fps });
  return (
    <AbsoluteFill data-role="background" style={{ backgroundColor: "#0B0F19" }}>
      <div
        id="ch01"
        style={{
          position: "absolute",
          left: 700,
          top: 120,
          width: 480,
          height: 220,
          fontSize: 48,
          fontFamily: "Inter",
          transform: `scale(${s})`,
        }}
      >
        核心洞察
      </div>
    </AbsoluteFill>
  );
};
""",
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "Root.tsx").write_text(
        f"""import React from "react";
import {{ Composition }} from "remotion";
import {{ MainComp }} from "./Main";

export const RemotionRoot: React.FC = () => (
  <Composition
    id="GateMain"
    component={{MainComp}}
    durationInFrames={{{total_frames}}}
    fps={{{fps}}}
    width={{1920}}
    height={{1080}}
  />
);
""",
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "index.ts").write_text(
        'import { registerRoot } from "remotion";\n'
        'import { RemotionRoot } from "./Root";\n\n'
        "registerRoot(RemotionRoot);\n",
        encoding="utf-8",
    )
    (root / "frame.json").write_text(
        json.dumps(
            {
                "canvas": {"w": 1920, "h": 1080, "fps": fps},
                "personSlot": {"x": 0, "y": 0, "w": 620, "h": 1080},
                "captionSafe": {"x": 0, "y": 885, "w": 1920, "h": 195},
            }
        ),
        encoding="utf-8",
    )
    (root / "storyboard.json").write_text(
        json.dumps(
            {
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": fps},
                "capabilities": ["motion"],
                "shots": [
                    {"id": "S01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": duration_s},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return root


class RemotionVisualQualityGateTests(unittest.TestCase):
    def test_remotion_check_visual_runs_quality_and_blocks_missing_font_file(self):
        with tempfile.TemporaryDirectory() as td:
            proj = _make_clean_remotion_project(Path(td))
            main_tsx = proj / "remotion" / "src" / "Main.tsx"
            main_tsx.write_text(
                main_tsx.read_text(encoding="utf-8").replace(
                    'fontFamily: "Inter",',
                    'fontFamily: "CustomFont",',
                ).replace(
                    "<AbsoluteFill",
                    '<AbsoluteFill><style>{`@font-face { font-family: "CustomFont"; src: url("/fonts/missing.ttf"); }`}</style></AbsoluteFill><AbsoluteFill',
                ),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            doc = json.loads(proc.stdout)
            by_name = {c["check"]: c for c in doc["checks"]}
            self.assertIn("quality", by_name, doc)
            self.assertFalse(by_name["quality"]["ok"])
            q_errs = by_name["quality"]["report"]["errors"]
            self.assertTrue(any(e["rule"] == "Q5_FONT_MISSING_FILE" for e in q_errs), q_errs)

            only_q = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(only_q.returncode, 1, only_q.stdout + only_q.stderr)
            q_doc = json.loads(only_q.stdout)
            self.assertTrue(any(e["rule"] == "Q5_FONT_MISSING_FILE" for e in q_doc["errors"]), q_doc)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 ffmpeg/ffprobe")
    def test_demo_safezone_blocks_declarative_box_while_jsx_svg_coords_have_zero_regex_false_positives(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1) JSX/SVG coords & small fonts no longer trigger retired Q1/Q3 regex errors
            proj1 = _make_clean_remotion_project(root / "p1")
            m1 = proj1 / "remotion" / "src" / "Main.tsx"
            m1.write_text(
                m1.read_text(encoding="utf-8")
                .replace("left: 700,", "left: 200,")
                .replace("fontSize: 48,", "fontSize: 16,"),
                encoding="utf-8",
            )
            proc1 = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj1), "--only", "quality", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc1.returncode, 0, proc1.stdout + proc1.stderr)

            # 2) Declarative screen-demo `demo.box` overlapping personSlot still deterministically fails DEMO_SAFEZONE
            proj2 = _make_clean_remotion_project(root / "p2")
            rec = proj2 / "recordings" / "demo.mp4"
            rec.parent.mkdir(parents=True)
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                "-i", "color=c=0x38BDF8:s=1280x720:r=30:d=3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(rec),
            ], check=True)
            (proj2 / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [{
                    "id": "D01", "kind": "screen-demo", "engine": "ffmpeg-cut",
                    "startSec": 0.0, "endSec": 2.0,
                    "demo": {
                        "source": "recordings/demo.mp4",
                        "inSec": 0.1, "outSec": 1.5,
                        "box": {"x": 100, "y": 100, "w": 600, "h": 400},
                    },
                }],
            }), encoding="utf-8")
            proc2 = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj2), "--only", "quality", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc2.returncode, 1, proc2.stdout + proc2.stderr)
            q2 = json.loads(proc2.stdout)
            self.assertTrue(any(e["rule"] == "DEMO_SAFEZONE" for e in q2["errors"]), q2)

    def test_remotion_demo_in_public_assets_blocked_and_clean_project_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1) screen-demo with demo.source inside remotion/public/assets/ -> blocked with DEMO_IN_ASSETS
            proj_bad = _make_clean_remotion_project(root / "bad_demo")
            bad_rec = proj_bad / "remotion" / "public" / "assets" / "demo.mp4"
            bad_rec.write_bytes(b"fake-demo")
            (proj_bad / "storyboard.json").write_text(
                json.dumps(
                    {
                        "version": "storyboard/3",
                        "canvas": {"width": 1920, "height": 1080, "fps": 30},
                        "capabilities": ["motion", "screen-demo"],
                        "shots": [
                            {"id": "S01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": 5.0},
                            {
                                "id": "D01",
                                "kind": "screen-demo",
                                "engine": "ffmpeg-cut",
                                "startSec": 5.0,
                                "endSec": 10.0,
                                "demo": {"source": "remotion/public/assets/demo.mp4", "inSec": 0.0, "outSec": 2.0},
                            },
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            proc_bad = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj_bad), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_bad.returncode, 1, proc_bad.stdout + proc_bad.stderr)
            doc_bad = json.loads(proc_bad.stdout)
            q_bad = next(c for c in doc_bad["checks"] if c["check"] == "quality")
            self.assertTrue(any(e["rule"] == "DEMO_IN_ASSETS" for e in q_bad["report"]["errors"]), q_bad)

            # 2) Clean Remotion project (>8s duration, no GSAP tl.to, multiple scenes, caption helper, dynamic fontSize, allowed fonts) exits 0
            proj_ok = _make_clean_remotion_project(root / "clean_ok", duration_s=12.0)
            (proj_ok / "remotion" / "public" / "assets" / "BrandDisplay.woff2").write_bytes(b"font")
            (proj_ok / "remotion" / "src" / "Main.tsx").write_text(
                """import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";

const CaptionLine: React.FC<{ text: string }> = ({ text }) => (
  <div className="caption-bar" style={{ fontSize: 22, fontFamily: "Source Han Sans SC" }}>
    {text}
  </div>
);

export const MainComp: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame, fps });
  const dynamicScale = interpolate(frame, [0, 360], [1, 1.1]);
  return (
    <AbsoluteFill data-role="background" style={{ backgroundColor: "#0B0F19" }}>
      <div id="ch01" style={{ position: "absolute", left: 700, top: 120, width: 480, height: 220, fontSize: 48, fontFamily: "Noto Sans SC", transform: `scale(${s})` }}>
        第一幕
      </div>
      <div id="ch02" style={{ position: "absolute", left: 700, top: 380, width: 480, height: 220, fontSize: 22 * 2 * dynamicScale, fontFamily: "BrandDisplay" }}>
        第二幕
      </div>
      <CaptionLine text="字幕安全区豁免" />
    </AbsoluteFill>
  );
};
""",
                encoding="utf-8",
            )
            proc_ok = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj_ok), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)
            doc_ok = json.loads(proc_ok.stdout)
            self.assertTrue(doc_ok["ok"], doc_ok)

            # 3) Unregistered custom fontFamily in Remotion -> Q5_UNREGISTERED_FONT
            (proj_ok / "remotion" / "src" / "Main.tsx").write_text(
                (proj_ok / "remotion" / "src" / "Main.tsx").read_text(encoding="utf-8").replace(
                    '"Noto Sans SC"', '"UnknownFancyFont"'
                ),
                encoding="utf-8",
            )
            proc_font = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj_ok), "--only", "quality", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc_font.returncode, 1, proc_font.stdout + proc_font.stderr)
            q_font = json.loads(proc_font.stdout)
            self.assertTrue(any(e["rule"] == "Q5_UNREGISTERED_FONT" for e in q_font["errors"]), q_font)

    def test_remotion_check_visual_handles_explicit_composition_and_custom_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj1 = _make_clean_remotion_project(root / "explicit_rem")
            main1 = proj1 / "remotion" / "src" / "Main.tsx"
            main1.write_text(
                main1.read_text(encoding="utf-8").replace('fontFamily: "Inter"', 'fontFamily: "UnregisteredFont"'),
                encoding="utf-8",
            )

            # Passing --composition remotion must NOT silently skip Remotion quality checks
            proc1 = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj1), "--composition", "remotion", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc1.returncode, 1, proc1.stdout + proc1.stderr)
            doc1 = json.loads(proc1.stdout)
            q1 = next(c for c in doc1["checks"] if c["check"] == "quality")
            self.assertTrue(any(e["rule"] == "Q5_UNREGISTERED_FONT" for e in q1["report"]["errors"]), q1)

            only_q1 = subprocess.run(
                [sys.executable, str(HELPERS / "check_visual.py"), str(proj1), "--only", "quality", "--composition", "remotion", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(only_q1.returncode, 1, only_q1.stdout + only_q1.stderr)
            self.assertTrue(any(e["rule"] == "Q5_UNREGISTERED_FONT" for e in json.loads(only_q1.stdout)["errors"]))

            # Custom Remotion dir named via --composition custom_rem must also resolve Remotion checks
            proj2 = _make_clean_remotion_project(root / "custom_rem_proj")
            custom_dir = proj2 / "custom_rem"
            shutil.move(str(proj2 / "remotion"), str(custom_dir))
            (custom_dir / "src" / "Main.tsx").write_text(
                (custom_dir / "src" / "Main.tsx").read_text(encoding="utf-8").replace(
                    'fontFamily: "Inter"', 'fontFamily: "UnregisteredFont"'
                ),
                encoding="utf-8",
            )
            rep2 = vq.run_checks(proj2, comp_name="custom_rem")
            self.assertFalse(rep2["ok"], rep2)
            self.assertTrue(any(e["rule"] == "Q5_UNREGISTERED_FONT" for e in rep2["errors"]), rep2)


if __name__ == "__main__":
    unittest.main()
