#!/usr/bin/env python3
"""Black-box Seam 2 tests: thin deterministic visual gate, font cmap coverage, retired Look-Dev, and Visual QA contact sheets."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
CHECK_VISUAL_SCRIPT = HELPERS / "check_visual.py"
FILM_SCRIPT = HELPERS / "film.py"
DELIVER_SCRIPT = HELPERS / "deliver.py"
GATES_SCRIPT = INTERNAL / "remotion_gates.py"

for _p in (str(HELPERS), str(INTERNAL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import deliver  # noqa: E402
import remotion_runtime  # noqa: E402
from _edl import edl_digest  # noqa: E402
from PIL import Image  # noqa: E402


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


def _build_test_font(chars: str, *, flavor: str | None = None, family: str = "TestFont") -> bytes:
    """Build a real valid TrueType (.ttf) or WOFF1 (.woff) binary covering `chars`."""
    fb = FontBuilder(1000, isTTF=True)
    glyph_order = [".notdef"]
    cmap: dict[int, str] = {}
    for idx, ch in enumerate(sorted(set(chars))):
        gname = f"g{idx}"
        glyph_order.append(gname)
        cmap[ord(ch)] = gname
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    pen = TTGlyphPen(None)
    empty = pen.glyph()
    fb.setupGlyf({g: empty for g in glyph_order})
    fb.setupHorizontalMetrics({g: (500, 0) for g in glyph_order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    buf = io.BytesIO()
    fb.save(buf)
    if flavor is None:
        return buf.getvalue()
    font = TTFont(io.BytesIO(buf.getvalue()))
    font.flavor = flavor
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _seed_remotion_project(
    root: Path,
    *,
    main_tsx: str,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    duration_frames: int = 60,
    frame_preset: str = "vertical-zine-head",
    extra_shots: list[dict] | None = None,
) -> Path:
    (root / "remotion" / "src" / "data").mkdir(parents=True, exist_ok=True)
    (root / "remotion" / "public" / "fonts").mkdir(parents=True, exist_ok=True)
    (root / "remotion" / "package.json").write_text(
        json.dumps({"name": "thin-gate-test", "version": "1.0.0", "private": True}, indent=2),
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
    dur_s = round(duration_frames / fps, 3)
    (root / "remotion" / "src" / "data" / "anchors.ts").write_text(
        f"export const FPS = {fps};\n"
        f"export const TOTAL_FRAMES = {duration_frames};\n"
        f"export const STEPS = {{\n"
        f"  M01: {{ start: 0.0, end: {dur_s}, dur: {dur_s} }},\n"
        f"}};\n",
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "Main.tsx").write_text(main_tsx, encoding="utf-8")
    (root / "remotion" / "src" / "Root.tsx").write_text(
        f'import React from "react";\n'
        f'import {{ Composition }} from "remotion";\n'
        f'import {{ MainComp }} from "./Main";\n'
        f'export const RemotionRoot: React.FC = () => (\n'
        f'  <Composition id="GateMain" component={{MainComp}} durationInFrames={{{duration_frames}}} fps={{{fps}}} width={{{width}}} height={{{height}}} />\n'
        f');\n',
        encoding="utf-8",
    )
    (root / "remotion" / "src" / "index.ts").write_text(
        'import { registerRoot } from "remotion";\n'
        'import { RemotionRoot } from "./Root";\n'
        'registerRoot(RemotionRoot);\n',
        encoding="utf-8",
    )
    (root / "frame.json").write_text(
        json.dumps({"framePreset": frame_preset, "canvas": {"w": width, "h": height, "fps": fps}}),
        encoding="utf-8",
    )
    shots = extra_shots or [
        {"id": "M01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": dur_s},
    ]
    (root / "storyboard.json").write_text(
        json.dumps(
            {
                "version": "storyboard/3",
                "framePreset": frame_preset,
                "canvas": {"width": width, "height": height, "fps": fps},
                "capabilities": ["motion"],
                "shots": shots,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root


class RetiredHeuristicGatesAndLookDevTests(unittest.TestCase):
    def test_nested_svg_transforms_and_chinese_editing_terms_have_zero_false_positives(self) -> None:
        """Retires Q1_FONT_SIZE, Q3_SAFEZONE, Q3_ANCHOR_BOUNDS, and check_screen_text blacklist."""
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "svg_and_terms"
            main_tsx = """import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";

