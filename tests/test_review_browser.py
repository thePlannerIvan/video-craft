"""Headless Chromium browser/interface tests for the Bento Studio visual review page."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import struct
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path

HELPERS = Path(__file__).parents[1] / "helpers"
TEMPLATE = Path(__file__).parents[1] / "visual" / "assets" / "review-page-template.html"
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(HELPERS / "_internal"))

import build_review          # noqa: E402
import render_gate           # noqa: E402
import review_inbox          # noqa: E402
import review_surface        # noqa: E402
from lib.planners_modules import resolve_module  # noqa: E402
sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
import review_host           # noqa: E402
if __package__:
    from .workbench_brand import assert_workbench_brand
else:
    from workbench_brand import assert_workbench_brand


TIMELINE = {
    "totalChapters": 2,
    "totalSteps": 3,
    "totalDurationMs": 12000,
    "chapters": [
        {
            "id": "intro",
            "title": "开场",
            "steps": [
                {
                    "id": "intro-001",
                    "step": 1,
                    "caption": "第一屏要说的话",
                    "durationMs": 4000,
                    "startMs": 0,
                    "endMs": 4000,
                    "cueRange": [0, 2],
                    "screenIntent": "标题",
                },
                {
                    "id": "intro-002",
                    "step": 2,
                    "caption": "第二屏要说的话",
                    "durationMs": 4000,
                    "startMs": 4000,
                    "endMs": 8000,
                    "cueRange": [2, 4],
                    "screenIntent": "对比",
                },
            ],
        },
        {
            "id": "body",
            "title": "主体",
            "steps": [
                {
                    "id": "body-001",
                    "step": 1,
                    "caption": "主体屏要说的话",
                    "durationMs": 4000,
                    "startMs": 8000,
                    "endMs": 12000,
                    "cueRange": [4, 6],
                    "screenIntent": "图表",
                }
            ],
        },
    ],
}


def submissions_file(project: Path) -> Path:
    return project / "review" / "review-submissions.json"


def wait_records(path: Path, want: int, timeout: float = 20.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if len(doc.get("records") or []) >= want:
                return len(doc["records"])
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"{path} 没在 {timeout}s 内到 {want} 条")


def have_playwright() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipIf(os.environ.get("VIDEO_CRAFT_BROWSER_TESTS") == "0",
                 "set VIDEO_CRAFT_BROWSER_TESTS=0 to skip local browser/interface smoke")
@unittest.skipUnless(have_playwright(), "needs playwright")
class ReviewBrowserTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="video-craft-browser-")).resolve()
        (self.project / "review").mkdir()
        (self.project / "review" / "index.html").write_text(
            build_review.inline_review_receipts(TEMPLATE.read_text(encoding="utf-8")), encoding="utf-8"
        )
        (self.project / "timeline").mkdir()
        (self.project / "timeline" / "timeline.json").write_text(
            json.dumps(TIMELINE, ensure_ascii=False), encoding="utf-8"
        )
        self.exchanges = []
        self.host = review_surface.open_review(self.project, open_browser=False)
        self.addCleanup(self._stop)

    def _stop(self):
        review_host.stop_host(self.host)

    def wire(self, page):
        wanted = ("/__review/", "/timeline/", "/review/review-surface.json")

        def on_request(request):
            if any(part in request.url for part in wanted):
                self.exchanges.append([
                    "→", request.method, request.url.split("127.0.0.1")[-1],
                    (request.post_data or "")[:200],
                ])

        def on_response(response):
            if any(part in response.url for part in wanted):
                self.exchanges.append([
                    "←", response.status, response.url.split("127.0.0.1")[-1], "",
                ])

        page.on("request", on_request)
        page.on("response", on_response)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg for a playable video")
    def test_initial_composite_is_visible_after_async_asset_attachment(self):
        from playwright.sync_api import sync_playwright
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=320x180:d=1", "-c:v", "libvpx", str(self.project / "sample.webm")],
                       check=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 809, "height": 760})
            page.add_init_script("""
              window.__COMPOSITE_VIDEO_URL__ = "sample.webm";
              window.__REVIEW_DATA__ = {media:{compositeVideo:"sample.webm"}};
            """)
            page.goto(self.host["url"])
            page.wait_for_function("() => document.querySelector('#composite-video-player').readyState >= 2", timeout=5000)
            self.assertTrue(page.is_visible("#composite-video-player"))
            self.assertFalse(page.is_visible("#composite-empty-placeholder"))
            browser.close()

    def test_latest_save_status_tracks_only_its_own_receipt(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(self.host["url"])
            page.wait_for_selector(".beat-nav-item")
            page.evaluate("""() => {
              window.ids = [];
              window.answers = {};
              window.__vcReview.wake = async ({submissionId}) => {
                ids.push(submissionId);
                return {submissionId, state:"queued"};
              };
              window.__vcReview.receipt = async submissionId => ({submissionId, state:answers[submissionId] || "queued"});
            }""")
            for text in ["第一条", "第二条"]:
                page.fill("#fb-text", text)
                page.click("#fb-save")
                page.wait_for_function("() => document.querySelector('#fb-text').value === ''", timeout=3000)
            first, second = page.evaluate("ids")
            for batch, state in [(second, "completed"), (first, "failed")]:
                page.evaluate("([id, result]) => answers[id] = result", [batch, state])
                page.wait_for_function("id => /已完成|处理失败/.test(document.querySelector('[data-batch-id=' + id + ']').textContent)", arg=batch, timeout=6000)
                self.assertIn("已完成", page.text_content("#save-state"))
            browser.close()

    def test_lost_write_response_recovers_original_step_without_duplicating_it(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(self.host["url"])
            page.wait_for_selector(".beat-nav-item")
            page.fill("#fb-text", "放慢这个镜头")
            def lose_response(route):
                self.assertTrue(route.fetch().ok)
                route.abort()
            page.route("**/__review/write", lose_response, times=1)
            page.click("#fb-save")
            page.wait_for_function("() => document.querySelector('#save-state').textContent.includes('保存失败')")
            path = submissions_file(self.project)
            original = json.loads(path.read_text())
            page.reload()
            page.wait_for_selector(".beat-nav-item")
            self.assertEqual(page.input_value("#fb-text"), "放慢这个镜头")
            page.click("#fb-save")
            page.wait_for_function("() => !document.querySelector('#fb-text').value")
            self.assertEqual(json.loads(path.read_text()), original)
            wakes = [e for e in map(json.loads, Path(self.host["wake_log"]).read_text().splitlines())
                     if e["kind"] == "wake"]
            self.assertEqual([w["submission_id"] for w in wakes], [original["records"][0]["batchId"]])
            browser.close()

    def test_page_reads_timeline_through_the_bridge_and_submits(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            self.wire(page)
            page.goto(self.host["url"], wait_until="domcontentloaded")

            page.wait_for_function("() => !!window.ReviewBridge", timeout=15000)
            served = page.content()
            self.assertIn("/__review/bridge.js", served)
            self.assertNotIn("{{REVIEW_BRIDGE}}", served)

            page.wait_for_selector(".beat-nav-item", timeout=15000)
            page.wait_for_function(
                "() => document.querySelectorAll('.beat-nav-item').length === 3", timeout=15000
            )
            titles = page.eval_on_selector_all(".beat-nav-title", "els => els.map(e => e.textContent)")
            self.assertIn("第一屏要说的话", titles)
            self.assertIn("主体屏要说的话", titles)
            self.assertIn("3 屏", page.inner_text("#top-tele"))
            self.assertFalse(page.is_disabled("#fb-save"))

            # 1) Initial mode with steps defaults to step ("intro-001"); toggle #scope-toggle to "整片" for overall note
            self.assertEqual(page.inner_text("#scope-toggle").strip(), "intro-001")
            page.click("#scope-toggle")
            self.assertEqual(page.inner_text("#scope-toggle").strip(), "整片")
            page.fill("#fb-text", "整片节奏偏慢，第三段可以再压一压")
            page.click("#fb-save")
            wait_records(submissions_file(self.project), 1)
            overall = json.loads(submissions_file(self.project).read_text(encoding="utf-8"))["records"]
            self.assertEqual(len(overall), 1)
            self.assertEqual(overall[0]["phase"], "overall")
            self.assertEqual(overall[0]["type"], "general")
            self.assertEqual(page.locator("#notes-feed .feed-item").count(), 1)
            for field in ("chapterId", "stepId", "stepIndex", "caption", "durationMs"):
                self.assertNotIn(field, overall[0])

            # 2) Step note
            page.click('.beat-nav-item[data-step-id="intro-001"]')
            page.wait_for_function(
                "() => document.getElementById('scope-toggle').textContent.trim() === 'intro-001'",
                timeout=10000,
            )
            page.fill("#fb-text", "这一屏太挤了")
            page.click("#fb-save")
            wait_records(submissions_file(self.project), 2)

            doc = json.loads(submissions_file(self.project).read_text(encoding="utf-8"))
            self.assertEqual(doc["contract_version"], "video-craft-review-submissions/1.0.0")
            self.assertEqual(len(doc["records"]), 2)
            record = doc["records"][1]
            self.assertEqual(record["text"], "这一屏太挤了")
            self.assertEqual(record["chapterId"], "intro")
            self.assertEqual(record["stepId"], "intro-001")
            self.assertEqual(record["status"], "open")
            for field in ("chapterId", "stepId", "stepIndex", "caption", "durationMs",
                          "type", "text", "status", "batchId", "createdAt", "snapshot",
                          "playbackTimeMs"):
                self.assertIn(field, record)

            # 3) Wake log
            wake_log = Path(self.host["wake_log"])
            self.assertTrue(wake_log.is_file())
            wakes = [json.loads(line) for line in wake_log.read_text(encoding="utf-8").splitlines()
                     if line.strip() and json.loads(line).get("kind") == "wake"]
            self.assertEqual(len(wakes), 2)
            self.assertEqual(wakes[0]["unit"], "整片")
            self.assertEqual(wakes[1]["unit"], "intro-001")
            ids = [overall[0]["batchId"], record["batchId"]]
            self.assertNotEqual(*ids)
            self.assertEqual([w["submission_id"] for w in wakes], ids)
            writes = [e for e in map(json.loads, wake_log.read_text().splitlines()) if e["kind"] == "write"]
            self.assertEqual([e["submission_id"] for e in writes], ids)
            self.assertIn("尚未通知", page.inner_text("#notes-feed"))
            self.assertNotIn("approval", doc)

            # 4) Stale timeline warning -> stale flag on record -> #stale-reload
            timeline_path = self.project / "timeline" / "timeline.json"
            data = json.loads(timeline_path.read_text(encoding="utf-8"))
            data["chapters"][0]["steps"][0]["caption"] = "第一屏改过的话"
            timeline_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            page.wait_for_function("() => !document.getElementById('stale-note').hidden", timeout=20000)
            self.assertEqual(page.locator("#stale-note button#stale-reload").count(), 1)

            page.fill("#fb-text", "这一条是对着旧文字说的")
            page.click("#fb-save")
            wait_records(submissions_file(self.project), 3)
            rows = json.loads(submissions_file(self.project).read_text(encoding="utf-8"))["records"]
            self.assertTrue(rows[2]["stale"])
            self.assertRegex(rows[2]["stale_timeline"], r"^[0-9a-f]{8}$")

            with page.expect_navigation():
                page.click("#stale-reload")
            page.wait_for_function(
                "() => document.querySelectorAll('.beat-nav-item').length === 3", timeout=20000
            )
            self.assertTrue(page.locator("#stale-note").is_hidden())
            after_reload = page.eval_on_selector_all(".beat-nav-title", "els => els.map(e => e.textContent)")
            self.assertIn("第一屏改过的话", after_reload)

            # 5) Permanent #page-reload reloads updated HTML when data didn't change
            self.assertTrue(page.locator("#page-reload").is_visible())
            served_page = self.project / "review" / "index.html"
            served_page.write_text(
                served_page.read_text(encoding="utf-8").replace(
                    "<title>逐画面审阅工作台</title>",
                    "<title>逐画面审阅工作台（新版）</title>",
                    1,
                ),
                encoding="utf-8",
            )
            with page.expect_navigation():
                page.click("#page-reload")
            page.wait_for_function("() => document.title.includes('新版')", timeout=20000)
            browser.close()

        # 6) Inbox import & idempotency
        receipt = review_inbox.import_submissions(self.project)
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(len(receipt["imported"]), 3)
        self.assertEqual(
            sorted(one["file"] for one in receipt["imported"]),
            ["feedback/intro.jsonl", "feedback/intro.jsonl", "feedback/overall.jsonl"],
        )
        again = review_inbox.import_submissions(self.project)
        self.assertEqual(again["imported"], [])
        self.assertEqual(len(again["skipped"]), 3)

        self.assertTrue(any("/__review/bridge.js" in e[2] and e[0] == "→" for e in self.exchanges))
        self.assertTrue(any("/__review/write" in e[2] and e[0] == "→" for e in self.exchanges))
        self.assertTrue(any("/__review/wake" in e[2] and e[0] == "→" for e in self.exchanges))

    def test_d1_approve_writes_top_level_envelope_and_preserves_records(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            (proj / "edit").mkdir()
            (proj / "timeline").mkdir()
            (proj / "timeline" / "timeline.json").write_text(
                json.dumps(TIMELINE, ensure_ascii=False), encoding="utf-8"
            )
            (proj / "frame.json").write_text(json.dumps({
                "canvas": {"w": 1920, "h": 1080, "fps": 30},
                "personSlot": {"x": 0, "y": 0, "w": 500, "h": 1080},
                "captionSafe": {"x": 0, "y": 880, "w": 1920, "h": 200},
            }), encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "S01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 12.0},
                ],
            }), encoding="utf-8")

            data = build_review.build_review_data(proj, proj / "edit")
            build_review.write_review_files(proj, data)
            rev_written = json.loads((proj / "review" / "review_data.json").read_text(encoding="utf-8"))
            host = review_surface.open_review(proj, open_browser=False)
            self.addCleanup(review_host.stop_host, host)

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.goto(host["url"], wait_until="domcontentloaded")
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)

                    # Submit normal feedback first -> does NOT unlock render_gate
                    page.fill("#fb-text", "第一条常规修改建议")
                    page.click("#fb-save")
                    wait_records(submissions_file(proj), 1)
                    gate_before = render_gate.evaluate(proj, None, False)
                    self.assertFalse(gate_before["ok"])

                    # Click D1 #btn-approve -> writes top-level approval without pushing into records[]
                    page.click("#btn-approve")
                    page.wait_for_function(
                        "() => document.getElementById('btn-approve').classList.contains('approved')",
                        timeout=10000,
                    )
                    sub_path = submissions_file(proj)
                    deadline = time.time() + 10.0
                    doc = None
                    while time.time() < deadline:
                        doc = json.loads(sub_path.read_text(encoding="utf-8"))
                        if isinstance(doc.get("approval"), dict) and doc["approval"].get("approved") is True:
                            break
                        time.sleep(0.05)
                    self.assertIsInstance(doc.get("approval"), dict)
                    self.assertEqual(doc["approval"]["kind"], "browser-approval")
                    self.assertTrue(doc["approval"]["approved"])
                    self.assertEqual(doc["approval"]["snapshotHash"], rev_written["snapshot"])
                    self.assertEqual(doc["approval"]["liveSourceHash"], rev_written["liveSourceHash"])
                    self.assertEqual(len(doc["records"]), 1)
                    self.assertNotIn("browser-approval", json.dumps(doc["records"], ensure_ascii=False))

                    # Submit a second feedback note AFTER approval -> preserves top-level approval
                    page.fill("#fb-text", "确认导出后再补充一条备注")
                    page.click("#fb-save")
                    wait_records(sub_path, 2)
                    doc2 = json.loads(sub_path.read_text(encoding="utf-8"))
                    self.assertEqual(len(doc2["records"]), 2)
                    self.assertTrue(doc2["approval"]["approved"])
                    ids = [doc2["records"][0]["batchId"], doc2["approval"]["batchId"], doc2["records"][1]["batchId"]]
                    self.assertEqual(len(set(ids)), 3)
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled")
                    wakes = [e for e in map(json.loads, Path(host["wake_log"]).read_text().splitlines())
                             if e["kind"] == "wake"]
                    self.assertEqual([e["submission_id"] for e in wakes], ids)
                    self.assertEqual(wakes[1]["unit"], "导出确认")
                finally:
                    browser.close()

            receipt = review_inbox.import_submissions(proj)
            self.assertTrue(receipt["ok"], receipt)
            self.assertEqual(len(receipt["imported"]), 2)
            self.assertEqual(receipt["approval"]["status"], "recorded")
            gate_after = render_gate.evaluate(proj, None, False)
            self.assertTrue(gate_after["ok"], gate_after)

    def test_topbar_shows_stage_badge_without_cross_mode_switcher(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(self.host["url"], wait_until="domcontentloaded")
                page.wait_for_selector(".beat-nav-item", timeout=15000)

                badge = page.locator("#wb-stage-badge")
                self.assertEqual(badge.inner_text().strip(), "逐画面审阅")
                self.assertEqual(page.locator("#mode-cut-link").count(), 0)
                self.assertEqual(page.locator(".wb-mode-switch").count(), 0)
            finally:
                browser.close()

    def test_zero_engineering_jargon_and_video_craft_brand_mark(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(self.host["url"], wait_until="domcontentloaded")
                page.wait_for_selector(".beat-nav-item", timeout=15000)

                assert_workbench_brand(self, page, "逐画面审阅")

                visible = page.inner_text("body")
                forbidden = [
                    "VIDEO CRAFT", "复合双通道", "审阅宿主", "serve-review.mjs",
                    "feedback/overall.jsonl", "choreography.json", "HyperFrames",
                    "Remotion", "storyboard", "EDL", "工程态", "成片态",
                    "live_stage.py", "edl_review_surface.py", "review_open",
                    "build_review", "composition", "recompose", "审阅桥", "宿主", "快照", "Agent",
                ]
                for term in forbidden:
                    self.assertNotIn(term, visible, f"画面审阅页可见文本出现禁用工程术语：{term}")
                for selector in (
                    "#view-verbatim-btn", "#verbatim-iframe-wrap", "#density-panel",
                    "#elem-edit-bar", "#svg-stage-wrap", "hyperframes-player",
                    "#mode-overall", "#mode-step", "#fb-type",
                ):
                    self.assertEqual(page.locator(selector).count(), 0, selector)
            finally:
                browser.close()

    def test_bento_responsive_viewports_and_dark_theme(self):
        from playwright.sync_api import sync_playwright

        def overlap_2d(a, b):
            return (
                a["x"] < b["x"] + b["width"] - 1
                and b["x"] < a["x"] + a["width"] - 1
                and a["y"] < b["y"] + b["height"] - 1
                and b["y"] < a["y"] + a["height"] - 1
            )

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            (proj / "edit").mkdir()
            (proj / "timeline").mkdir()
            (proj / "timeline" / "timeline.json").write_text(
                json.dumps(TIMELINE, ensure_ascii=False), encoding="utf-8"
            )
            (proj / "frame.json").write_text(json.dumps({
                "canvas": {"w": 1920, "h": 1080, "fps": 30},
                "personSlot": {"x": 0, "y": 0, "w": 500, "h": 1080},
                "captionSafe": {"x": 0, "y": 880, "w": 1920, "h": 200},
            }), encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "S01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 12.0},
                ],
            }), encoding="utf-8")
            (proj / "edit" / "edl_preview.html").write_text("<!doctype html><html></html>", encoding="utf-8")
            (proj / "review").mkdir()
            (proj / "review" / "review-submissions.json").write_text(
                json.dumps({"contract_version": "video-craft-review-submissions/1.0.0", "records": []}),
                encoding="utf-8",
            )
            (proj / "review" / "review-draft.json").write_text("{}", encoding="utf-8")
            data = build_review.build_review_data(proj, proj / "edit")
            build_review.write_review_files(proj, data)
            host = review_surface.open_review(proj, open_browser=False)
            self.addCleanup(review_host.stop_host, host)

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

                    page.goto(host["url"], wait_until="domcontentloaded")
                    page.wait_for_selector(".beat-nav-item", timeout=15000)

                    for theme_mode in ("light", "dark"):
                        if theme_mode == "dark":
                            page.evaluate("() => { document.body.setAttribute('data-ds-dark-theme', ''); document.body.removeAttribute('data-ds-light-theme'); }")
                        else:
                            page.evaluate("() => { document.body.setAttribute('data-ds-light-theme', ''); document.body.removeAttribute('data-ds-dark-theme'); }")
                        for vw, vh in ((1440, 900), (1100, 760), (720, 860)):
                            with self.subTest(theme=theme_mode, viewport=(vw, vh)):
                                page.set_viewport_size({"width": vw, "height": vh})
                                page.wait_for_timeout(80)
                                metrics = page.evaluate("""() => {
                                    const rect = sel => {
                                        const el = document.querySelector(sel);
                                        if (!el) return null;
                                        const cs = getComputedStyle(el);
                                        if (cs.display === 'none' || el.hidden) return null;
                                        const r = el.getBoundingClientRect();
                                        return { x: r.x, y: r.y, width: r.width, height: r.height };
                                    };
                                    return {
                                        scrollW: document.documentElement.scrollWidth,
                                        innerW: window.innerWidth,
                                        scrollH: document.documentElement.scrollHeight,
                                        innerH: window.innerHeight,
                                        stage: rect('#stage-box'),
                                        notes: rect('#bento-notes'),
                                        dock: rect('.bento-dock'),
                                        beats: rect('#bento-beats'),
                                        bg: getComputedStyle(document.body).backgroundColor,
                                    };
                                }""")
                                self.assertLessEqual(metrics["scrollW"], metrics["innerW"] + 1)
                                self.assertLessEqual(metrics["scrollH"], metrics["innerH"] + 1)
                                self.assertIsNotNone(metrics["stage"])
                                self.assertIsNotNone(metrics["notes"])
                                self.assertIsNotNone(metrics["dock"])
                                self.assertFalse(overlap_2d(metrics["stage"], metrics["notes"]))
                                self.assertFalse(overlap_2d(metrics["stage"], metrics["dock"]))
                                if theme_mode == "dark":
                                    self.assertEqual(metrics["bg"], "rgb(20, 20, 22)")
                                else:
                                    self.assertEqual(metrics["bg"], "rgb(246, 246, 247)")

                    # Verify 9:16 portrait toggle + safe-zone overlay + splitter drag at 1440x900
                    page.set_viewport_size({"width": 1440, "height": 900})
                    page.wait_for_timeout(80)
                    page.click("#btn-orientation")
                    page.wait_for_function("() => document.body.dataset.orientation === 'portrait'")
                    box_p = page.locator("#stage-box").bounding_box()
                    self.assertLess(abs(box_p["width"] / box_p["height"] - (9.0 / 16.0)), 0.05)

                    page.click("#btn-safe-zone")
                    self.assertTrue(page.locator("#safe-zone-overlay").is_visible())

                    handle = page.locator("#rev-splitter").bounding_box()
                    before_w = page.locator("#bento-notes").bounding_box()["width"]
                    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2)
                    page.mouse.down()
                    page.mouse.move(handle["x"] - 60, handle["y"] + handle["height"] / 2, steps=4)
                    page.mouse.up()
                    after_w = page.locator("#bento-notes").bounding_box()["width"]
                    self.assertGreater(after_w, before_w + 30)

                    self.assertEqual(errors, [], f"Console/page errors: {errors}")
                finally:
                    browser.close()

    def test_composer_focus_autopause_lock_ime_guard_and_cross_step_scrub(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(self.host["url"], wait_until="domcontentloaded")
                page.wait_for_selector(".beat-nav-item", timeout=15000)
                page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)

                # 1) Initial load with steps defaults to step mode ("intro-001"):
                #    focusing #fb-text right away (BEFORE clicking any beat or scope button) pauses playback & locks timestamp
                self.assertEqual(page.inner_text("#scope-toggle").strip(), "intro-001")
                self.assertTrue(page.locator("#time-toggle").is_visible())
                page.click("#btn-global-play")
                page.wait_for_function("() => document.querySelectorAll('#icon-play rect').length === 2", timeout=5000)
                page.focus("#fb-text")
                page.wait_for_function(
                    "() => document.querySelectorAll('#icon-play polygon').length === 1"
                    " && document.getElementById('time-toggle').classList.contains('locked')",
                    timeout=5000,
                )

                # Explicit #scope-toggle switches cleanly to "整片" (hiding #time-toggle) and back
                page.click("#scope-toggle")
                self.assertEqual(page.inner_text("#scope-toggle").strip(), "整片")
                self.assertTrue(page.locator("#time-toggle").is_hidden())

                # 2) Select intro-001, scrub to 2.2s, focus #fb-text -> auto-pauses & locks 00:02.2
                page.click('.beat-nav-item[data-step-id="intro-001"]')
                page.wait_for_function(
                    "() => document.getElementById('scope-toggle').textContent.trim() === 'intro-001'"
                )
                scrub = page.locator("#nle-track").bounding_box()
                page.mouse.click(scrub["x"] + scrub["width"] * (2200.0 / 12000.0), scrub["y"] + scrub["height"] / 2)
                page.focus("#fb-text")
                page.wait_for_function(
                    "() => document.getElementById('time-toggle').classList.contains('locked')"
                    " && /^00:02\\./.test(document.getElementById('time-toggle').textContent.trim())",
                    timeout=5000,
                )
                locked_label = page.inner_text("#time-toggle").strip()

                # 3) Cross-step scrub to 6.5s keeps locked timestamp and intro-001 binding
                page.mouse.click(scrub["x"] + scrub["width"] * (6500.0 / 12000.0), scrub["y"] + scrub["height"] / 2)
                self.assertEqual(page.inner_text("#time-toggle").strip(), locked_label)
                self.assertEqual(page.inner_text("#scope-toggle").strip(), "intro-001")

                # 4) IME composing Enter MUST NOT submit
                page.fill("#fb-text", "中文拼音输入中")
                page.evaluate("""() => {
                    const ta = document.getElementById('fb-text');
                    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true }));
                }""")
                page.wait_for_timeout(150)
                self.assertFalse(submissions_file(self.project).exists())

                # 5) Real Enter (non-composing) submits cleanly
                page.evaluate("""() => {
                    const ta = document.getElementById('fb-text');
                    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: false, bubbles: true }));
                }""")
                wait_records(submissions_file(self.project), 1)
                rec = json.loads(submissions_file(self.project).read_text(encoding="utf-8"))["records"][0]
                self.assertEqual(rec["stepId"], "intro-001")
                self.assertEqual(rec["timeScope"], "timestamp")
                self.assertGreaterEqual(rec["playbackTimeMs"], 2000)
                self.assertLess(rec["playbackTimeMs"], 3000)

                # Track pin rendered and synced
                page.wait_for_function("() => document.querySelectorAll('#nle-track .track-pin').length === 1")

                # 6) Recapture & whole-step toggle ("整屏")
                page.focus("#fb-text")
                page.click("#time-toggle")
                self.assertEqual(page.inner_text("#time-toggle").strip(), "整屏")
                page.fill("#fb-text", "这一屏整体节奏再慢半拍")
                page.click("#fb-save")
                wait_records(submissions_file(self.project), 2)
                rec2 = json.loads(submissions_file(self.project).read_text(encoding="utf-8"))["records"][1]
                self.assertEqual(rec2["timeScope"], "step")
            finally:
                browser.close()

    def test_audio_preset_and_dry_voice_ab_toggle(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "edit").mkdir()
            (proj / "timeline").mkdir()
            (proj / "timeline" / "timeline.json").write_text(json.dumps(TIMELINE, ensure_ascii=False), encoding="utf-8")
            (proj / "frame.json").write_text(json.dumps({
                "canvas": {"w": 1920, "h": 1080, "fps": 30},
                "personSlot": {"x": 0, "y": 0, "w": 500, "h": 1080},
                "captionSafe": {"x": 0, "y": 880, "w": 1920, "h": 200},
            }), encoding="utf-8")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1920, "height": 1080, "fps": 30},
                "shots": [
                    {"id": "S01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 12.0},
                ],
            }), encoding="utf-8")
            for wav_name in ("audio_mix.wav", "voice_dry.wav"):
                with wave.open(str(proj / "edit" / wav_name), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(struct.pack("<" + "h" * 1600, *([0] * 1600)))

            data = build_review.build_review_data(proj, proj / "edit")
            self.assertEqual(data["media"]["audioTracks"]["mix"], "edit/audio_mix.wav")
            self.assertEqual(data["media"]["audioTracks"]["dry"], "edit/voice_dry.wav")
            build_review.write_review_files(proj, data)
            host = review_surface.open_review(proj, open_browser=False)
            self.addCleanup(review_host.stop_host, host)

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.goto(host["url"], wait_until="domcontentloaded")
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)

                    btn = page.locator("#btn-audio-ab")
                    self.assertEqual(page.evaluate("() => document.body.dataset.audioMode"), "mix")
                    page.wait_for_function(
                        "() => !!document.getElementById('review-audio-alt').getAttribute('src')",
                        timeout=10000,
                    )
                    mix_src = page.evaluate("() => document.getElementById('review-audio-alt').getAttribute('src')")

                    btn.click()
                    page.wait_for_function(
                        """(prev) => document.body.dataset.audioMode === 'dry'
                            && !!document.getElementById('review-audio-alt').getAttribute('src')
                            && document.getElementById('review-audio-alt').getAttribute('src') !== prev""",
                        arg=mix_src,
                        timeout=10000,
                    )
                    btn.click()
                    page.wait_for_function(
                        """(exp) => document.body.dataset.audioMode === 'mix'
                            && document.getElementById('review-audio-alt').getAttribute('src') === exp""",
                        arg=mix_src,
                        timeout=10000,
                    )
                finally:
                    browser.close()


if __name__ == "__main__":
    unittest.main()
