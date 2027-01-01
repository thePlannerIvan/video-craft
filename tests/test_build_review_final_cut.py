#!/usr/bin/env python3
"""成片态审阅（final-cut）与工程态审阅（storyboard / Remotion）的合法入口。

仅含成片、没有 Remotion / storyboard.json 的项目：
1. 没有 `storyboard.json` / `remotion/src/Root.tsx`、也不给 `--final-cut` → 退 2（page 拒绝）；
2. 仅有已退役的 `recompose.json`、没有 `storyboard.json` / Remotion → 仍退 2；
3. 显式 `--final-cut` → 退 0，`buildMode == "final-cut"`；
4. 含 `storyboard.json`（纯实拍或含 Remotion）→ 默认进入工程态预览（`buildMode == "recompose"`）。

成片用 ffmpeg 生成 2 秒小视频，不连网、不跑渲染与浏览器。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
HELPERS = SKILL / "helpers"
BUILD_REVIEW = HELPERS / "_internal" / "build_review.py"
FFMPEG = shutil.which("ffmpeg") is not None


def _tiny_final(path: Path) -> None:
    """2 秒、带音轨的小成片：够 build_review 认成 compositeVideo 即可。"""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=#203040:s=320x180:d=2:r=30",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True)


@unittest.skipUnless(FFMPEG, "ffmpeg required")
class FinalCutBuildModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls._template = Path(cls._tmp.name) / "final.mp4"
        _tiny_final(cls._template)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._case = tempfile.TemporaryDirectory()
        self.project = Path(self._case.name) / "demo"
        (self.project / "edit").mkdir(parents=True)
        (self.project / "review").mkdir()
        shutil.copy(self._template, self.project / "edit" / "final.mp4")
        (self.project / "edit" / "edl.json").write_text(json.dumps({
            "sources": {"A": "edit/final.mp4"},
            "ranges": [
                {"source": "A", "start": 0.0, "end": 1.0,
                 "beat": "01", "quote": "第一句"},
                {"source": "A", "start": 1.0, "end": 2.0,
                 "beat": "02", "quote": "第二句"},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        (self.project / "review" / "media.json").write_text(json.dumps({
            "compositeVideo": "edit/final.mp4",
        }), encoding="utf-8")

    def tearDown(self) -> None:
        self._case.cleanup()

    def build(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(self.project), *args],
            capture_output=True, text=True, timeout=60)

    def review_data(self) -> dict:
        path = self.project / "review" / "review_data.json"
        return json.loads(path.read_text(encoding="utf-8"))

    # ── 用例 ────────────────────────────────────────────────────────────
    def test_no_montage_plan_still_rejected_as_page(self) -> None:
        """没有 montage 计划、也没声明 --final-cut：page 拒绝逻辑保持原样。"""
        proc = self.build()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("已退休", proc.stderr)
        self.assertFalse((self.project / "review" / "review_data.json").exists())

    def test_explicit_final_cut_flag_builds(self) -> None:
        """只有渲好的成片、没有 montage 计划：显式 --final-cut 是合法入口。"""
        proc = self.build("--final-cut")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.review_data()
        self.assertEqual(data["buildMode"], "final-cut")
        self.assertIs(data["media"]["layersBaked"], True)
        self.assertTrue(data.get("liveSourceHash"))
        self.assertIn("cutWorkbenchRel", data["media"])
        index_html = (self.project / "review" / "index.html").read_text(encoding="utf-8")
        self.assertIn("WORKBENCH_TOKENS_BEGIN", index_html)
        self.assertNotIn("final-cut-badge", index_html)
        self.assertNotIn("成片态·无工程态", index_html)

    def test_live_digest_uses_the_new_manifest_on_initial_build_and_media_switch(self):
        sys.path.insert(0, str(BUILD_REVIEW.parent))
        self.addCleanup(sys.path.pop, 0)
        from state_fingerprint import source_digest
        for name in ("final.mp4", "replacement.mp4"):
            with self.subTest(name=name):
                media = self.project / "edit" / name
                if not media.is_file():
                    shutil.copy(self._template, media)
                (self.project / "review/media.json").write_text(json.dumps({"compositeVideo": f"edit/{name}"}))
                proc = self.build("--final-cut")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                expected = self.review_data()["liveSourceHash"]
                self.assertEqual(expected, source_digest(self.project.resolve()))
                media.write_bytes(media.read_bytes() + b"changed")
                self.assertNotEqual(expected, source_digest(self.project.resolve()))

    def test_allow_page_flag_is_retired(self) -> None:
        """--allow-page 旧十步页开关已随 v3.2 退役。"""
        proc = self.build("--allow-page")
        self.assertNotEqual(proc.returncode, 0)

    def test_pure_live_action_storyboard_builds_engineering_recompose_mode_without_final_cut(self) -> None:
        """无 remotion/ 的纯实拍/录屏 storyboard.json 走工程预览（recompose），不强退到依赖成品的 final-cut。"""
        (self.project / "edit" / "final.mp4").unlink()
        (self.project / "review" / "media.json").unlink()
        (self.project / "edit" / "_engineering").mkdir(parents=True, exist_ok=True)
        shutil.copy(self._template, self.project / "edit" / "_engineering" / "cut.mp4")
        (self.project / "storyboard.json").write_text(
            json.dumps(
                {
                    "version": "storyboard/3",
                    "canvas": {"width": 1080, "height": 1920, "fps": 30},
                    "shots": [
                        {"id": "S01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 1.0},
                        {"id": "S02", "kind": "footage", "engine": "ffmpeg-cut", "startSec": 1.0, "endSec": 2.0},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.build()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.review_data()
        self.assertEqual(data["buildMode"], "recompose")
        self.assertEqual(data["media"]["speakerVideo"], "edit/_engineering/cut.mp4")
        self.assertNotIn("density", data)

    def test_legacy_recompose_json_alone_does_not_activate_engineering_mode(self) -> None:
        """已退役的 recompose.json 单独存在时，不再激活工程态预览（须有 storyboard.json 或 Remotion）。"""
        (self.project / "recompose.json").write_text(
            json.dumps({"mode": "recompose", "version": 1}), encoding="utf-8"
        )
        proc = self.build()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("已退休", proc.stderr)

    def test_remotion_and_storyboard_builds_engineering_review_without_recompose_modules(self) -> None:
        """含 storyboard.json + remotion/src/Root.tsx 的项目在无 recompose_plan/review_slices 时正常构建工程态审阅。"""
        self.assertFalse((HELPERS / "_internal" / "recompose_plan.py").exists())
        self.assertFalse((HELPERS / "_internal" / "review_slices.py").exists())
        (self.project / "remotion" / "src").mkdir(parents=True, exist_ok=True)
        (self.project / "remotion" / "src" / "Root.tsx").write_text(
            "export const RemotionRoot = () => null;\n", encoding="utf-8"
        )
        (self.project / "storyboard.json").write_text(
            json.dumps(
                {
                    "version": "storyboard/3",
                    "canvas": {"width": 1080, "height": 1920, "fps": 30},
                    "shots": [
                        {"id": "S01", "kind": "motion", "engine": "remotion", "startSec": 0.0, "endSec": 2.0},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.build("--allow-static")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.review_data()
        self.assertEqual(data["buildMode"], "recompose")
        self.assertNotIn("density", data)

        # review_inbox CLI works cleanly without recompose_plan and rejects retired density records
        (self.project / "review" / "review-submissions.json").write_text(
            json.dumps(
                {
                    "contract_version": "video-craft-review-submissions/1.0.0",
                    "records": [
                        {"phase": "overall", "text": "整体节奏很好", "createdAt": "2026-12-14T00:00:00Z"},
                        {"phase": "density", "lines": [{"id": "l001", "state": "off"}], "createdAt": "2026-12-14T00:00:01Z"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        inbox_proc = subprocess.run(
            [sys.executable, str(HELPERS / "review_inbox.py"), str(self.project)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(inbox_proc.returncode, 1, inbox_proc.stdout + inbox_proc.stderr)
        receipt = json.loads(inbox_proc.stdout)
        self.assertEqual(len(receipt["imported"]), 1)
        self.assertEqual(len(receipt["rejected"]), 1)


if __name__ == "__main__":
    unittest.main()

class ReviewEntryModeTests(unittest.TestCase):
    """`review.py` 是给人用的唯一入口：工程态（storyboard/Remotion）与成片态路由必须准确。"""

    def setUp(self) -> None:
        import importlib.util
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "edit").mkdir()
        spec = importlib.util.spec_from_file_location("craft_review", HELPERS / "review.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        self.review = mod

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_remotion_project_resolves_to_engineering_mode_and_legacy_recompose_json_is_rejected(self) -> None:
        (self.root / "recompose.json").write_text('{"mode":"recompose"}', encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            self.review.resolve_review_mode(self.root)
        self.assertEqual(ctx.exception.code, 2)
        self.assertFalse(self.review._requires_live_stage(self.root))

        (self.root / "remotion" / "src").mkdir(parents=True)
        (self.root / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
        self.assertEqual(self.review.resolve_review_mode(self.root), "recompose")
        self.assertTrue(self.review._requires_live_stage(self.root))

    def test_explicit_flag_for_final_cut_only_project(self) -> None:
        self.assertEqual(self.review.resolve_review_mode(self.root, final_cut=True), "final-cut")
        with self.assertRaises(SystemExit) as ctx:
            self.review.resolve_review_mode(self.root)
        self.assertEqual(ctx.exception.code, 2)

    def test_storyboard_without_remotion_resolves_to_recompose_and_cli_accepts_open_flag(self) -> None:
        (self.root / "storyboard.json").write_text(
            json.dumps(
                {
                    "version": "storyboard/3",
                    "shots": [
                        {"id": "S01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 2.0},
                        {"id": "D01", "kind": "screen-demo", "engine": "ffmpeg-cut", "startSec": 2.0, "endSec": 5.0},
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.review.resolve_review_mode(self.root), "recompose")
        self.assertEqual(self.review.resolve_review_mode(self.root, final_cut=True), "final-cut")
        self.assertFalse(self.review._requires_live_stage(self.root))

        help_proc = subprocess.run(
            [sys.executable, str(HELPERS / "review.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        self.assertIn("--open", help_proc.stdout)
        self.assertIn("--no-open", help_proc.stdout)