export const MainComp: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ backgroundColor: "#0A0B0E", opacity: frame >= 0 ? 1 : 0 }}>
      <svg width={1080} height={1920} viewBox="0 0 1080 1920">
        <g transform="translate(540, 860)">
          <g transform="translate(-400, -200)">
            <rect x={-120} y={-80} width={240} height={120} fill="#F2EBDD" />
            <text x={0} y={0} fontSize={18} textAnchor="middle">
              加速 剪辑 字幕 SRT 裁切 画幅
            </text>
          </g>
        </g>
      </svg>
      <div style={{ position: "absolute", left: 10, top: 1500, width: 400, height: 120, fontSize: 16 }}>
        剪辑工作流：字幕对齐与加速导出 SRT
      </div>
    </AbsoluteFill>
  );
};
"""
            _seed_remotion_project(proj, main_tsx=main_tsx)

            self.assertFalse(
                (INTERNAL / "check_screen_text.py").exists(),
                "retired check_screen_text.py must be deleted",
            )

            # --only screen-text must be rejected by check_visual.py
            retired_only = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "screen-text"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(retired_only.returncode, 0)

            # --only quality passes with zero errors on nested SVG transforms, small font sizes, and editing terms
            q_proc = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(q_proc.returncode, 0, q_proc.stdout + q_proc.stderr)
            q_doc = json.loads(q_proc.stdout)
            self.assertTrue(q_doc["ok"], q_doc)
            self.assertEqual(q_doc["errors"], [], q_doc)

            # Full check_visual.py --json no longer includes a `screen-text` check
            all_proc = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(all_proc.returncode, 0, all_proc.stdout + all_proc.stderr)
            all_doc = json.loads(all_proc.stdout)
            self.assertTrue(all_doc["ok"], all_doc)
            check_names = [c["check"] for c in all_doc["checks"]]
            self.assertNotIn("screen-text", check_names, all_doc)

    @unittest.skipUnless(_have_media_tools(), "needs ffmpeg/ffprobe")
    def test_lookdev_subcommand_retired_and_delivery_not_blocked_without_lookdev_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "no_lookdev_block").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "remotion" / "_render").mkdir(parents=True)

            _make_person_video(proj / "edit" / "cut.mp4", size="720x1280", dur=1.5)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=1.5)
            _make_color_video(
                proj / "remotion" / "_render" / "visuals.mp4",
                size="1080x1920", dur=1.5, color="0x0A0B0E",
                vf="drawbox=x=120:y=500:w=840:h=640:color=0xF2EBDD@1:t=fill",
            )
            _seed_edl(proj, 1.5)
            (proj / "frame.json").write_text(
                json.dumps({"framePreset": "vertical-portrait", "canvas": {"w": 1080, "h": 1920, "fps": 30}}),
                encoding="utf-8",
            )
            (proj / "storyboard.json").write_text(
                json.dumps({
                    "version": "storyboard/3",
                    "framePreset": "vertical-portrait",
                    "canvas": {"width": 1080, "height": 1920, "fps": 30},
                    "capabilities": ["motion"],
                    "shots": [
                        {"id": "M01", "kind": "model", "engine": "remotion", "startSec": 0.0, "endSec": 1.5},
                    ],
                }),
                encoding="utf-8",
            )
            deliver._record_visual_source(proj, proj / "remotion" / "_render" / "visuals.mp4", "manual-confirmation")

            # film.py lookdev subcommand must be retired (non-zero exit)
            ld_proc = subprocess.run(
                [sys.executable, str(FILM_SCRIPT), "lookdev", str(proj), "--verify"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(ld_proc.returncode, 0, "film.py lookdev should be retired")

            # deliver.py succeeds with zero lookdev/ manifest
            self.assertFalse((proj / "lookdev").exists())
            env = dict(os.environ, DSH_TEST="1")
            proc = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(report["ok"], report)
            self.assertNotIn("Look-Dev 样镜定调", {c["name"] for c in report["checks"]})


class FontGlyphCoverageGateTests(unittest.TestCase):
    def test_subset_font_blocks_with_q_font_glyph_coverage_and_full_font_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "font_cov"
            main_tsx = """import React from "react";
import { AbsoluteFill, staticFile } from "remotion";

const fontCss = `
@font-face {
  font-family: "CustomBrandCN";
  src: url('${staticFile("fonts/brand.ttf")}') format('truetype');
}
`;

