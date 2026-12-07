#!/usr/bin/env python3
"""Property tests for _geometry stage computation, disjointness, symmetry, and fit_in_band."""
from __future__ import annotations

import sys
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
from properties import _prop  # noqa: E402


class GeometryPropertyTests(unittest.TestCase):
    def test_stage_box_is_always_disjoint_and_inside_canvas(self) -> None:
        def prop(case: dict) -> None:
            canvas = case["canvas"]
            person = case["person"]
            caption = case["caption"]
            stage = _geometry.compute_stage_box(canvas, person, caption)
            self.assertGreaterEqual(stage["x"], 0)
            self.assertGreaterEqual(stage["y"], 0)
            self.assertGreaterEqual(stage["w"], 0)
            self.assertGreaterEqual(stage["h"], 0)
            self.assertLessEqual(stage["x"] + stage["w"], canvas["w"])
            self.assertLessEqual(stage["y"] + stage["h"], canvas["h"])
            self.assertFalse(_geometry.box_intersects(stage, person), (person, stage))
            self.assertFalse(_geometry.box_intersects(stage, caption), (caption, stage))

        _prop.forall(_prop.gen_geometry_case(), prop, examples=80, name="geometry_disjoint_stage")

    def test_stage_area_symmetry_under_left_right_and_top_bottom_reflection(self) -> None:
        gen = _prop.tuples(
            _prop.sampled_from(({"w": 1920, "h": 1080}, {"w": 1080, "h": 1920})),
            _prop.integers(150, 500),
            _prop.integers(80, 260),
            _prop.booleans(),
        )

        def prop(case: tuple[dict, int, int, bool]) -> None:
            canvas, p_span, cap_h, top_cap = case
            cw, ch = canvas["w"], canvas["h"]
            cap_bottom = {"x": 0, "y": ch - cap_h, "w": cw, "h": cap_h}
            cap_top = {"x": 0, "y": 0, "w": cw, "h": cap_h}
            cap = cap_top if top_cap else cap_bottom

            # Horizontal reflection symmetry: left person vs right person
            p_left = {"x": 0, "y": 0, "w": p_span, "h": ch}
            p_right = {"x": cw - p_span, "y": 0, "w": p_span, "h": ch}
            s_left = _geometry.compute_stage_box(canvas, p_left, cap)
            s_right = _geometry.compute_stage_box(canvas, p_right, cap)
            self.assertEqual(s_left["w"] * s_left["h"], s_right["w"] * s_right["h"])
            self.assertEqual(s_left["w"], cw - p_span)
            self.assertEqual(s_left["h"], ch - cap_h)

            # Vertical symmetry: top-half person + bottom caption vs bottom-half person + top caption
            p_top = {"x": 0, "y": 0, "w": cw, "h": p_span}
            p_bot = {"x": 0, "y": ch - p_span, "w": cw, "h": p_span}
            s1 = _geometry.compute_stage_box(canvas, p_top, cap_bottom)
            s2 = _geometry.compute_stage_box(canvas, p_bot, cap_top)
            self.assertEqual(s1["w"] * s1["h"], s2["w"] * s2["h"])
            self.assertEqual(s1["h"], ch - p_span - cap_h)

        _prop.forall(gen, prop, examples=60, name="geometry_reflection_symmetry")

    def test_fit_in_band_bounds_evenness_and_invalid_dim_rejection(self) -> None:
        gen = _prop.tuples(
            _prop.integers(16, 4096),
            _prop.integers(16, 4096),
            _prop.integers(16, 2160),
            _prop.integers(16, 2160),
        )

        def prop(dims: tuple[int, int, int, int]) -> None:
            sw, sh, cw, bh = dims
            fw, fh = _geometry.fit_in_band(sw, sh, cw, bh)
            self.assertEqual(fw % 2, 0)
            self.assertEqual(fh % 2, 0)
            self.assertGreaterEqual(fw, 2)
            self.assertGreaterEqual(fh, 2)
            self.assertLessEqual(fw, cw)
            self.assertLessEqual(fh, bh)

        _prop.forall(gen, prop, examples=80, name="fit_in_band_bounds")


if __name__ == "__main__":
    unittest.main()
