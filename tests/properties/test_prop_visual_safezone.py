#!/usr/bin/env python3
"""Property tests for thin deterministic visual quality gates (zero JSX/SVG regex false positives + font cmap coverage)."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_visual_quality  # noqa: E402
from properties import _prop  # noqa: E402


def _build_ttf(chars: set[str]) -> bytes:
    fb = FontBuilder(1000, isTTF=True)
    glyph_order = [".notdef"]
    cmap: dict[int, str] = {}
    for idx, ch in enumerate(sorted(chars)):
        gname = f"g{idx}"
        glyph_order.append(gname)
        cmap[ord(ch)] = gname
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({g: empty for g in glyph_order})
    fb.setupHorizontalMetrics({g: (500, 0) for g in glyph_order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "PropFont", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    buf = io.BytesIO()
    fb.save(buf)
    return buf.getvalue()


class ThinVisualGatePropertyTests(unittest.TestCase):
    def test_arbitrary_jsx_svg_transforms_and_font_sizes_never_false_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "src" / "Root.tsx").write_text(
                "export const RemotionRoot = () => null;\n", encoding="utf-8"
            )
            tsx = proj / "remotion" / "src" / "Scene.tsx"

            def prop(scene: dict) -> None:
                x = scene["x"]
                y = scene["y"]
                fs = scene["fontSize"]
                anchor = scene["textAnchor"]
                txt = scene["text"]
                tsx.write_text(
                    'export const Scene = () => (\n'
                    '  <svg width={1920} height={1080}>\n'
                    f'    <g transform="translate({x}, {y})">\n'
                    f'      <text x={{{x}}} y={{{y}}} fontSize={{{fs}}} textAnchor="{anchor}">{txt}</text>\n'
                    '    </g>\n'
                    '  </svg>\n'
                    ');\n',
                    encoding="utf-8",
                )
                rep = check_visual_quality.run_checks(proj)
                self.assertTrue(rep["ok"], (scene, rep))
                self.assertEqual(rep["errors"], [], (scene, rep))

            _prop.forall(_prop.gen_jsx_text_scene(), prop, examples=60, name="no_jsx_regex_false_positives")

    def test_font_glyph_coverage_blocks_iff_source_non_ascii_exceeds_font_cmap(self) -> None:
        alphabet = "核心洞察剪辑字幕加速测试数据模型结构节奏边界"
        gen = _prop.tuples(
            _prop.text(alphabet, min_size=1, max_size=8),
            _prop.text(alphabet, min_size=1, max_size=12),
            _prop.text("龘靐齉麤", min_size=1, max_size=3),
        )

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "public" / "fonts").mkdir(parents=True)
            (proj / "remotion" / "src" / "Root.tsx").write_text(
                "export const RemotionRoot = () => null;\n", encoding="utf-8"
            )
            tsx = proj / "remotion" / "src" / "Scene.tsx"
            ttf = proj / "remotion" / "public" / "fonts" / "prop.ttf"

            def prop(case: tuple[str, str, str]) -> None:
                src_text, font_text, comment_text = case
                src_set = set(src_text)
                font_set = set(font_text)
                expected_missing = sorted(src_set - font_set)

                ttf.write_bytes(_build_ttf(font_set))
                tsx.write_text(
                    'import { staticFile } from "remotion";\n'
                    f'// line comment ignored: {comment_text}\n'
                    f'/* block comment ignored: {comment_text} */\n'
                    'const f = staticFile("fonts/prop.ttf");\n'
                    f'export const Scene = () => <div style={{{{ fontFamily: "PropFont" }}}}>{src_text}</div>;\n',
                    encoding="utf-8",
                )
                rep = check_visual_quality.run_checks(proj)
                cov_errs = [e for e in rep["errors"] if e["rule"] == "Q_FONT_GLYPH_COVERAGE"]
                if expected_missing:
                    self.assertFalse(rep["ok"], (case, rep))
                    self.assertEqual(len(cov_errs), 1, rep)
                    self.assertEqual(cov_errs[0]["missingCount"], len(expected_missing), cov_errs[0])
                    self.assertEqual(cov_errs[0]["missingChars"], expected_missing[:20], cov_errs[0])
                else:
                    self.assertTrue(rep["ok"], (case, rep))
                    self.assertEqual(cov_errs, [], rep)

            _prop.forall(gen, prop, examples=40, name="font_cmap_coverage_exact")


if __name__ == "__main__":
    unittest.main()
