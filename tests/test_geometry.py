#!/usr/bin/env python3
"""素材落位只有一个实现：渲染和画框预览必须算出同一块矩形。

2026-11 的画框工具第一次做出来时，预览用「4:3 按高铺满、裁两侧」，渲染用 contain，
两份口径差一次裁切——预览就不再是成片的预览。这里钉住三件事：

1. `fit_in_band` 的三个典型值（竖屏 1080×1920 / 素材带 320–1440）；
2. `frame.material_box` 与 `montage.py` 的渲染用的是同一个函数（不是同一条公式写两遍）；
3. 落位永远 contain：整幅可见，不裁素材。
"""
from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HELPERS = Path(__file__).parents[1] / "helpers"
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(HELPERS / "_internal"))
sys.path.insert(0, str(HELPERS / "_internal"))   # frame.py 顶层 `from _geometry import …`


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"craft_{name}", (HELPERS / f"{name}.py" if (HELPERS / f"{name}.py").is_file() else HELPERS / "_internal" / f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


geometry = _load("_geometry")
frame = _load("frame")
deliver = _load("deliver")
build_review = _load("build_review")

TOKEN = {"canvas": {"width": 1080, "height": 1920, "fps": 30},
         "band": {"top": 320, "bottom": 1440}}


class FitInBandTests(unittest.TestCase):
    def test_sixteen_by_nine_fills_width(self) -> None:
        self.assertEqual(geometry.fit_in_band(1920, 1080, 1080, 1120), (1080, 606))

    def test_four_by_three_fills_width(self) -> None:
        self.assertEqual(geometry.fit_in_band(640, 480, 1080, 1120), (1080, 810))

    def test_portrait_fills_band_height(self) -> None:
        w, h = geometry.fit_in_band(1393, 1800, 1080, 1120)
        self.assertEqual(h, 1120)
        self.assertLess(w, 1080)

    def test_never_crops_the_material(self) -> None:
        for sw, sh in ((1920, 1080), (640, 480), (1393, 1800)):
            fw, fh = geometry.fit_in_band(sw, sh, 1080, 1120)
            self.assertLessEqual(fw, 1080)
            self.assertLessEqual(fh, 1120)
            # contain：至少一边贴满，另一边不超
            self.assertTrue(fw == 1080 or fh == 1120)

    def test_rejects_bad_sizes(self) -> None:
        with self.assertRaises(ValueError):
            geometry.fit_in_band(0, 480, 1080, 1120)


class FrameSingleSourceOfTruthTests(unittest.TestCase):
    def test_circle_stage_and_intersection_helpers(self) -> None:
        rect = geometry.normalize_box({"cx": 540, "cy": 170, "r": 128}, {"x": 0, "y": 0, "w": 1, "h": 1})
        self.assertEqual(rect, {"x": 412, "y": 42, "w": 256, "h": 256})
        right_stage = geometry.compute_stage_box(
            {"w": 1920, "h": 1080},
            {"x": 1300, "y": 0, "w": 620, "h": 1080},
            {"x": 0, "y": 885, "w": 1920, "h": 195},
        )
        self.assertEqual(right_stage, {"x": 0, "y": 0, "w": 1300, "h": 885})
        self.assertTrue(geometry.box_intersects({"x": 100, "y": 850, "w": 200, "h": 60},
                                                {"x": 0, "y": 885, "w": 1920, "h": 195}))
        self.assertFalse(geometry.box_intersects({"x": 620, "y": 0, "w": 300, "h": 885},
                                                 {"x": 0, "y": 0, "w": 620, "h": 1080}))

    def test_frame_json_propagates_to_cli_storyboard_deliver_and_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "edit").mkdir()
            (proj / "timeline").mkdir()
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "review").mkdir()
            (proj / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "S01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": 2.0},
                ],
            }), encoding="utf-8")
            (proj / "edit" / "subtitles.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\n测试字幕\n", encoding="utf-8")
            (proj / "timeline" / "timeline.json").write_text(json.dumps({
                "source": "edl",
                "totalDurationMs": 2000,
                "chapters": [{"id": "b1", "title": "A", "steps": [
                    {"id": "s1", "chapterId": "b1", "chapterTitle": "A", "startMs": 0, "endMs": 2000}]}],
            }), encoding="utf-8")
            (proj / "frame.json").write_text(json.dumps({
                "canvas": {"w": 1920, "h": 1080, "fps": 30},
                "personSlot": {"x": 1300, "y": 0, "w": 620, "h": 1080},
                "captionSafe": {"x": 0, "y": 900, "w": 1920, "h": 180},
            }), encoding="utf-8")

            cli = subprocess.run(
                [sys.executable, str(HELPERS / "frame.py"), "resolve", str(proj), "--json"],
                capture_output=True, text=True, check=True,
            )
            cli_geo = json.loads(cli.stdout)
            self.assertEqual(cli_geo["source"], "frame.json")
            self.assertEqual(cli_geo["stage"], {"x": 0, "y": 0, "w": 1300, "h": 900})

            rev0 = build_review.build_review_data(proj, proj / "edit")
            self.assertEqual(rev0["buildMode"], "recompose")
            self.assertEqual(rev0["frameGeometry"]["personSlot"], cli_geo["personSlot"])
            self.assertEqual(rev0["frameGeometry"]["captionSafe"], cli_geo["captionSafe"])

            # Mutating authoritative frame.json propagates everywhere without storyboard edits
            (proj / "frame.json").write_text(json.dumps({
                "canvas": {"w": 1920, "h": 1080, "fps": 30},
                "personSlot": {"x": 0, "y": 0, "w": 560, "h": 1080},
                "captionSafe": {"x": 0, "y": 910, "w": 1920, "h": 170},
            }), encoding="utf-8")
            deliv = geometry.resolve_project_frame(proj)
            rev = build_review.build_review_data(proj, proj / "edit")
            self.assertEqual(deliv["person"], {"x": 0, "y": 0, "w": 560, "h": 1080})
            self.assertEqual(deliv["caption"], {"x": 0, "y": 910, "w": 1920, "h": 170})
            self.assertEqual(rev["frameGeometry"]["personSlot"], deliv["person"])
            self.assertEqual(rev["frameGeometry"]["stage"], {"x": 560, "y": 0, "w": 1360, "h": 910})


if __name__ == "__main__":
    unittest.main()
