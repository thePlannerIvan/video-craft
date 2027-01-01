"""EDL 剪接预演面（第四条形状：**在板子上挑**）的回归网。

**基线是"无覆盖"**：接缝之前这一条线没有任何测试（`apply_selection` 只在 `test_edit_contracts.py`
的注释里出现过一次，`edl_preview_build/serve` 与 `selections.json` 零覆盖）。这个文件是它的
**第一张**回归网 —— 接缝顺带给它一张网，本身就是一项产出。

要证明的事：

  ① **面的形状**：`dir` ＝ 素材与剪辑目录的**公共根**（页面里那些 `/<素材>.mp4` 从写出来那天起
     就假定 serve root 是它）；`entry` 相对 `dir`；`feedback` 就是 `selections.json`
     （保存语义整份覆盖，与旧 `/api/save` **1:1**，不需要任何收件层形状翻译）；`watch` 盯 `edl.json`。
  ② **页面契约**：裸标记只此一次（R3）· **R11** 永久刷新出口且是**纯 HTML 链接**（不依赖页面自己的
     JS）· **R10** 整体入口（独立存档、不写 `selections.json`）· 没有顶层读存储（不透明源陷阱）·
     **没有任何 `await` 排在渲染前面**。
  ③ **验证第 12 条**：加载后断页**真的长出了内容**（DOM 里的词数），不是只看宿主返回 ok。
  ④ **验证第 13 条（反面对照）**：把 `connect()` 换成**永不返回** → 页面**仍须**完整画出来。
  ⑤ **保存**：拖选一个词 → 保存 → `selections.json` 被整份覆盖，键与旧时代一致（含照旧写回去的 `dir`）。
  ⑥ **整体意见**：独立存档，**不写** `selections.json`。
  ⑦ **Range**：真素材（四个真项目里素材最大的那个）上 `bytes=0-1023` **只发 1024 B**。

跑法：`tests/` 下
    PYTHONPATH=..:../helpers python -m unittest test_edl_review
加了 `VIDEO_CRAFT_BROWSER_TESTS=1` 才跑浏览器那几条（DOM / 反面对照 / 保存 / 整体意见）。

真项目**只读**：测试自己把它硬链接成一个工作副本（大素材不复制），在副本里改与写。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HELPERS = Path(__file__).parents[1] / "helpers"
VIDEO_CRAFT = Path(__file__).parents[1]
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(HELPERS / "_internal"))
sys.path.insert(0, str(HELPERS / "_internal"))
sys.path.insert(0, str(HELPERS / "_internal" / "lib"))

from lib.planners_modules import resolve_module  # noqa: E402
sys.path.insert(0, str(resolve_module('planners-review-core') / 'scripts' / 'lib'))
import review_host            # noqa: E402
if __package__:
    from .workbench_brand import assert_workbench_brand
else:
    from workbench_brand import assert_workbench_brand
import edl_review_surface     # noqa: E402
from _stage import inline_review_receipts  # noqa: E402

WORDS = "#transcript-root .clip-row .tok.word"
REAL_PROJECTS = Path(
    os.environ.get("VIDEO_CRAFT_REAL_PROJECTS", str(VIDEO_CRAFT.parents[2] / "05-VideoProject"))
)


def have_playwright():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def biggest_real_project():
    """素材最大的那个真项目（Range 要在真大小的文件上验，不是在玩具上）。

    Only COMPLETE projects qualify: a project whose `edl.json` names a source that
    is no longer on disk (one real project lost its generated `edit/filled/*.mp4`)
    makes a half-materialised fixture, and the page then cannot resolve that URL —
    the fixture fails for a reason that has nothing to do with the transport this
    module tests. A hole in the sources is that project's problem, not this test's.
    """
    chosen = None
    for edl in sorted(REAL_PROJECTS.glob("*/edit/edl.json")):
        try:
            doc = json.loads(edl.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        total = 0
        complete = True
        for value in (doc.get("sources") or {}).values():
            path = Path(value)
            path = path if path.is_absolute() else (edl.parent / path)
            if not path.is_file():
                complete = False
                break
            total += path.stat().st_size
        if complete and total and (chosen is None or total > chosen[1]):
            chosen = (edl.parent.parent, total)
    return chosen


def _must_materialise(project: Path) -> set:
    """The few paths THIS module touches directly: `edl.json` and its sources.

    `edl.json` because `make_work_copy` reads and rewrites it here; the sources
    because the HTTP Range assertions measure the real byte ranges of real media,
    and a silently absent one would fail them for the wrong reason.

    Deliberately NOT "everything under edit/": a real project's `edit/` also holds
    the previous run's outputs (`verify/*.png` stills and the like), and on a
    cloud-backed workspace those are placeholders that cannot be materialised at
    all — `os.link` and `shutil.copy2` both raise TimeoutError. Tolerating them is
    safe because the preview build below is the real arbiter: if a skipped file
    was in fact needed, the build fails and says which file it could not read.
    """
    must = set()
    edit = project / "edit"
    try:
        must.add((edit / "edl.json").relative_to(project))
        doc = json.loads((edit / "edl.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return must
    for value in (doc.get("sources") or {}).values():
        source = Path(value)
        source = source if source.is_absolute() else (edit / source)
        try:
            must.add(source.resolve().relative_to(project.resolve()))
        except ValueError:
            pass
    return must


def make_work_copy(project: Path, into: Path) -> Path:
    """把真项目硬链接成副本：小文件复制、`.mp4` 只 `link`（同 inode，不占空间、也不用等）。

    **不能用符号链接**：宿主对静态文件做 realpath 包含性校验，指向根外的软链会被（正确地）404。
    硬链接的路径就在根里，所以既省空间又照常能 Range。

    拷贝是**尽力而为**的：`_must_materialise` 之外的文件物化不了就跳过并记账，不让一个与本次
    审阅无关的云盘占位文件把闸门判死。必需文件失败仍然直接抛出。
    """
    target = into / project.name
    target.mkdir(parents=True)
    must = _must_materialise(project)
    skipped = []
    for src in project.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(project)
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if src.suffix.lower() in (".mp4", ".mov", ".m4v"):
                os.link(src, dest)
            else:
                shutil.copy2(src, dest)
        except OSError:
            if rel in must:
                raise
            skipped.append(rel)
    if skipped:
        print(f"  （{len(skipped)} 个与本次审阅无关的文件无法物化，已跳过："
              f"{', '.join(str(p) for p in skipped[:3])}"
              f"{' …' if len(skipped) > 3 else ''}）")
    # 副本里 edl.json 的素材路径指回**真项目**的绝对路径 → 公共根会被拉到工作区顶上。
    # 改写成"从剪辑目录到副本里那份素材"的相对路径（副本与原项目同一套布局，所以这个相对
    # 路径一模一样）。**不许压平成 `../<文件名>`**：真项目会把素材放在子目录里
    # （实测 `../assets/BLACK_talk.mp4`），压平之后那个 URL 在 serve root 下根本不存在。
    edit = target / "edit"
    original_edit = project / "edit"
    doc = json.loads((edit / "edl.json").read_text(encoding="utf-8"))
    for key, value in list((doc.get("sources") or {}).items()):
        source = Path(value)
        source = source if source.is_absolute() else (original_edit / source)
        doc["sources"][key] = os.path.relpath(source.resolve(), original_edit).replace(os.sep, "/")
    (edit / "edl.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return edit


def http(url, headers=None):
    """返回 (status, 大小写不敏感的响应头, 字节)。HTTP 头名大小写不敏感，所以按小写存。"""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


class EdlRealProjectCase(unittest.TestCase):
    """真项目（硬链接副本）：建页 → 面 → 宿主 → Range。**只读真项目本身。**"""

    @classmethod
    def setUpClass(cls):
        found = biggest_real_project()
        if found is None:
            raise unittest.SkipTest("找不到带 edl.json 的真项目")
        cls.real, cls.real_bytes = found
        cls.tmp = Path(tempfile.mkdtemp(prefix="edl-review-real-")).resolve()
        cls.edit = make_work_copy(cls.real, cls.tmp)
        for script in ("edl_preview_build.py",):
            done = subprocess.run([sys.executable, str((HELPERS / script) if (HELPERS / script).is_file() else (HELPERS / "_internal" / script)), str(cls.edit)],
                                  capture_output=True, text=True)
            if done.returncode != 0:
                raise AssertionError(f"{script} 失败：{done.stdout}{done.stderr}")
        cls.info = edl_review_surface.open_review(cls.edit, open_browser=False)
        cls.base = f"http://127.0.0.1:{cls.info['port']}"
        cls.page_text = (cls.edit / "edl_preview.html").read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        review_host.stop_host(cls.info)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_real_project_still_points_its_media_outside_the_edit_dir(self):
        """这一面的形状之所以是"公共根"，是因为素材天生在剪辑目录之外。先把这个前提钉住。"""
        edit = self.real / "edit"
        doc = json.loads((edit / "edl.json").read_text(encoding="utf-8"))
        outside = []
        for value in doc["sources"].values():
            path = Path(value)
            path = path if path.is_absolute() else (edit / path)
            if not str(path.resolve()).startswith(str(edit.resolve()) + os.sep):
                outside.append(path)
        self.assertTrue(outside, "这个真项目的素材应当在 edit_dir 之外（不然这一面就没必要取公共根）")
        self.assertEqual(edl_review_surface.common_root(self.edit), self.tmp / self.real.name)

    def test_a_single_range_sends_exactly_that_many_bytes_not_the_whole_file(self):
        """**"看着像支持"不算** —— 这条断言的是**实收字节数**，用的是真素材的真实大小。"""
        proj_copy = (self.tmp / self.real.name).resolve()
        serve_root = edl_review_surface.common_root(self.edit).resolve()
        edl_doc = json.loads((self.edit / "edl.json").read_text(encoding="utf-8"))
        candidates: list[Path] = []
        for value in (edl_doc.get("sources") or {}).values():
            p = Path(value)
            p = (p if p.is_absolute() else (self.edit / p)).resolve()
            if p.is_file() and p.suffix.lower() == ".mp4":
                candidates.append(p)
        if not candidates:
            for p in proj_copy.rglob("*.mp4"):
                rel_parts = p.relative_to(proj_copy).parts
                if "成品" in rel_parts or "_render" in rel_parts:
                    continue
                if p.is_file():
                    candidates.append(p.resolve())
        self.assertTrue(candidates, f"在 {proj_copy} 下找不到真素材 .mp4")
        asset = max(candidates, key=lambda p: p.stat().st_size)
        size = asset.stat().st_size
        self.assertGreater(size, 100 * 1024 * 1024, "该用素材最大的那个真项目来验 Range")
        rel_url = asset.relative_to(serve_root).as_posix()
        url = f"{self.base}/{urllib.parse.quote(rel_url, safe='/')}"

        status, headers, body = http(url, {"Range": "bytes=0-1023"})
        self.assertEqual(status, 206)
        self.assertEqual(len(body), 1024, f"只该发 1024 B，不是整个 {size} B")
        self.assertEqual(headers["content-range"], f"bytes 0-1023/{size}")
        self.assertEqual(headers["content-length"], "1024")
        self.assertEqual(headers["accept-ranges"], "bytes")
        with open(asset, "rb") as handle:
            self.assertEqual(body, handle.read(1024), "取回的要真的是**那一段**字节")

        status, headers, body = http(url)
        self.assertEqual(status, 200)
        self.assertEqual(len(body), size)
        self.assertEqual(headers["accept-ranges"], "bytes", "整份也要声明能分段，否则浏览器不知道可以 seek")

        status, headers, body = http(url, {"Range": f"bytes={size}-"})
        self.assertEqual(status, 416)
        self.assertEqual(headers["content-range"], f"bytes */{size}")
        self.assertEqual(len(body), 0)

    def test_the_service_root_is_the_common_root_so_the_pages_media_urls_are_unchanged(self):
        """页面里那些 `/<素材>.mp4` 是**相对 serve root**（公共根）写的 —— 这也是 `dir` 的取值理由。"""
        self.assertTrue((self.tmp / self.real.name / "edit").is_dir())
        self.assertIn("{{REVIEW_BRIDGE}}", self.page_text, "磁盘上那一份带着注入点")
        entry = json.loads((self.edit / "edl_review_surface.json").read_text(encoding="utf-8"))["entry"]
        status, _, body = http(f"{self.base}/{urllib.parse.quote(entry)}")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertNotIn("{{REVIEW_BRIDGE}}", text, "serve 出去的页面里注入点必须已被换掉")
        self.assertIn("/__review/bridge.js", text)
        self.assertIn("const SEGS = [", text)
        # 页面给播放器的 URL 一律是 **serve root 下的绝对路径**（`/xxx.mp4`）——这一条从写出来
        # 那天起就假定 serve root 是公共根，也是 `dir` 取公共根的理由。逐个核对真的能落到文件上。
        match = re.search(r"^const SRC = (\{.*?\});$", text, re.M)
        self.assertIsNotNone(match, "页面里没有 const SRC = {…}")
        src = json.loads(match.group(1))
        self.assertTrue(src, "SRC 不该是空的")
        for key, url in src.items():
            with self.subTest(key=key):
                self.assertFalse(url.startswith("/"), f"{url} 必须相对 surface dir")
                self.assertTrue((self.edit.parent / url.lstrip("/")).is_file(),
                                f"{url} 在 serve root（公共根）下不存在")
        self.assertIn('await review.asset(SRC[key])', text)

    def test_the_page_is_served_and_really_grows_content(self):
        """**验证第 12 条**：不只看宿主 ok —— 断言磁盘上这一页真的带着内容（词/段/时间轴数据）。"""
        text = self.page_text
        self.assertIn("const SEGS = [", text)
        self.assertIn('id="transcript-root"', text)
        self.assertIn("const CUES = ", text)
        # 页面的内联数据规模：这一版是 58 段 / 2694 词那一档，至少得是"有很多"，不是空壳
        self.assertGreater(len(text), 200_000, f"页面才 {len(text)} 字节 —— 内联数据没进去？")

    def test_selections_written_here_are_a_whole_file_overwrite_with_the_old_keys(self):
        """保存在收件层**不需要任何形状翻译**：就是整份覆盖。`dir` 照旧写回去（删掉＝改形状）。"""
        payload = {"words": [{"src": "x", "start": 1.0, "end": 1.4}],
                   "pauses": [], "restore": [], "fixes": [], "dir": f"/{self.real.name}/edit"}
        request = urllib.request.Request(
            f"{self.base}/__review/write", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read())["ok"])
        saved = json.loads((self.edit / "selections.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, payload, "整份覆盖、字段一个不多一个不少")
        self.assertEqual(sorted(saved), ["dir", "fixes", "pauses", "restore", "words"])


class EdlPageContractCase(unittest.TestCase):
    """页面的静态契约（不起宿主、不开浏览器）。"""

    @classmethod
    def setUpClass(cls):
        cls.builder_path = HELPERS / "_internal" / "edl_preview_build.py"
        cls.builder_source = cls.builder_path.read_text(encoding="utf-8")
        cls.template_path = VIDEO_CRAFT / "visual" / "assets" / "cut-workbench-template.html"
        cls.html = inline_review_receipts(cls.template_path.read_text(encoding="utf-8"))

    def test_template_is_extracted_and_builder_is_slim(self):
        self.assertTrue(self.template_path.is_file())
        self.assertNotIn('HTML = """', self.builder_source)
        self.assertLess(len(self.builder_source.splitlines()), 350)
        self.assertIn("cut-workbench-template.html", self.builder_source)
        self.assertIn("workbench-tokens.css", self.builder_source)

    def test_the_injection_point_is_a_bare_marker_appearing_exactly_once(self):
        """R3：裸标记独占一行，全页只此一次（塞进 src="" 或 <script> 里都会炸）。"""
        self.assertEqual(self.html.count("{{REVIEW_BRIDGE}}"), 1)
        for line in self.html.splitlines():
            if "{{REVIEW_BRIDGE}}" in line:
                self.assertEqual(line.strip(), "{{REVIEW_BRIDGE}}", "标记必须裸着独占一行")

    def test_the_page_can_always_refresh_itself_plain_html_no_js_needed(self):
        """R11：入口**无条件存在**、不在告警里、而且是纯 HTML 链接（页面自己的 JS 坏了也能用）。"""
        self.assertIn('id="page-reload"', self.html)
        idx = self.html.index('id="page-reload"')
        head = self.html[max(0, idx - 120):idx + 120]
        self.assertIn("<a", head)
        self.assertIn('href=""', head)
        self.assertNotIn("onclick", head)
        self.assertLess(idx, self.html.index('id="staleness"'))

    def test_an_overall_opinion_has_its_own_entry_and_does_not_touch_selections(self):
        """R10 / D2：整体一句**独立存档、不写 selections.json**（写进去会被 apply_selection 静默忽略）。"""
        self.assertIn('id="btn-overall-comment"', self.html)
        self.assertIn('id="ov-text"', self.html)
        self.assertIn('id="ov-send"', self.html)
        start = self.html.index('document.getElementById("ov-send")')
        block = self.html[start:self.html.index("async function connectBridge()", start)]
        self.assertIn('submitCut("整段", text, null)', block)
        self.assertNotIn("review.write(", block, "整体那一条不许写文件")

    def test_rendering_is_not_behind_any_await(self):
        """**渲染必须排在第一个 `await` 之前**（验证第 12/13 条的结构性那一半）。"""
        self.assertLess(self.html.index("const SEGS = __SEGS__;"), self.html.index("ReviewBridge.connect"))
        self.assertLess(self.html.index("const SEGS = __SEGS__;"), self.html.index("connectBridge();"))
        for marker in ("buildTranscriptDOM();", "syncPlaybackUI();"):
            self.assertLess(self.html.index(marker), self.html.index("ReviewBridge.connect"),
                            f"{marker} 必须在接线之前")
        before = self.html[:self.html.index("async function connectBridge()")]
        top_level = [line for line in before.splitlines() if line.startswith("await ")]
        self.assertEqual(top_level, [], "渲染前面不许有 top-level await —— 那会把整页挂在握手上")

    def test_no_top_level_storage_reads(self):
        """不透明源陷阱：顶层读 localStorage/sessionStorage 会**整页静默死**。"""
        self.assertNotIn("localStorage", self.html)
        self.assertNotIn("sessionStorage", self.html)

    def test_saving_goes_through_the_bridge_not_a_hardcoded_endpoint(self):
        self.assertIn("review.write(payload)", self.html)
        self.assertNotIn('fetch("/api/save"', self.html)
        self.assertIn("helpers/stage_cut.py apply", self.html, "门铃那句要说清下一步跑什么")
        self.assertIn('id="btn-apply-cut"', self.html)
        self.assertIn('id="save-state"', self.html)
        self.assertIn("woke === false", self.html)
        self.assertIn("已保存，尚未通知", self.html)

    def test_workbench_tokens_brand_mark_radii_and_type_scale(self):
        self.assertIn("/*__WORKBENCH_TOKENS__*/", self.html)
        self.assertNotIn("--wb-canvas: #FFFFFF", self.html, "不应在模板里重复定义全局令牌")
        self.assertIn('aria-label="Video Craft"', self.html)
        self.assertIn('viewBox="0 0 24 24"', self.html)
        self.assertIn("M2.5 8H8.5V12H2.5Z", self.html)
        self.assertIn("data:image/svg+xml,", self.html)
        self.assertIn("prefers-color-scheme:dark", self.html)
        self.assertIn("#E24B2B", self.html)
        style_block = self.html[self.html.index("<style>"):self.html.index("</style>")]
        self.assertNotIn("--wb-topbar-h:", style_block, "不得覆盖 workbench-tokens.css 的 --wb-topbar-h: 48px")
        self.assertNotIn("::-webkit-scrollbar-thumb", style_block, "不得覆盖 workbench-tokens.css 的滚动条样式")
        for private_alias in ("--wb-r-panel", "--wb-r-card", "--wb-r-ctrl"):
            self.assertNotIn(private_alias, style_block)
        for tok in ("var(--wb-radius-lg)", "var(--wb-radius-md)", "var(--wb-radius-sm)",
                    "--type-mono: 11px", "--type-meta: 12px", "--type-ui: 13px",
                    "--type-title: 14px", "--type-content: 16px"):
            self.assertIn(tok, style_block)
        self.assertEqual(re.findall(r"border-radius:\s*(?:999px|5px|2px|4px)\b", style_block), [])
        font_sizes = re.findall(r"font-size:\s*([\d.]+)px", style_block)
        for sz in font_sizes:
            self.assertGreaterEqual(float(sz), 11.0, f"禁止 <11px 字号: {sz}px")
            self.assertNotIn(".5", sz, f"禁止 .5px 碎字号: {sz}px")
        self.assertNotIn("body.ds-dark-theme", style_block)
        self.assertIn("body[data-ds-dark-theme]", style_block)

        # Lightweight hygiene: zero engineering terms exposed in visible UI markup/text
        visible_html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", self.html, flags=re.S | re.I)
        visible_html = re.sub(r"<!--.*?-->", "", visible_html, flags=re.S)
        for term in (
            "HyperFrames", "storyboard", "recompose", "Remotion", "VIDEO CRAFT",
            "审阅桥", "审阅宿主", "宿主", "快照", "工程态", "成片态", "Agent",
        ):
            self.assertNotIn(term, visible_html, f"可见模板 HTML 出现工程术语: {term}")

    def test_stage_badge_and_ime_guard(self):
        self.assertIn('id="wb-stage-badge"', self.html)
        self.assertIn("逐字剪辑", self.html)
        self.assertNotIn('id="link-visual-review"', self.html)
        self.assertNotIn("wb-mode-switch", self.html)
        self.assertIn("isComposing", self.html)
        self.assertIn("keyCode === 229", self.html)