export const MainComp: React.FC = () => (
  <AbsoluteFill style={{ backgroundColor: "#0A0B0E", fontFamily: "CustomBrandCN" }}>
    <style>{fontCss}</style>
    <div>核心洞察与剪辑字幕</div>
  </AbsoluteFill>
);
"""
            _seed_remotion_project(proj, main_tsx=main_tsx)
            font_path = proj / "remotion" / "public" / "fonts" / "brand.ttf"
            font_path.write_bytes(_build_test_font("ABCabc0123核心洞察", family="CustomBrandCN"))

            bad = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            doc = json.loads(bad.stdout)
            self.assertFalse(doc["ok"], doc)
            rules = [e["rule"] for e in doc["errors"]]
            self.assertNotIn("Q5_FONT_MISSING_FILE", rules, doc)
            cov_errs = [e for e in doc["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
            self.assertEqual(len(cov_errs), 1, doc)
            self.assertEqual(cov_errs[0]["missingCount"], 5, cov_errs[0])
            self.assertEqual(set(cov_errs[0]["missingChars"]), {"与", "剪", "辑", "字", "幕"}, cov_errs[0])
            self.assertIn("brand.ttf", cov_errs[0]["detail"])

            # Replace with full-glyph font -> passes cleanly
            font_path.write_bytes(_build_test_font("ABCabc0123核心洞察与剪辑字幕", family="CustomBrandCN"))
            good = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
            self.assertTrue(json.loads(good.stdout)["ok"])

            # Multi-font union (.ttf + .woff) also passes cleanly
            font_path.write_bytes(_build_test_font("ABC核心洞察", family="CustomBrandCN"))
            extra_woff = proj / "remotion" / "public" / "fonts" / "brand-ext.woff"
            extra_woff.write_bytes(_build_test_font("与剪辑字幕", flavor="woff", family="CustomBrandExt"))
            (proj / "remotion" / "src" / "fonts.css").write_text(
                '@font-face {\n'
                '  font-family: "CustomBrandExt";\n'
                '  src: url("/fonts/brand-ext.woff") format("woff");\n'
                '}\n',
                encoding="utf-8",
            )
            union_ok = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(union_ok.returncode, 0, union_ok.stdout + union_ok.stderr)
            self.assertTrue(json.loads(union_ok.stdout)["ok"])

    def test_comments_do_not_trigger_font_glyph_coverage_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "font_comments"
            main_tsx = """import React from "react";
import { AbsoluteFill, staticFile } from "remotion";

// 单行注释里的缺失生僻字：龘
/* 多行块注释里的缺失生僻字：
   靐 齉
*/
const url = "https://example.com/核心"; // 行尾注释：龘
const fontSrc = staticFile("fonts/subset.ttf");

