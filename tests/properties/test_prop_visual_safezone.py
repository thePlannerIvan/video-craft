#!/usr/bin/env python3
"""Property tests for static caption/screen-text anchor-aware bounding box estimation and safe-zone bounds."""
from __future__ import annotations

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

import _geometry  # noqa: E402
import check_visual_quality  # noqa: E402
from properties import _prop  # noqa: E402


class VisualSafezonePropertyTests(unittest.TestCase):
    def test_span_for_align_and_estimate_text_width_algebraic_properties(self) -> None:
        gen = _prop.tuples(
            _prop.floats(0.0, 1920.0, decimals=1),
            _prop.text("ABCabc中文测试123", min_size=1, max_size=12),
            _prop.text("XYZ中文", min_size=1, max_size=6),
            _prop.floats(12.0, 80.0, decimals=1),
            _prop.sampled_from(("start", "left", "middle", "center", "end", "right")),
        )

        def prop(case: tuple[float, str, str, float, str]) -> None:
            x, s1, s2, fs, align = case
            w1 = check_visual_quality._estimate_text_width(s1, fs)
            w2 = check_visual_quality._estimate_text_width(s2, fs)
            w12 = check_visual_quality._estimate_text_width(s1 + s2, fs)
            self.assertAlmostEqual(w12, w1 + w2, places=6)
            self.assertAlmostEqual(
                check_visual_quality._estimate_text_width(s1, fs * 2.0),
                w1 * 2.0,
                places=6,
            )

            left, right = check_visual_quality._span_for_align(x, w1, align)
            self.assertAlmostEqual(right - left, w1, places=6)
            if align in ("end", "right"):
                self.assertAlmostEqual(right, x, places=6)
            elif align in ("middle", "center"):
                self.assertAlmostEqual((left + right) / 2.0, x, places=6)
            else:
                self.assertAlmostEqual(left, x, places=6)

        _prop.forall(gen, prop, examples=70, name="text_width_and_align_span")

    def test_remotion_safezone_detects_text_anchor_overlap_iff_bbox_collides(self) -> None:
        geo = _geometry.resolve_project_frame()
        person = geo["person"]
        caption = geo["caption"]

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tsx = base / "Scene.tsx"
            tsx_exempt = base / "Exempt.tsx"

            def prop(scene: dict) -> None:
                x = scene["x"]
                y = scene["y"]
                fs = scene["fontSize"]
                anchor = scene["textAnchor"]
                txt = scene["text"]

                est_w = max(20.0, sum(fs * (1.0 if ord(ch) > 127 else 0.58) for ch in txt))
                left_x = x - est_w / 2.0 if anchor == "middle" else (x - est_w if anchor == "end" else x - 4.0)
                expected_box = {
                    "x": int(round(left_x)),
                    "y": max(0, int(round(y - fs))),
                    "w": int(round(est_w)),
                    "h": max(8, int(round(fs))),
                }
                collides = (
                    _geometry.box_intersects(expected_box, person)
                    or _geometry.box_intersects(expected_box, caption)
                )

                tsx.write_text(
                    'export const Scene = () => (\n'
                    '  <svg width={1920} height={1080}>\n'
                    f'    <text x={{{x}}} y={{{y}}} fontSize={{{fs}}} textAnchor="{anchor}">{txt}</text>\n'
                    '  </svg>\n'
                    ');\n',
                    encoding="utf-8",
                )
                errs: list[dict] = []
                check_visual_quality._check_remotion_safe_zones([tsx], geo, errs)
                has_q3 = any(e["rule"] == "Q3_SAFEZONE" for e in errs)
                self.assertEqual(has_q3, collides, (scene, expected_box, errs))

                # Exempt role wrapper must suppress Q3_SAFEZONE even inside person/caption zone
                tsx_exempt.write_text(
                    'export const Exempt = () => (\n'
                    '  <div data-role="caption">\n'
                    '    <svg width={1920} height={1080}>\n'
                    f'      <text x={{{x}}} y={{{y}}} fontSize={{{fs}}} textAnchor="{anchor}">{txt}</text>\n'
                    '    </svg>\n'
                    '  </div>\n'
                    ');\n',
                    encoding="utf-8",
                )
                errs_exempt: list[dict] = []
                check_visual_quality._check_remotion_safe_zones([tsx_exempt], geo, errs_exempt)
                self.assertFalse(any(e["rule"] == "Q3_SAFEZONE" for e in errs_exempt))

            _prop.forall(_prop.gen_jsx_text_scene(), prop, examples=60, name="remotion_safezone_anchor_bbox")


if __name__ == "__main__":
    unittest.main()