# 2026-10-16 由 opt-in 改为 opt-out：这几条是唯一能抓「审阅页面写读键域不一致」
# 这类缺陷的用例，默认跳过等于让它们永远不跑（作者丢过一次画布改字就是撞在这条
# 未执行路径上）。装不上 playwright 时下面那条 skipUnless 仍会跳过。
@unittest.skipIf(os.environ.get("VIDEO_CRAFT_BROWSER_TESTS") == "0",
                    "set VIDEO_CRAFT_BROWSER_TESTS=0 to skip the browser cases")
@unittest.skipUnless(have_playwright(), "needs playwright")
class EdlBrowserCase(unittest.TestCase):
    """浏览器：DOM 真的画出来 / 反面对照 / 保存 / 整体意见（真项目副本上跑）。"""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        found = biggest_real_project()
        if found is None:
            raise unittest.SkipTest("找不到带 edl.json 的真项目")
        cls.tmp = Path(tempfile.mkdtemp(prefix="edl-review-browser-")).resolve()
        cls.edit = make_work_copy(found[0], cls.tmp)
        subprocess.run([sys.executable, str(HELPERS / "_internal" / "edl_preview_build.py"), str(cls.edit)],
                       capture_output=True, text=True, check=True)
        cls.info = edl_review_surface.open_review(cls.edit, open_browser=False)
        # **整类共用一个浏览器**：原来每个用例各起一次（4 次），而这个 fixture 还压着一个
        # 2 GB 的硬链接项目 + 一个真宿主 —— 连着起浏览器时偶发过一次 ERROR（全量跑一次、
        # 单独跑与连跑两次都过）。启动次数降到 1 是从结构上收掉这类抖动，不是靠重试。
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        # 失败也要收干净：原来失败路径不关浏览器 → Chromium 残留 → 后面的启动更容易抖。
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            review_host.stop_host(cls.info)
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def open_page(self, stub_bridge=None):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        if stub_bridge is not None:
            page.route("**/__review/bridge.js", lambda route: route.fulfill(
                status=200, content_type="text/javascript", body=stub_bridge))
        page.goto(self.info["url"], wait_until="load")
        page.wait_for_selector(WORDS, timeout=20000)
        return page

    def test_the_page_really_renders_the_words_and_the_timeline(self):
        """**验证第 12 条**：DOM 断言 —— 逐字面板里真的长出了几千个词、时间轴有刻度。"""
        page = self.open_page()
        words = page.locator(WORDS).count()
        self.assertGreater(words, 500, f"逐字面板只画出 {words} 个词 —— 会不会是空壳？")
        self.assertGreater(page.locator("#slim-scrub .scrub-seg").count(), 0, "分段进度条没画出来")
        self.assertTrue(page.locator("#btn-apply-cut").is_visible())
        self.assertTrue(page.locator("#page-reload").is_visible(), "R11：刷新入口必须一直可见")
        self.assertTrue(page.locator("#btn-overall-comment").is_visible(), "R10：整体意见入口必须一直可见")
        self.assertIn("已连接", page.inner_text("#net"))

    def test_the_page_still_renders_when_the_handshake_never_returns(self):
        """**验证第 13 条（反面对照）**：`connect()` 换成**永不返回** → 页面仍须完整画出来。"""
        stub = "window.ReviewBridge = { connect: () => new Promise(() => {}), };"
        page = self.open_page(stub_bridge=stub)
        words = page.locator(WORDS).count()
        self.assertGreater(words, 500, f"握手永不返回时只剩 {words} 个词 —— 渲染被挂在握手上了")
        self.assertIn("连接中", page.inner_text("#net"), "连接状态就该停在「连接中」那一档")

    def test_drag_select_then_save_writes_the_file_and_rings_the_bell(self):
        """真交互：拖选一个词 → 应用剪辑 → `selections.json` 整份覆盖 + wake 落日志。"""
        page = self.open_page()
        first = page.locator(WORDS).nth(20)
        third = page.locator(WORDS).nth(23)
        first.scroll_into_view_if_needed()
        third.scroll_into_view_if_needed()
        box1, box2 = first.bounding_box(), third.bounding_box()
        self.assertIsNotNone(box1)
        page.mouse.move(box1["x"] + box1["width"] / 2, box1["y"] + box1["height"] / 2)
        page.mouse.down()
        page.mouse.move(box2["x"] + box2["width"] / 2, box2["y"] + box2["height"] / 2, steps=6)
        page.mouse.up()
        page.wait_for_function(
            "() => document.querySelectorAll('#transcript-root .tok.word.deleted').length > 0", timeout=8000)
        page.click("#btn-apply-cut")
        page.wait_for_function(
            "() => !document.getElementById('save-state').hidden && /已保存/.test(document.getElementById('save-state').textContent)", timeout=15000)
        saved = json.loads((self.edit / "selections.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved), ["dir", "fixes", "pauses", "restore", "words"])
        self.assertTrue(saved["words"], "拖选之后 words 不该是空的")
        entry = json.loads((self.edit / "edl_review_surface.json").read_text(encoding="utf-8"))["entry"]
        expected = "/" + Path(entry).parent.as_posix()
        self.assertEqual(saved["dir"], expected)
        self.assertEqual(expected, "/edit")
        self.assertEqual(set(saved["words"][0]), {"src", "start", "end"})
        wake_log = self.edit / review_host.WAKE_LOG_NAME
        self.assertTrue(wake_log.is_file(), "保存之后应当敲一下门铃")
        self.assertIn("stage_cut.py apply", wake_log.read_text(encoding="utf-8"))

    def test_an_overall_opinion_goes_to_the_conversation_and_leaves_the_file_alone(self):
        """R10 / D2 的另一条通道：整体一句 → wake 里有它，`selections.json` **一个字节不变**。"""
        target = self.edit / "selections.json"
        before = target.read_bytes() if target.is_file() else None
        page = self.open_page()
        page.click("#btn-overall-comment")
        page.fill("#ov-text", "整段节奏偏慢，这一版剪点我想重挑")
        page.click("#ov-send")
        page.wait_for_function(
            "() => /已保存，尚未通知/.test(document.getElementById('ov-state').textContent)", timeout=15000)
        after = target.read_bytes() if target.is_file() else None
        self.assertEqual(before, after, "整体意见**不许**动 selections.json")
        wake_log = (self.edit / review_host.WAKE_LOG_NAME).read_text(encoding="utf-8")
        self.assertIn("整段节奏偏慢", wake_log)
        self.assertIn("整段", wake_log)


@unittest.skipIf(os.environ.get("VIDEO_CRAFT_BROWSER_TESTS") == "0",
                 "set VIDEO_CRAFT_BROWSER_TESTS=0 to skip the browser cases")
@unittest.skipUnless(have_playwright(), "needs playwright")
class EdlMinimalUiAndDragCase(unittest.TestCase):
    """合成多段可滚动逐字稿 + Playwright：Bento Studio 交互、D2/D3、IME、多视口明暗与 impeccable 校验。"""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = Path(tempfile.mkdtemp(prefix="edl-review-minimal-")).resolve()
        cls.edit = cls.tmp / "edit"
        (cls.edit / "transcripts").mkdir(parents=True)
        mp4 = cls.tmp / "a.mp4"
        ff = shutil.which("ffmpeg")
        if ff:
            subprocess.run(
                [ff, "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=0.5:r=25",
                 "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-shortest",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(mp4)],
                capture_output=True, check=True,
            )
        else:
            mp4.write_bytes(b"\x00" * 1024)

        ranges = []
        words = []
        for si in range(25):
            base_t = si * 7.0
            ranges.append({
                "source": "a",
                "start": round(base_t, 3),
                "end": round(base_t + 6.5, 3),
                "beat": f"段落{si + 1}",
                "quote": f"第{si + 1}段开场陈述",
                "reason": "保留",
            })
            cur_t = base_t + 0.1
            for wi in range(14):
                w_start = round(cur_t, 3)
                w_end = round(cur_t + 0.28, 3)
                words.append({"text": f"词{si}_{wi}", "start": w_start, "end": w_end})
                # Insert a 0.35s gap mid-segment so continuous drag bridges gaps as well as line wraps
                cur_t = w_end + (0.35 if wi == 6 else 0.05)

        (cls.edit / "edl.json").write_text(
            json.dumps({"sources": {"a": "../a.mp4"}, "ranges": ranges}, ensure_ascii=False),
            encoding="utf-8",
        )
        (cls.edit / "transcripts" / "a.json").write_text(
            json.dumps({"words": words}, ensure_ascii=False),
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, str(HELPERS / "_internal" / "edl_preview_build.py"), str(cls.edit)],
            capture_output=True, text=True, check=True,
        )
        cls.info = edl_review_surface.open_review(cls.edit, open_browser=False)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            review_host.stop_host(cls.info)
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def open_page(self, width=1280, height=720, color_scheme="light", stub_bridge=None):
        context = self.browser.new_context(
            viewport={"width": width, "height": height},
            color_scheme=color_scheme,
        )
        self.addCleanup(context.close)
        page = context.new_page()
        console_errors = []
        page_errors = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        if stub_bridge is not None:
            page.route("**/__review/bridge.js", lambda route: route.fulfill(
                status=200, content_type="text/javascript", body=stub_bridge))
        page.goto(self.info["url"], wait_until="load")
        page.wait_for_selector(WORDS, timeout=20000)
        page._test_console_errors = console_errors
        page._test_page_errors = page_errors
        return page

    def test_zero_engineering_jargon_brand_mark_and_default_collapsed_drawer(self):
        page = self.open_page()
        for dead_sel in ("#hint", "#w-hint", "#info", ".timeline-head", "canvas"):
            self.assertEqual(page.locator(dead_sel).count(), 0, f"应已移除冗余或假波形元素 {dead_sel}")
        visible = page.inner_text("body")
        forbidden = [
            "edl.json", "selections.json", "helpers/", "token", "Beat",
            "审阅宿主", "快照", "粗剪审阅工作台", "源素材区间", "按住拖开", "单击词",
        ]
        for term in forbidden:
            self.assertNotIn(term, visible, f"可见 UI 不得出现工程术语/解释废话: {term}")
        assert_workbench_brand(self, page, "逐字剪辑")
        self.assertTrue(page.locator("#btn-apply-cut").is_visible())
        self.assertTrue(page.locator("#btn-overall-comment").is_visible())
        self.assertTrue(page.locator("#bento-deleted").is_hidden(), "已剪清单默认收起")
        page.click("#btn-toggle-deleted")
        self.assertTrue(page.locator("#bento-deleted").is_visible(), "点击图标后展开已剪清单侧滑抽屉")
        self.assertEqual(page._test_console_errors, [])
        self.assertEqual(page._test_page_errors, [])

    def test_handshake_never_returning_still_renders_bento_transcript(self):
        stub = "window.ReviewBridge = { connect: () => new Promise(() => {}), };"
        page = self.open_page(stub_bridge=stub)
        self.assertGreater(page.locator(WORDS).count(), 100)
        self.assertIn("连接中", page.inner_text("#net"))

    def test_continuous_drag_to_cut_and_drag_to_restore_across_gaps_and_viewport(self):
        page = self.open_page()
        b1 = page.locator("#w2").bounding_box()
        b2 = page.locator("#w32").bounding_box()
        self.assertIsNotNone(b1)
        self.assertIsNotNone(b2)
        self.assertGreater(b2["y"], b1["y"] + 40, "起止词应跨过多行")

        # Drag to cut
        page.mouse.move(b1["x"] + b1["width"] / 2, b1["y"] + b1["height"] / 2)
        page.mouse.down()
        page.mouse.move(-20, b1["y"] + 24, steps=4)
        page.mouse.move(1400, b2["y"] + b2["height"] / 2, steps=4)
        page.mouse.move(b2["x"] + b2["width"] / 2, b2["y"] + b2["height"] / 2, steps=4)
        page.mouse.up()
        page.mouse.move(-30, -30)

        del_gs = page.evaluate(
            "() => [...document.querySelectorAll('#transcript-root .tok.word.deleted')].map(el => +el.dataset.g)"
        )
        self.assertEqual(del_gs, list(range(2, 33)))
        self.assertTrue(page.locator("#wb-toast.show").is_visible(), "标删后应弹出 5 秒撤销浮条")

        # Drag across deleted words to restore
        b_lo = page.locator("#w4").bounding_box()
        b_hi = page.locator("#w10").bounding_box()
        page.mouse.move(b_lo["x"] + b_lo["width"] / 2, b_lo["y"] + b_lo["height"] / 2)
        page.mouse.down()
        page.mouse.move(b_hi["x"] + b_hi["width"] / 2, b_hi["y"] + b_hi["height"] / 2, steps=4)
        page.mouse.up()
        del_after_restore = page.evaluate(
            "() => [...document.querySelectorAll('#transcript-root .tok.word.deleted')].map(el => +el.dataset.g)"
        )
        for g in range(4, 11):
            self.assertNotIn(g, del_after_restore)

        # Undo via toast button restores them back to deleted
        page.click("#toast-undo")
        del_after_undo = page.evaluate(
            "() => [...document.querySelectorAll('#transcript-root .tok.word.deleted')].map(el => +el.dataset.g)"
        )
        self.assertEqual(del_after_undo, list(range(2, 33)))

    def test_shift_click_selects_continuous_range(self):
        page = self.open_page()
        page.locator("#w4").click()
        page.locator("#w12").click(modifiers=["Shift"])
        del_gs = page.evaluate(
            "() => [...document.querySelectorAll('#transcript-root .tok.word.deleted')].map(el => +el.dataset.g)"
        )
        self.assertEqual(del_gs, list(range(4, 13)))

    def test_drag_near_bottom_edge_auto_scrolls_and_extends_selection(self):
        page = self.open_page()
        metrics = page.evaluate("""() => {
            const r = document.getElementById('transcript-scroll');
            const wr = r.getBoundingClientRect();
            let bottomVis = -1;
            for (const el of r.querySelectorAll('.tok.word')) {
                const er = el.getBoundingClientRect();
                if (er.top >= wr.top && er.bottom <= wr.bottom) {
                    bottomVis = Math.max(bottomVis, +el.dataset.g);
                }
            }
            return {
                sh: r.scrollHeight, ch: r.clientHeight, st: r.scrollTop,
                left: wr.left, right: wr.right, top: wr.top, bottom: wr.bottom,
                bottomVis
            };
        }""")
        self.assertGreater(metrics["sh"], metrics["ch"] + 200, "#transcript-scroll 必须出现纵向溢出才可测边缘滚动")
        self.assertEqual(metrics["st"], 0)
        b_start = page.locator("#w3").bounding_box()
        self.assertIsNotNone(b_start)

        page.mouse.move(b_start["x"] + b_start["width"] / 2, b_start["y"] + b_start["height"] / 2)
        page.mouse.down()
        edge_x = metrics["left"] + 120
        edge_y = metrics["bottom"] - 14
        page.mouse.move(edge_x, edge_y, steps=8)
        for step in range(10):
            time.sleep(0.05)
            page.mouse.move(edge_x + (step % 2), edge_y)
        page.mouse.up()

        after = page.evaluate("""() => {
            const r = document.getElementById('transcript-scroll');
            const delGs = [...r.querySelectorAll('.tok.word.deleted')].map(el => +el.dataset.g);
            return { st: r.scrollTop, delGs };
        }""")
        self.assertGreater(after["st"], 40, f"停留在底部边缘区未触发自动滚动: scrollTop={after['st']}")
        self.assertTrue(after["delGs"], "自动滚动松手后未保留选区")
        self.assertGreater(
            max(after["delGs"]), metrics["bottomVis"],
            f"自动滚动后选区未向下扩展超出初始可视末尾词 {metrics['bottomVis']}: got max={max(after['delGs'])}",
        )

    def test_pause_popovers_typo_fix_ime_guard_filters_and_orientation(self):
        page = self.open_page()
        # Individual pause pill adjust
        page.locator(".pause-pill").first.click()
        self.assertTrue(page.locator("#pause-pop").is_visible())
        page.locator("#pause-chips [data-val='0.2']").click()
        self.assertTrue(page.locator(".pause-pill.trimmed").first.is_visible())

        # Batch pause popover
        page.click("#btn-batch-pause")
        self.assertTrue(page.locator("#batch-pause-pop").is_visible())
        page.locator("#batch-pause-chips [data-batch-pause='0.2']").click()

        # Typo fix with IME guard: Enter while isComposing=true must NOT commit/close
        page.click("#btn-fix-mode")
        page.click("#w0")
        self.assertTrue(page.locator("#fix-pop").is_visible())
        page.fill("#fix-input", "改后词")
        composing_handled = page.evaluate("""() => {
            const inp = document.getElementById('fix-input');
            const ev = new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true });
            inp.dispatchEvent(ev);
            return !document.getElementById('fix-pop').hidden;
        }""")
        self.assertTrue(composing_handled, "IME 组合态 Enter 不得误提交改字浮层")
        page.press("#fix-input", "Enter")
        self.assertTrue(page.locator("#fix-pop").is_hidden())
        self.assertEqual(page.inner_text("#w0"), "改后词")
        self.assertTrue(page.locator("#w0.fixed").count() == 1)

        # Filter pills
        page.click("#btn-fix-mode")  # exit fix mode before click/shift+click
        page.locator("#w1").click()
        page.locator("#w3").click(modifiers=["Shift"])
        page.click(".seg-pill[data-filter='kept']")
        self.assertGreater(page.locator("#transcript-root .tok.word.hidden-by-filter").count(), 0)
        page.click(".seg-pill[data-filter='all']")

        # 16:9 -> 9:16 orientation + speed popover
        self.assertEqual(page.inner_text("#monitor-ratio-pill"), "16:9")
        page.click("#btn-orientation")
        self.assertEqual(page.inner_text("#monitor-ratio-pill"), "9:16")
        page.click("#btn-speed")
        self.assertTrue(page.locator("#speed-menu").is_visible())
        opts = page.locator("#speed-menu .wb-speed-opt").all_inner_texts()
        self.assertEqual(opts, ["0.8x", "1x", "1.25x", "1.5x", "2x"])
        page.locator("#speed-menu .wb-speed-opt", has_text="1.5x").click()
        self.assertEqual(page.inner_text("#btn-speed"), "1.5x")

    def test_open_overall_popover_stays_clickable_when_window_narrows(self):
        page = self.open_page(width=1500, stub_bridge="""
          window.ReviewBridge = {connect: async () => ({
            asset: async rel => rel, draft: async () => ({ok:true}),
            writeSnapshot: async () => ({ok:true}),
            wake: async ({submissionId}) => ({submissionId,state:"completed"})
          })};
        """)
        page.click("#btn-overall-comment")
        page.fill("#ov-text", "节奏放慢")
        page.set_viewport_size({"width": 809, "height": 720})
        page.wait_for_function("() => document.querySelector('#ov-send').getBoundingClientRect().right <= innerWidth", timeout=2000)
        page.click("#ov-send", timeout=2000)
        page.wait_for_function("() => document.querySelector('#ov-state').textContent === '已完成'", timeout=2000)

    def test_open_overall_popover_tracks_only_latest_receipt(self):
        page = self.open_page(stub_bridge="""
          window.answers = {};
          window.ids = [];
          window.ReviewBridge = {connect: async () => ({
            asset: async rel => rel,
            draft: async () => ({ok:true}),
            writeSnapshot: async () => ({ok:true}),
            wake: async ({submissionId}) => {
              ids.push(submissionId);
              return {submissionId, state:"accepted-unverified"};
            },
            receipt: async submissionId => ({submissionId, state:answers[submissionId] || "accepted-unverified"})
          })};
        """)
        page.click("#btn-overall-comment")
        for note in ["第一条", "第二条"]:
            page.fill("#ov-text", note)
            page.click("#ov-send")
            page.wait_for_function("() => !document.querySelector('#ov-text').value", timeout=3000)
        first, second = page.evaluate("ids")
        for batch, state, expected in [(first, "failed", "等待确认"), (second, "completed", "已完成")]:
            page.evaluate("([id, state]) => answers[id] = state", [batch, state])
            page.locator(f'[data-batch-id="{batch}"] button').evaluate("b => b.click()")
            self.assertTrue(page.is_visible("#overall-pop"))
            self.assertEqual(page.inner_text("#ov-state"), expected)

    def test_bound_overall_snapshot_reaches_one_waiter_without_touching_selections(self):
        # Use a synthetic origin with no desktop transport. Only the local waiter receives it.
        home = self.tmp / "bound"
        edit = home / "edit"
        shutil.copytree(self.edit, edit)
        shutil.copyfile(self.tmp / "a.mp4", home / "a.mp4")
        surface = edl_review_surface.write_surface(edit)
        selections = edit / "selections.json"
        selections.write_bytes(b'{"words":[]}\n')
        env = dict(os.environ, HOME=str(home), CODEX_THREAD_ID="", ANTIGRAVITY_LS_ADDRESS="",
                   ANTIGRAVITY_CONVERSATION_ID="a0000000-0000-0000-0000-000000000001")
        cli = [review_host.node_binary(), str(resolve_module("planners-review-core") / "scripts/review-host.mjs")]
        def command(*args):
            return json.loads(subprocess.check_output([*cli, *args], env=env))
        host = command("open", str(surface), "--no-open", "--bind-origin")
        self.addCleanup(review_host.stop_host, host)
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.goto(host["url"])
        page.wait_for_selector(WORDS)
        with subprocess.Popen([*cli, "wait", str(surface), "--timeout", "9000", "--fallback", "100"],
                              stdout=subprocess.PIPE, env=env) as waiter:
            page.wait_for_function("async () => (await (await fetch('/__review/capabilities')).json()).waiter_online",
                                   timeout=5000)
            page.click("#btn-overall-comment")
            page.fill("#ov-text", "整段稍慢")
            page.click("#ov-send")
            event = json.loads(waiter.communicate(timeout=12)[0])
        self.assertEqual(event["event"], "wake")
        snapshot = json.loads(Path(event["feedback_path"]).read_text())
        self.assertEqual(snapshot["text"], "整段稍慢")
        self.assertEqual(selections.read_bytes(), b'{"words":[]}\n')
        request = event["wake"]["requestId"]
        self.assertTrue(command("receipt", request, "--result", "processing")["claimed"])
        self.assertFalse(command("receipt", request, "--result", "processing")["claimed"])
        command("receipt", request, "--result", "completed")
        page.reload()
        page.wait_for_function("id => document.querySelector('[data-batch-id=' + id + ']')?.textContent === '已完成'",
                               arg=snapshot["batchId"], timeout=6000)

    def test_d2_apply_cut_and_overall_comment_separation(self):
        (self.edit / "cut-review-draft.json").unlink(missing_ok=True)
        sel_file = self.edit / "selections.json"
        wake_log = self.edit / review_host.WAKE_LOG_NAME
        if sel_file.exists():
            sel_file.unlink()
        if wake_log.exists():
            wake_log.unlink()

        page = self.open_page()
        page.locator("#w1").click()
        page.locator("#w3").click(modifiers=["Shift"])
        page.click("#btn-apply-cut")
        page.wait_for_function(
            "() => !document.getElementById('save-state').hidden && /已保存，尚未通知/.test(document.getElementById('save-state').textContent)",
            timeout=15000,
        )
        self.assertTrue(sel_file.is_file())
        saved = json.loads(sel_file.read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved), ["dir", "fixes", "pauses", "restore", "words"])
        self.assertEqual(len(saved["words"]), 3)
        self.assertIn("stage_cut.py apply", wake_log.read_text(encoding="utf-8"))

        before_bytes = sel_file.read_bytes()
        page.click("#btn-overall-comment")
        self.assertTrue(page.locator("#overall-pop").is_visible())
        page.fill("#ov-text", "整体语速再紧凑一点")
        page.click("#ov-send")
        page.wait_for_function(
            "() => /已保存，尚未通知/.test(document.getElementById('ov-state').textContent)", timeout=15000
        )
        self.assertIn("已保存，尚未通知", page.inner_text("#ov-state"))
        self.assertEqual(before_bytes, sel_file.read_bytes(), "整体意见不许污染 selections.json")
        self.assertIn("整体语速再紧凑一点", wake_log.read_text(encoding="utf-8"))
        events = [json.loads(line) for line in wake_log.read_text().splitlines()]
        wakes = [e for e in events if e["kind"] == "wake"]
        self.assertEqual([w["unit"] for w in wakes], ["剪接", "整段"])
        ids = [w["submission_id"] for w in wakes]
        self.assertTrue(all(ids))
        self.assertNotEqual(*ids)
        snapshots = list((self.edit / ".review-snapshots").glob("*.json"))
        self.assertEqual(len(snapshots), 1)
        snapshot = json.loads(snapshots[0].read_text())
        self.assertEqual(snapshot["batchId"], ids[1])
        self.assertEqual(snapshot["text"], "整体语速再紧凑一点")
        self.assertNotIn("approval", snapshot)
        self.assertEqual([e["submission_id"] for e in events if e["kind"] == "write" and e["submission_id"]], ids[:1])
        self.assertIn(page.locator('meta[name="video-craft-edl-sha256"]').get_attribute("content"), wakes[0]["text"])
        page.reload()
        page.wait_for_function("() => document.querySelectorAll('#cut-receipts [data-batch-id]').length === 2")

    def test_changed_selection_after_failed_write_survives_autosave_and_reload(self):
        page = self.open_page(stub_bridge="""
          window.ReviewBridge = {connect: async () => ({
            asset: async rel => rel,
            draftRead: async () => ({draft:JSON.parse(sessionStorage.draft || "{}")}),
            draft: async body => { sessionStorage.draft=JSON.stringify(body); return {ok:true}; },
            write: async (body, options) => {
              if (!options) sessionStorage.auto=JSON.stringify(body);
              else if (!sessionStorage.first) {
                sessionStorage.first=options.submissionId;
                throw Error("failed");
              } else window.sent={body,id:options.submissionId};
              return {ok:true};
            },
            wake: async ({submissionId}) => ({submissionId,state:"queued"})
          })};
        """)
        page.click("#w1")
        page.click("#w2", modifiers=["Shift"])
        page.click("#btn-apply-cut")
        page.wait_for_function("() => !!sessionStorage.first")
        page.click("#w4")
        page.click("#w5", modifiers=["Shift"])
        page.wait_for_function("() => JSON.parse(sessionStorage.auto || '{}').words?.length === 4", timeout=3000)
        page.reload()
        page.click("#btn-apply-cut")
        page.wait_for_function("() => !!window.sent", timeout=3000)
        self.assertNotEqual(page.evaluate("sent.id"), page.evaluate("sessionStorage.first"))
        self.assertEqual(page.evaluate("sent.body"), page.evaluate("JSON.parse(sessionStorage.auto)"))

    def test_saved_cut_after_reload_can_notify_without_rewriting(self):
        page = self.open_page(stub_bridge="""
          window.ReviewBridge = {connect: async () => ({
            asset: async rel => rel,
            draftRead: async () => ({draft:JSON.parse(sessionStorage.draft || "{}")}),
            draft: async body => { sessionStorage.draft=JSON.stringify(body); return {ok:true}; },
            write: async (_, {submissionId}) => {
              sessionStorage.writes=JSON.stringify([...JSON.parse(sessionStorage.writes || "[]"),submissionId]);
              return {ok:true};
            },
            wake: async notice => {
              if (!sessionStorage.interrupted) {
                sessionStorage.interrupted=JSON.stringify(notice);
                return new Promise(()=>{});
              }
              window.replayed=notice;
              return {submissionId:notice.submissionId,state:"completed"};
            },
            receipt: async submissionId => ({submissionId,state:"saved"}),
            retry: async submissionId => { window.retried=submissionId; return {submissionId,state:"completed"}; }
          })};
        """)
        page.click("#btn-overall-comment")
        page.fill("#ov-text", "保留开头，删掉第二句")
        page.keyboard.press("Escape")
        page.click("#btn-apply-cut")
        page.wait_for_function("() => !!sessionStorage.interrupted", timeout=3000)
        page.reload()
        row = page.locator("#cut-receipts [data-batch-id]")
        row.get_by_text("重试通知").evaluate("b => b.click()", timeout=3000)
        original = page.evaluate("JSON.parse(sessionStorage.interrupted)")
        self.assertIn("保留开头，删掉第二句", original["text"])
        self.assertIn(page.locator('meta[name="video-craft-edl-sha256"]').get_attribute("content"), original["text"])
        self.assertEqual(page.evaluate("window.replayed"), original)
        self.assertEqual(page.evaluate("JSON.parse(sessionStorage.writes)"), [original["submissionId"]])
        self.assertIn("已完成", row.text_content())

    def test_lost_cut_save_reuses_batch_then_only_retries_confirmed_undelivered(self):
        page = self.open_page()
        ids = []
        def lose_first_response(route):
            sid = route.request.headers.get("x-review-submission-id")
            if not sid:
                route.continue_()
                return
            ids.append(sid)
            response = route.fetch()
            self.assertTrue(response.ok)
            if len(ids) == 1:
                route.abort()
            else:
                route.fulfill(response=response)
        page.locator("#w1").click()
        page.locator("#w3").click(modifiers=["Shift"])
        page.route("**/__review/write", lose_first_response)
        page.click("#btn-apply-cut")
        page.wait_for_function("() => document.querySelector('#save-state').textContent.includes('保存失败')", timeout=5000)
        bridge = """const connect = ReviewBridge.connect;
        ReviewBridge.connect = async (...args) => {
          const r = await connect(...args);
          window.retries = []; window.wakes = [];
          r.wake = async ({submissionId}) => { wakes.push(submissionId); throw Error("lost"); };
          r.receipt = async submissionId => ({submissionId,state:window.statusReply || "unknown"});
          r.retry = async submissionId => { retries.push(submissionId); return {submissionId,state:"completed"}; };
          return r;
        };"""
        def patch_bridge(route):
            response = route.fetch()
            route.fulfill(response=response, body=response.text() + "\n" + bridge)
        page.route("**/__review/bridge.js", patch_bridge)
        page.reload()
        page.wait_for_function("() => !!window.wakes")
        page.click("#btn-apply-cut")
        page.wait_for_function("() => window.wakes.length === 1", timeout=5000)
        self.assertEqual(ids, [ids[0], ids[0]])
        self.assertTrue(json.loads((self.edit / "selections.json").read_text())["words"])
        row = page.locator(f'[data-batch-id="{ids[0]}"]')
        row.get_by_text("检查状态").evaluate("b => b.click()")
        self.assertEqual(page.evaluate("retries"), [])
        page.evaluate("window.statusReply='undelivered'")
        row.get_by_text("检查状态").evaluate("b => b.click()")
        row.get_by_text("重试通知").evaluate("b => b.click()")
        self.assertEqual(page.evaluate("retries"), [ids[0]])
        self.assertEqual(page.evaluate("wakes"), [ids[0]])
        self.assertIn("已完成", row.text_content())
        self.assertEqual(len(ids), 2)

    def test_topbar_stage_badge_without_cross_mode_switcher(self):
        page = self.open_page()
        badge = page.locator("#wb-stage-badge")
        self.assertEqual(badge.inner_text().strip(), "逐字剪辑")
        self.assertEqual(page.locator("#link-visual-review").count(), 0)
        self.assertEqual(page.locator(".wb-mode-switch").count(), 0)

        # Inside an <iframe> (e.g. DSH embed), stage badge renders cleanly with zero switcher links
        host_page = self.browser.new_page()
        self.addCleanup(host_page.close)
        base_url = f"http://127.0.0.1:{self.info['port']}"
        entry = json.loads((self.edit / "edl_review_surface.json").read_text(encoding="utf-8"))["entry"]
        host_page.goto(f"{base_url}/{urllib.parse.quote(entry)}", wait_until="domcontentloaded")
        host_page.set_content(
            f'<iframe id="dsh-frame" src="{base_url}/{urllib.parse.quote(entry)}" style="width:1200px;height:800px"></iframe>'
        )
        frame = host_page.frame_locator("#dsh-frame")
        frame.locator("#wb-stage-badge").wait_for(timeout=10000)
        self.assertEqual(frame.locator("#wb-stage-badge").inner_text().strip(), "逐字剪辑")
        self.assertEqual(frame.locator("#link-visual-review").count(), 0)

    def test_multi_viewport_light_and_dark_no_overflow_or_clipped_popovers(self):
        viewports = [(1440, 900), (1100, 760), (720, 860)]
        for w, h in viewports:
            for scheme in ("light", "dark"):
                with self.subTest(viewport=f"{w}x{h}", scheme=scheme):
                    page = self.open_page(width=w, height=h, color_scheme=scheme)
                    if scheme == "dark":
                        # Also verify DSH host dark class/attr response
                        bg_dark = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
                        self.assertNotEqual(bg_dark, "rgb(255, 255, 255)")
                    overflow = page.evaluate(
                        "() => document.documentElement.scrollWidth > window.innerWidth"
                    )
                    self.assertFalse(overflow, f"视口 {w}x{h} ({scheme}) 存在水平溢出")

                    # Check popovers stay inside viewport bounds
                    for trigger, pop_sel in (
                        ("#btn-speed", "#speed-menu"),
                        ("#btn-batch-pause", "#batch-pause-pop"),
                        ("#btn-overall-comment", "#overall-pop"),
                    ):
                        page.click(trigger)
                        box = page.locator(pop_sel).bounding_box()
                        self.assertIsNotNone(box, f"{pop_sel} 未打开")
                        self.assertGreaterEqual(box["x"], 0, f"{pop_sel} 左边裁切")
                        self.assertGreaterEqual(box["y"], 0, f"{pop_sel} 顶边裁切")
                        self.assertLessEqual(box["x"] + box["width"], w + 1, f"{pop_sel} 右边裁切")
                        self.assertLessEqual(box["y"] + box["height"], h + 1, f"{pop_sel} 底边裁切")
                        page.keyboard.press("Escape")

                    # Verify canonical --wb-topbar-h = 48px and DSH data-ds-dark-theme attribute response
                    topbar_h = page.evaluate(
                        "() => getComputedStyle(document.body).getPropertyValue('--wb-topbar-h').trim()"
                    )
                    self.assertEqual(topbar_h, "48px")
                    if scheme == "light":
                        page.evaluate("() => { document.body.removeAttribute('data-ds-light-theme'); document.body.setAttribute('data-ds-dark-theme', ''); }")
                        page.wait_for_timeout(40)
                        dsh_bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
                        self.assertEqual(dsh_bg, "rgb(20, 20, 22)")

                    self.assertEqual(page._test_console_errors, [])
                    self.assertEqual(page._test_page_errors, [])

    def test_impeccable_detect_zero_findings(self):
        impeccable_bin = shutil.which("impeccable")
        if not impeccable_bin:
            candidate = Path.home() / ".gemini" / "config" / "skills" / "impeccable" / "scripts" / "impeccable"
            if candidate.is_file():
                impeccable_bin = str(candidate)
        if not impeccable_bin:
            self.skipTest("impeccable CLI not installed")
        res = subprocess.run(
            [impeccable_bin, "detect", "--json", str(self.edit / "edl_preview.html")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        findings = json.loads(res.stdout)
        self.assertEqual(findings, [], f"impeccable detect 发现设计问题: {findings}")