export const MainComp: React.FC = () => (
  <AbsoluteFill style={{ backgroundColor: "#0A0B0E", fontFamily: "SubsetCN" }}>
    {/* JSX 注释里的缺失字：齉 */}
    <style>{`@font-face { font-family: "SubsetCN"; src: url('${fontSrc}'); }`}</style>
    <text>It's 核心洞察</text> // 注释里的生僻字 龘
  </AbsoluteFill>
);
"""
            _seed_remotion_project(proj, main_tsx=main_tsx)
            (proj / "remotion" / "public" / "fonts" / "subset.ttf").write_bytes(
                _build_test_font("核心洞察", family="SubsetCN")
            )

            ok = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

            # Adding missing glyph into actual JSX text -> deterministically caught
            tsx_path = proj / "remotion" / "src" / "Main.tsx"
            tsx_path.write_text(
                tsx_path.read_text(encoding="utf-8").replace("It's 核心洞察", "It's 核心洞察龘"),
                encoding="utf-8",
            )
            bad = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            doc = json.loads(bad.stdout)
            cov = [e for e in doc["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
            self.assertEqual(len(cov), 1, doc)
            self.assertEqual(cov[0]["missingChars"], ["龘"], cov[0])

    def test_non_bmp_glyph_coverage_missing_static_font_and_system_font_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1) System-font-only project (no custom declared font files) -> passes without false fail
            sys_proj = root / "sys_only"
            _seed_remotion_project(
                sys_proj,
                main_tsx=(
                    'import React from "react";\n'
                    'import { AbsoluteFill } from "remotion";\n'
                    'export const MainComp: React.FC = () => (\n'
                    '  <AbsoluteFill style={{ fontFamily: "PingFang SC, sans-serif" }}>任意中文生僻字龘𠀀</AbsoluteFill>\n'
                    ');\n'
                ),
            )
            res_sys = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(sys_proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_sys.returncode, 0, res_sys.stdout + res_sys.stderr)

            # 2) Non-BMP CJK Extension B (U+20000 '𠀀') blocked when absent, passed when in Format 12 cmap
            ext_proj = root / "ext_b"
            _seed_remotion_project(
                ext_proj,
                main_tsx=(
                    'import React from "react";\n'
                    'import { AbsoluteFill, staticFile } from "remotion";\n'
                    'const u = staticFile("fonts/ext.ttf");\n'
                    'export const MainComp: React.FC = () => (\n'
                    '  <AbsoluteFill style={{ fontFamily: "ExtFont" }}>\n'
                    '    <style>{`@font-face { font-family: "ExtFont"; src: url(\'${u}\'); }`}</style>\n'
                    '    核心𠀀\n'
                    '  </AbsoluteFill>\n'
                    ');\n'
                ),
            )
            ext_font = ext_proj / "remotion" / "public" / "fonts" / "ext.ttf"
            ext_font.write_bytes(_build_test_font("核心", family="ExtFont"))
            res_miss = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(ext_proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_miss.returncode, 1, res_miss.stdout + res_miss.stderr)
            miss_doc = json.loads(res_miss.stdout)
            self.assertTrue(any(e["rule"] == "Q_FONT_GLYPH_COVERAGE" and "𠀀" in e["missingChars"] for e in miss_doc["errors"]), miss_doc)

            ext_font.write_bytes(_build_test_font("核心𠀀", family="ExtFont"))
            res_hit = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(ext_proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_hit.returncode, 0, res_hit.stdout + res_hit.stderr)

            # 3) Missing staticFile font -> Q5_FONT_MISSING_FILE
            ext_font.unlink()
            res_missing = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(ext_proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_missing.returncode, 1, res_missing.stdout + res_missing.stderr)
            self.assertTrue(
                any(e["rule"] == "Q5_FONT_MISSING_FILE" for e in json.loads(res_missing.stdout)["errors"]),
                res_missing.stdout,
            )

    @unittest.skipUnless(_have_media_tools(), "needs ffmpeg/ffprobe")
    def test_deliver_preflight_blocks_subset_font_glyph_gap_and_passes_full_font(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "deliver_font_gate").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "remotion" / "_render").mkdir(parents=True)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "public" / "fonts").mkdir(parents=True)

            (proj / "remotion" / "src" / "Main.tsx").write_text(
                'import React from "react";\n'
                'import { AbsoluteFill, staticFile } from "remotion";\n'
                'const f = staticFile("fonts/cn.ttf");\n'
                'export const Main: React.FC = () => (\n'
                '  <AbsoluteFill style={{ fontFamily: "BrandCN" }}>\n'
                '    <style>{`@font-face { font-family: "BrandCN"; src: url(\'${f}\'); }`}</style>\n'
                '    <div>核心洞察与交付</div>\n'
                '  </AbsoluteFill>\n'
                ');\n',
                encoding="utf-8",
            )
            font_path = proj / "remotion" / "public" / "fonts" / "cn.ttf"
            font_path.write_bytes(_build_test_font("核心洞察", family="BrandCN"))

            _make_person_video(proj / "edit" / "cut.mp4", size="720x1280", dur=1.5)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=1.5)
            _make_color_video(
                proj / "remotion" / "_render" / "visuals.mp4",
                size="1080x1920", dur=1.5, color="0x0A0B0E",
                vf="drawbox=x=120:y=500:w=840:h=640:color=0xF2EBDD@1:t=fill",
            )
            _seed_edl(proj, 1.5)
            (proj / "frame.json").write_text(
                json.dumps({"framePreset": "vertical-portrait", "canvas": {"w": 1080, "h": 1920, "fps": 30}}),
                encoding="utf-8",
            )
            (proj / "storyboard.json").write_text(
                json.dumps({
                    "version": "storyboard/3",
                    "framePreset": "vertical-portrait",
                    "canvas": {"width": 1080, "height": 1920, "fps": 30},
                    "shots": [
                        {"id": "T01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 1.5},
                    ],
                }),
                encoding="utf-8",
            )
            deliver._record_visual_source(proj, proj / "remotion" / "_render" / "visuals.mp4", "manual-confirmation")

            env = dict(os.environ, DSH_TEST="1")
            blocked = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
            bad_rep = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            q_check = next(c for c in bad_rep["checks"] if c["name"] == "构建期画面体检")
            self.assertFalse(q_check["ok"])
            self.assertIn("Q_FONT_GLYPH_COVERAGE", q_check["detail"])

            # Swap to full-glyph font -> delivers cleanly
            font_path.write_bytes(_build_test_font("核心洞察与交付", family="BrandCN"))
            deliver._record_visual_source(proj, proj / "remotion" / "_render" / "visuals.mp4", "manual-confirmation")
            ok = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertTrue(json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))["ok"])

    def test_fontface_constructor_url_and_template_enforces_missing_file_and_glyph_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # A) new FontFace("CustomFace", 'url("/fonts/sub.ttf")')
            proj = root / "ff_url"
            main_tsx = (
                'import React from "react";\n'
                'import { AbsoluteFill } from "remotion";\n'
                'const face = new FontFace("CustomFace", \'url("/fonts/sub.ttf")\');\n'
                'void face;\n'
                'export const MainComp: React.FC = () => (\n'
                '  <AbsoluteFill style={{ fontFamily: "CustomFace" }}>核心洞察</AbsoluteFill>\n'
                ');\n'
            )
            _seed_remotion_project(proj, main_tsx=main_tsx)
            sub_font = proj / "remotion" / "public" / "fonts" / "sub.ttf"
            sub_font.write_bytes(_build_test_font("核心", family="CustomFace"))

            bad_cov = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_cov.returncode, 1, bad_cov.stdout + bad_cov.stderr)
            cov_doc = json.loads(bad_cov.stdout)
            cov_errs = [e for e in cov_doc["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
            self.assertEqual(len(cov_errs), 1, cov_doc)
            self.assertEqual(set(cov_errs[0]["missingChars"]), {"洞", "察"}, cov_errs[0])
            self.assertNotIn("Q5_FONT_MISSING_FILE", [e["rule"] for e in cov_doc["errors"]])

            # Full glyphs pass
            sub_font.write_bytes(_build_test_font("核心洞察", family="CustomFace"))
            ok_cov = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok_cov.returncode, 0, ok_cov.stdout + ok_cov.stderr)

            # Missing file fails with Q5_FONT_MISSING_FILE
            sub_font.unlink()
            bad_missing = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_missing.returncode, 1, bad_missing.stdout + bad_missing.stderr)
            missing_doc = json.loads(bad_missing.stdout)
            self.assertTrue(
                any(e["rule"] == "Q5_FONT_MISSING_FILE" for e in missing_doc["errors"]),
                missing_doc,
            )

            # B) Template literal with descriptor arg + staticFile inside FontFace
            proj_t = root / "ff_tmpl"
            main_t = (
                'import React from "react";\n'
                'import { AbsoluteFill, staticFile } from "remotion";\n'
                'const f1 = new FontFace("TmplFace", `url("/fonts/tmpl.ttf")`, { weight: "700" });\n'
                'const f2 = new FontFace("SfFace", `url(${staticFile("fonts/sf.ttf")})`);\n'
                'void f1; void f2;\n'
                'export const MainComp: React.FC = () => (\n'
                '  <AbsoluteFill style={{ fontFamily: "TmplFace, SfFace" }}>核心交付</AbsoluteFill>\n'
                ');\n'
            )
            _seed_remotion_project(proj_t, main_tsx=main_t)
            (proj_t / "remotion" / "public" / "fonts" / "tmpl.ttf").write_bytes(
                _build_test_font("核心", family="TmplFace")
            )
            (proj_t / "remotion" / "public" / "fonts" / "sf.ttf").write_bytes(
                _build_test_font("交", family="SfFace")
            )
            bad_t = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj_t), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_t.returncode, 1, bad_t.stdout + bad_t.stderr)
            t_doc = json.loads(bad_t.stdout)
            t_cov = [e for e in t_doc["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
            self.assertEqual(len(t_cov), 1, t_doc)
            self.assertEqual(t_cov[0]["missingChars"], ["付"], t_cov[0])

    def test_leading_slash_font_import_resolves_against_public_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "leading_slash_import"
            main_tsx = (
                'import React from "react";\n'
                'import { AbsoluteFill } from "remotion";\n'
                'import brandFont from "/fonts/imported.ttf";\n'
                'export const MainComp: React.FC = () => (\n'
                '  <AbsoluteFill style={{ fontFamily: "ImportedBrand" }}>\n'
                '    <style>{`@font-face { font-family: "ImportedBrand"; src: url(\'${brandFont}\'); }`}</style>\n'
                '    <div>核心交付</div>\n'
                '  </AbsoluteFill>\n'
                ');\n'
            )
            _seed_remotion_project(proj, main_tsx=main_tsx)
            imp_font = proj / "remotion" / "public" / "fonts" / "imported.ttf"
            imp_font.write_bytes(_build_test_font("核心", family="ImportedBrand"))

            # Should resolve against public/fonts/imported.ttf (NOT /fonts/imported.ttf) and flag missing glyphs
            bad_cov = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_cov.returncode, 1, bad_cov.stdout + bad_cov.stderr)
            cov_doc = json.loads(bad_cov.stdout)
            rules = [e["rule"] for e in cov_doc["errors"]]
            self.assertNotIn("Q5_FONT_MISSING_FILE", rules, cov_doc)
            cov_errs = [e for e in cov_doc["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
            self.assertEqual(len(cov_errs), 1, cov_doc)
            self.assertEqual(set(cov_errs[0]["missingChars"]), {"交", "付"}, cov_errs[0])

            # Full glyphs -> passes cleanly
            imp_font.write_bytes(_build_test_font("核心交付", family="ImportedBrand"))
            ok = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

            # Missing file -> Q5_FONT_MISSING_FILE
            imp_font.unlink()
            bad_missing = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "quality", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_missing.returncode, 1, bad_missing.stdout + bad_missing.stderr)
            self.assertTrue(
                any(e["rule"] == "Q5_FONT_MISSING_FILE" for e in json.loads(bad_missing.stdout)["errors"]),
                bad_missing.stdout,
            )

    @unittest.skipUnless(_have_media_tools(), "needs ffmpeg/ffprobe")
    def test_pure_remotion_without_storyboard_still_blocks_subset_font_in_deliver_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "pure_rem_no_sb").resolve()
            main_tsx = (
                'import React from "react";\n'
                'import { AbsoluteFill, staticFile } from "remotion";\n'
                'const f = staticFile("fonts/cn.ttf");\n'
                'export const MainComp: React.FC = () => (\n'
                '  <AbsoluteFill style={{ backgroundColor: "#0A0B0E", fontFamily: "PureCN" }}>\n'
                '    <style>{`@font-face { font-family: "PureCN"; src: url(\'${f}\'); }`}</style>\n'
                '    <div>核心洞察与交付</div>\n'
                '  </AbsoluteFill>\n'
                ');\n'
            )
            _seed_remotion_project(proj, main_tsx=main_tsx, width=540, height=960, fps=30, duration_frames=45)
            # Explicitly remove storyboard.json -> pure-Remotion project without storyboard!
            (proj / "storyboard.json").unlink()
            self.assertFalse((proj / "storyboard.json").exists())

            font_path = proj / "remotion" / "public" / "fonts" / "cn.ttf"
            font_path.write_bytes(_build_test_font("核心洞察", family="PureCN"))

            (proj / "edit" / "_engineering").mkdir(parents=True, exist_ok=True)
            (proj / "remotion" / "_render").mkdir(parents=True, exist_ok=True)
            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=1.5)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=1.5)
            _make_color_video(
                proj / "remotion" / "_render" / "visuals.mp4",
                size="540x960", dur=1.5, color="0x0A0B0E",
                vf="drawbox=x=100:y=350:w=340:h=240:color=0xF2EBDD@1:t=fill",
            )
            _seed_edl(proj, 1.5)
            deliver._record_visual_source(proj, proj / "remotion" / "_render" / "visuals.mp4", "manual-confirmation")

            env = dict(os.environ, DSH_TEST="1")
            blocked = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
            bad_rep = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            q_checks = [c for c in bad_rep["checks"] if c["name"] == "构建期画面体检"]
            self.assertEqual(len(q_checks), 1, bad_rep["checks"])
            self.assertFalse(q_checks[0]["ok"])
            self.assertIn("Q_FONT_GLYPH_COVERAGE", q_checks[0]["detail"])


def _count_guide_color_pixels(img_path: Path) -> dict[str, int]:
    """Count coral (personSlot), cyan (stage), and amber (captionSafe) pixels in a contact sheet JPEG."""
    with Image.open(img_path) as im:
        rgb = im.convert("RGB")
        # Exclude top legend bar (top 40px) so counts reflect actual overlays drawn on tiles.
        w, h = rgb.size
        body = rgb.crop((0, min(44, h // 5), w, h))
        coral = cyan = amber = 0
        for r, g, b in body.getdata():
            if r >= 150 and g <= 115 and b >= 75 and (r - g) >= 55:
                coral += 1
            elif r <= 105 and g >= 145 and b >= 165 and (b - r) >= 65:
                cyan += 1
            elif r >= 150 and g >= 110 and b <= 95 and (r - b) >= 65:
                amber += 1
    return {"coral": coral, "cyan": cyan, "amber": amber}


def _remotion_browser_ready() -> tuple[bool, Path | None]:
    rt = remotion_runtime.inspect_runtime()
    checks = {c["name"]: c["ok"] for c in (rt.get("checks") or [])}
    browser_bin, _ = remotion_runtime.resolve_browser_executable()
    return bool(checks.get("node") and checks.get("runtime_packages") and browser_bin), browser_bin


class SafeZoneContactSheetTests(unittest.TestCase):
    def test_remotion_stills_emits_safezone_contact_sheet_with_circular_guides(self) -> None:
        ready, browser_bin = _remotion_browser_ready()
        if not ready or browser_bin is None:
            self.skipTest("needs local Remotion External Runtime Shell and headless browser")

        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "stills_sheet").resolve()
            main_tsx = """import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";

export const MainComp: React.FC = () => {
  const frame = useCurrentFrame();
  const y = 600 + (frame % 30) * 4;
  return (
    <AbsoluteFill style={{ backgroundColor: "#0A0B0E" }}>
      <div
        style={{
          position: "absolute",
          left: 140,
          top: y,
          width: 800,
          height: 220,
          backgroundColor: "#F2EBDD",
          color: "#11131A",
          fontSize: 48,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        Visual QA Frame {frame}
      </div>
    </AbsoluteFill>
  );
};
"""
            _seed_remotion_project(
                proj,
                main_tsx=main_tsx,
                width=540,
                height=960,
                fps=30,
                duration_frames=60,
                frame_preset="vertical-zine-head",
                extra_shots=[
                    {"id": "M01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": 1.0},
                    {"id": "M02", "kind": "model", "engine": "remotion", "startSec": 1.0, "endSec": 2.0},
                ],
            )
            (proj / "remotion" / "src" / "data" / "anchors.ts").write_text(
                "export const FPS = 30;\n"
                "export const TOTAL_FRAMES = 60;\n"
                "export const STEPS = {\n"
                "  M01: { start: 0.0, end: 1.0, dur: 1.0 },\n"
                "  M02: { start: 1.0, end: 2.0, dur: 1.0 },\n"
                "};\n",
                encoding="utf-8",
            )
            env = dict(os.environ, REMOTION_BROWSER_EXECUTABLE=str(browser_bin))
            proc = subprocess.run(
                [sys.executable, str(CHECK_VISUAL_SCRIPT), str(proj), "--only", "stills", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(proc.stdout)
            self.assertTrue(doc["ok"], doc)
            stills_gate = doc["gates"]["stills"]
            expected_sheet = proj / "edit" / "_engineering" / "stills" / "contact_sheet.jpg"
            self.assertEqual(stills_gate.get("contactSheet"), str(expected_sheet), stills_gate)
            self.assertTrue(expected_sheet.is_file(), "stills must auto-emit contact_sheet.jpg")
            self.assertGreater(expected_sheet.stat().st_size, 4096)

            manifest = json.loads((proj / "edit" / "_engineering" / "stills" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest.get("contactSheet"), "edit/_engineering/stills/contact_sheet.jpg")

            with Image.open(expected_sheet) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertEqual(im.mode, "RGB")
                self.assertGreater(im.width, 200)
                self.assertGreater(im.height, 200)
            counts = _count_guide_color_pixels(expected_sheet)
            self.assertGreater(counts["coral"], 50, f"expected personSlot circular guide overlay: {counts}")
            self.assertGreater(counts["cyan"], 50, f"expected stage safe-zone guide overlay: {counts}")
            self.assertGreater(counts["amber"], 50, f"expected captionSafe guide overlay: {counts}")

    @unittest.skipUnless(_have_media_tools(), "needs ffmpeg/ffprobe")
    def test_deliver_split_hybrid_and_footage_emit_8_frame_contact_sheet_without_raw_visual_path(self) -> None:
        """Split delivery with raw_visual_path=None (footage-only / hybrid) extracts 8 frames from final visual_out."""
        with tempfile.TemporaryDirectory() as td:
            proj = (Path(td) / "split_sheet").resolve()
            (proj / "edit" / "_engineering").mkdir(parents=True)
            (proj / "material").mkdir(parents=True)

            _make_person_video(proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0)
            _make_color_video(proj / "material" / "clip.mp4", size="640x360", dur=2.0, color="0x1C2434")
            _seed_edl(proj, 2.0)
            (proj / "frame.json").write_text(
                json.dumps({"framePreset": "vertical-zine-head", "canvas": {"w": 540, "h": 960, "fps": 30}}),
                encoding="utf-8",
            )
            (proj / "storyboard.json").write_text(
                json.dumps({
                    "version": "storyboard/3",
                    "framePreset": "vertical-zine-head",
                    "canvas": {"width": 540, "height": 960, "fps": 30},
                    "shots": [
                        {
                            "id": "V01", "kind": "footage", "engine": "ffmpeg-cut",
                            "startSec": 0.0, "endSec": 2.0,
                            "clip": "material/clip.mp4", "clipIn": 0.0, "clipOut": 2.0,
                        },
                    ],
                }),
                encoding="utf-8",
            )

            env = dict(os.environ, DSH_TEST="1")
            proc = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((proj / "成品" / f"{proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(report["ok"], report)
            self.assertIsNone(report["input_identities"].get("visuals"))

            expected_cs = proj / "edit" / "_engineering" / "delivery_contact_sheet.jpg"
            self.assertEqual(report.get("delivery_contact_sheet"), str(expected_cs), report)
            self.assertTrue(expected_cs.is_file(), "deliver.py must auto-emit delivery_contact_sheet.jpg")
            self.assertGreater(expected_cs.stat().st_size, 4096)
            cs_info = report.get("delivery_contact_sheet_info") or {}
            self.assertEqual(cs_info.get("frameCount"), 8, cs_info)
            self.assertEqual(len(cs_info.get("timestamps") or []), 8, cs_info)

            with Image.open(expected_cs) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertEqual(im.mode, "RGB")
            counts = _count_guide_color_pixels(expected_cs)
            self.assertGreater(counts["coral"], 100, counts)
            self.assertGreater(counts["cyan"], 100, counts)
            self.assertGreater(counts["amber"], 100, counts)

            # Delivery fingerprint verifies with zero drift (engineering contact sheet does not pollute 成品/)
            fp = subprocess.run(
                [sys.executable, str(INTERNAL / "state_fingerprint.py"), "verify", str(proj)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(fp.returncode, 0, fp.stdout + fp.stderr)

    @unittest.skipUnless(_have_media_tools(), "needs ffmpeg/ffprobe")
    def test_deliver_composite_and_pure_talking_emit_8_frame_delivery_contact_sheet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            env = dict(os.environ, DSH_TEST="1")

            # A) Composite delivery (landscape-16x9 rectangular personSlot)
            comp_proj = root / "comp_sheet"
            (comp_proj / "edit" / "_engineering").mkdir(parents=True)
            (comp_proj / "material").mkdir(parents=True)
            _make_person_video(comp_proj / "edit" / "cut.mp4", size="640x360", dur=2.0)
            _make_tone_audio(comp_proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0)
            _make_color_video(comp_proj / "material" / "clip.mp4", size="640x360", dur=2.0, color="0x1C2434")
            _seed_edl(comp_proj, 2.0)
            (comp_proj / "frame.json").write_text(
                json.dumps({"framePreset": "landscape-16x9", "canvas": {"w": 960, "h": 540, "fps": 30}}),
                encoding="utf-8",
            )
            (comp_proj / "storyboard.json").write_text(
                json.dumps({
                    "version": "storyboard/3",
                    "framePreset": "landscape-16x9",
                    "canvas": {"width": 960, "height": 540, "fps": 30},
                    "shots": [
                        {
                            "id": "V01", "kind": "footage", "engine": "ffmpeg-cut",
                            "startSec": 0.0, "endSec": 2.0,
                            "clip": "material/clip.mp4", "clipIn": 0.0, "clipOut": 2.0,
                        },
                    ],
                }),
                encoding="utf-8",
            )
            p_comp = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(comp_proj), "--composite", "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_comp.returncode, 0, p_comp.stdout + p_comp.stderr)
            comp_rep = json.loads((comp_proj / "成品" / f"{comp_proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(comp_rep["ok"], comp_rep)
            comp_cs = comp_proj / "edit" / "_engineering" / "delivery_contact_sheet.jpg"
            self.assertEqual(comp_rep.get("delivery_contact_sheet"), str(comp_cs))
            self.assertTrue(comp_cs.is_file())
            self.assertEqual((comp_rep.get("delivery_contact_sheet_info") or {}).get("frameCount"), 8)
            comp_counts = _count_guide_color_pixels(comp_cs)
            self.assertGreater(comp_counts["coral"], 100, comp_counts)
            self.assertGreater(comp_counts["cyan"], 100, comp_counts)
            self.assertGreater(comp_counts["amber"], 100, comp_counts)

            # B) Pure-talking delivery (extracts 8 frames from person_out)
            talk_proj = root / "talk_sheet"
            (talk_proj / "edit" / "_engineering").mkdir(parents=True)
            (talk_proj / "project.yaml").write_text("slug: talk_sheet\ncapabilities: []\n", encoding="utf-8")
            _make_person_video(talk_proj / "edit" / "cut.mp4", size="540x960", dur=2.0)
            _make_tone_audio(talk_proj / "edit" / "_engineering" / "review_audio.m4a", dur=2.0)
            _seed_edl(talk_proj, 2.0)
            p_talk = subprocess.run(
                [sys.executable, str(DELIVER_SCRIPT), str(talk_proj), "--skip-gate", "--json"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_talk.returncode, 0, p_talk.stdout + p_talk.stderr)
            talk_rep = json.loads((talk_proj / "成品" / f"{talk_proj.name}_核验报告.json").read_text(encoding="utf-8"))
            self.assertTrue(talk_rep["ok"], talk_rep)
            self.assertEqual(talk_rep["delivery_mode"], "pure-talking")
            talk_cs = talk_proj / "edit" / "_engineering" / "delivery_contact_sheet.jpg"
            self.assertEqual(talk_rep.get("delivery_contact_sheet"), str(talk_cs))
            self.assertTrue(talk_cs.is_file())
            self.assertEqual((talk_rep.get("delivery_contact_sheet_info") or {}).get("frameCount"), 8)


if __name__ == "__main__":
    unittest.main()
