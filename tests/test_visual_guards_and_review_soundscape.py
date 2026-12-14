#!/usr/bin/env python3
"""Black-box tests for Ticket #06:
1. Review page Visual Soundscape audition + B-roll bed ON/OFF toggle
2. Live-stage <video class="clip"> visibility:hidden + GSAP autoAlpha black-frame guard
3. Canvas/SVG anchor label / drawLeader / fillText bounds + data-role="background" guard
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"

sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(INTERNAL))

BUILD_REVIEW = INTERNAL / "build_review.py"
CHECK_TEMPLATE = INTERNAL / "check_review_template.py"
CHECK_LIVE_STAGE = INTERNAL / "check_live_stage.py"
CHECK_VISUAL_QUALITY = INTERNAL / "check_visual_quality.py"


def _write_silent_wav(path: Path, *, duration_s: float = 1.5, sr: int = 16000, channels: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = int(round(duration_s * sr))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack("<" + "h" * (nframes * channels), *([0] * (nframes * channels))))


def _timeline_doc() -> dict:
    return {
        "totalChapters": 1,
        "totalSteps": 1,
        "totalDurationMs": 1500,
        "chapters": [
            {
                "id": "ch01",
                "title": "开场",
                "steps": [
                    {
                        "id": "ch01-01",
                        "step": 1,
                        "startMs": 0,
                        "endMs": 1500,
                        "durationMs": 1500,
                        "caption": "第一句口播测试",
                        "sourcePageKey": "ch01",
                    }
                ],
            }
        ],
    }


def _frame_doc() -> dict:
    return {
        "canvas": {"w": 1920, "h": 1080, "fps": 30},
        "personSlot": {"x": 0, "y": 0, "w": 500, "h": 1080},
        "captionSafe": {"x": 0, "y": 880, "w": 1920, "h": 200},
    }


def _storyboard_doc() -> dict:
    return {
        "version": "storyboard/3",
        "canvas": {"width": 1920, "height": 1080, "fps": 30},
        "shots": [
            {"id": "ch01-01", "kind": "talk-only", "engine": "ffmpeg-cut", "startSec": 0.0, "endSec": 1.5},
        ],
    }


class ReviewSoundscapeAuditionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self._tmp.name) / "proj"
        (self.proj / "edit" / "_engineering").mkdir(parents=True)
        (self.proj / "timeline").mkdir(parents=True)
        (self.proj / "timeline" / "timeline.json").write_text(
            json.dumps(_timeline_doc(), ensure_ascii=False), encoding="utf-8"
        )
        (self.proj / "frame.json").write_text(
            json.dumps(_frame_doc(), ensure_ascii=False), encoding="utf-8"
        )
        (self.proj / "storyboard.json").write_text(
            json.dumps(_storyboard_doc(), ensure_ascii=False), encoding="utf-8"
        )
        _write_silent_wav(self.proj / "edit" / "audio_mix.wav", duration_s=1.5)
        _write_silent_wav(self.proj / "edit" / "voice_dry.wav", duration_s=1.5)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_template_static_guardrails_and_proofs_remain_green(self) -> None:
        proc = subprocess.run([sys.executable, str(CHECK_TEMPLATE)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        prove = subprocess.run([sys.executable, str(CHECK_TEMPLATE), "--prove"], capture_output=True, text=True)
        self.assertEqual(prove.returncode, 0, prove.stdout + prove.stderr)

    def test_build_review_discovers_soundscape_variants_and_excludes_when_absent(self) -> None:
        # 1) Without soundscape files: clean null metadata
        proc_no = subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(self.proj), "--mode", "auto"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_no.returncode, 0, proc_no.stdout + proc_no.stderr)
        data_no = json.loads((self.proj / "review" / "review_data.json").read_text(encoding="utf-8"))
        self.assertIsNone(data_no["media"]["audioTracks"].get("soundscape"))
        self.assertIsNone(data_no["media"].get("soundscape"))

        # 2) With edit/_engineering/soundscape.wav and soundscape_sfx_only.wav
        _write_silent_wav(self.proj / "edit" / "_engineering" / "soundscape.wav", duration_s=1.5, sr=48000, channels=2)
        _write_silent_wav(
            self.proj / "edit" / "_engineering" / "soundscape_sfx_only.wav", duration_s=1.5, sr=48000, channels=2
        )
        proc_yes = subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(self.proj), "--mode", "auto"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_yes.returncode, 0, proc_yes.stdout + proc_yes.stderr)
        data_yes = json.loads((self.proj / "review" / "review_data.json").read_text(encoding="utf-8"))
        self.assertEqual(data_yes["media"]["audioTracks"]["soundscape"], "edit/_engineering/soundscape.wav")
        self.assertEqual(
            data_yes["media"]["audioTracks"]["soundscapeSfxOnly"],
            "edit/_engineering/soundscape_sfx_only.wav",
        )
        self.assertEqual(data_yes["media"]["soundscape"]["bedOn"], "edit/_engineering/soundscape.wav")
        self.assertEqual(data_yes["media"]["soundscape"]["bedOff"], "edit/_engineering/soundscape_sfx_only.wav")
        manifest_paths = {item["path"] for item in data_yes["sourceManifest"]}
        self.assertIn("edit/_engineering/soundscape.wav", manifest_paths)
        self.assertIn("edit/_engineering/soundscape_sfx_only.wav", manifest_paths)

    def test_browser_broll_bed_toggle_and_non_soundscape_project(self) -> None:
        from playwright.sync_api import sync_playwright
        from lib.planners_modules import resolve_module
        import review_surface

        sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
        import review_host

        # A) Project WITH soundscape + sfx_only
        _write_silent_wav(self.proj / "edit" / "_engineering" / "soundscape.wav", duration_s=1.5, sr=48000, channels=2)
        _write_silent_wav(
            self.proj / "edit" / "_engineering" / "soundscape_sfx_only.wav", duration_s=1.5, sr=48000, channels=2
        )
        proc = subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(self.proj), "--mode", "auto"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        host = review_surface.open_review(self.proj, open_browser=False)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.route("**/localhost:5176/**", lambda route: route.abort())
                    page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
                    page.goto(host["url"], wait_until="domcontentloaded")
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)

                    bed_btn = page.locator("#btn-broll-bed")
                    self.assertTrue(bed_btn.is_visible(), "soundscape toggle button should be visible")
                    self.assertEqual(page.evaluate("() => document.body.dataset.brollBed"), "on")
                    page.wait_for_function(
                        "() => !!document.getElementById('review-soundscape-audio')?.getAttribute('src')",
                        timeout=10000,
                    )
                    on_src = page.evaluate("() => document.getElementById('review-soundscape-audio').getAttribute('src')")
                    self.assertFalse(page.evaluate("() => document.getElementById('review-soundscape-audio').muted"))

                    # Toggle B-roll ambient bed OFF -> switches to soundscape_sfx_only.wav (unmuted SFX)
                    bed_btn.click()
                    page.wait_for_function(
                        """(prev) => document.body.dataset.brollBed === 'off'
                            && !!document.getElementById('review-soundscape-audio')?.getAttribute('src')
                            && document.getElementById('review-soundscape-audio').getAttribute('src') !== prev""",
                        arg=on_src,
                        timeout=10000,
                    )
                    self.assertFalse(page.evaluate("() => document.getElementById('review-soundscape-audio').muted"))

                    # Toggle back ON -> restores soundscape.wav
                    bed_btn.click()
                    page.wait_for_function(
                        """(exp) => document.body.dataset.brollBed === 'on'
                            && document.getElementById('review-soundscape-audio')?.getAttribute('src') === exp""",
                        arg=on_src,
                        timeout=10000,
                    )

                    # Existing Voice A/B toggle still works independently
                    ab_btn = page.locator("#btn-audio-ab")
                    ab_btn.click()
                    page.wait_for_function("() => document.body.dataset.audioMode === 'dry'", timeout=10000)
                finally:
                    browser.close()
        finally:
            review_host.stop_host(host)

        # B) Project WITHOUT soundscape: toggle button stays hidden and audio element has no src
        proj_plain = Path(self._tmp.name) / "plain"
        shutil.copytree(self.proj, proj_plain)
        (proj_plain / "edit" / "_engineering" / "soundscape.wav").unlink()
        (proj_plain / "edit" / "_engineering" / "soundscape_sfx_only.wav").unlink()
        proc2 = subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(proj_plain), "--mode", "auto"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
        host2 = review_surface.open_review(proj_plain, open_browser=False)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.route("**/localhost:5176/**", lambda route: route.abort())
                    page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
                    page.goto(host2["url"], wait_until="domcontentloaded")
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)
                    self.assertFalse(page.locator("#btn-broll-bed").is_visible())
                    self.assertIsNone(
                        page.evaluate("() => document.getElementById('review-soundscape-audio')?.getAttribute('src')")
                    )
                finally:
                    browser.close()
        finally:
            review_host.stop_host(host2)

        # C) Project WITH soundscape.wav ONLY (no soundscape_sfx_only.wav): OFF mutes soundscape audio
        proj_bed_only = Path(self._tmp.name) / "bed_only"
        shutil.copytree(self.proj, proj_bed_only)
        (proj_bed_only / "edit" / "_engineering" / "soundscape_sfx_only.wav").unlink()
        proc3 = subprocess.run(
            [sys.executable, str(BUILD_REVIEW), str(proj_bed_only), "--mode", "auto"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc3.returncode, 0, proc3.stdout + proc3.stderr)
        host3 = review_surface.open_review(proj_bed_only, open_browser=False)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.route("**/localhost:5176/**", lambda route: route.abort())
                    page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
                    page.goto(host3["url"], wait_until="domcontentloaded")
                    page.wait_for_function("() => !document.getElementById('fb-save').disabled", timeout=15000)
                    btn3 = page.locator("#btn-broll-bed")
                    self.assertTrue(btn3.is_visible())
                    page.wait_for_function(
                        "() => !!document.getElementById('review-soundscape-audio')?.getAttribute('src')",
                        timeout=10000,
                    )
                    self.assertFalse(page.evaluate("() => document.getElementById('review-soundscape-audio').muted"))
                    btn3.click()
                    page.wait_for_function("() => document.body.dataset.brollBed === 'off'", timeout=10000)
                    self.assertTrue(page.evaluate("() => document.getElementById('review-soundscape-audio').muted"))
                finally:
                    browser.close()
        finally:
            review_host.stop_host(host3)

    @unittest.skipUnless(shutil.which("ffmpeg") is not None, "ffmpeg required")
    def test_review_cli_surfaces_soundscape_preview_metadata(self) -> None:
        proj_fc = Path(self._tmp.name) / "fc_soundscape"
        (proj_fc / "edit" / "_engineering").mkdir(parents=True)
        (proj_fc / "review").mkdir(parents=True)
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=#203040:s=320x180:d=1.5:r=30",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.5",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                str(proj_fc / "edit" / "final.mp4"),
            ],
            check=True,
        )
        (proj_fc / "edit" / "edl.json").write_text(
            json.dumps(
                {
                    "sources": {"A": "edit/final.mp4"},
                    "ranges": [{"source": "A", "start": 0.0, "end": 1.5, "beat": "01", "quote": "测试"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (proj_fc / "review" / "media.json").write_text(
            json.dumps({"compositeVideo": "edit/final.mp4"}), encoding="utf-8"
        )
        _write_silent_wav(proj_fc / "edit" / "_engineering" / "soundscape.wav", duration_s=1.5, sr=48000, channels=2)
        _write_silent_wav(
            proj_fc / "edit" / "_engineering" / "soundscape_sfx_only.wav", duration_s=1.5, sr=48000, channels=2
        )
        proc = subprocess.run(
            [
                sys.executable,
                str(HELPERS / "review.py"),
                str(proj_fc),
                "--final-cut",
                "--no-open",
                "--no-live",
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        import re as _re
        m_json = list(_re.finditer(r"(?m)^\{", proc.stdout))
        self.assertTrue(m_json, proc.stdout)
        payload = json.loads(proc.stdout[m_json[-1].start():])
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["soundscape"]["bedOn"], "edit/_engineering/soundscape.wav")
        self.assertEqual(payload["soundscape"]["bedOff"], "edit/_engineering/soundscape_sfx_only.wav")
        self.assertIn(f"helpers/review_inbox.py {proj_fc.resolve()}", payload["next"])


class StoryboardReviewWiringTests(unittest.TestCase):
    def test_resolve_review_and_build_mode_for_storyboard_v3_and_demo_proxies(self) -> None:
        import build_review
        import review

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "sb_rev"
            (proj / "edit").mkdir(parents=True)
            (proj / "timeline").mkdir(parents=True)
            (proj / "review" / "demo_proxies").mkdir(parents=True)
            (proj / "timeline" / "timeline.json").write_text(
                json.dumps(_timeline_doc(), ensure_ascii=False), encoding="utf-8"
            )
            _write_silent_wav(proj / "edit" / "audio_mix.wav", duration_s=1.5)
            (proj / "review" / "demo_proxies" / "D01.mp4").write_bytes(b"proxy-mp4")
            (proj / "storyboard.json").write_text(json.dumps({
                "version": "storyboard/3",
                "canvas": {"width": 1080, "height": 1920, "fps": 30},
                "shots": [
                    {
                        "id": "D01",
                        "kind": "screen-demo",
                        "engine": "ffmpeg-cut",
                        "startSec": 0.0,
                        "endSec": 1.5,
                        "demo": {
                            "source": "recordings/app.mp4",
                            "inSec": 0.0,
                            "outSec": 1.5,
                            "proxy": "review/demo_proxies/D01.mp4",
                        },
                    }
                ],
            }), encoding="utf-8")

            # Without remotion/src/Root.tsx -> engineering recompose by default, final-cut only when explicit
            self.assertEqual(review.resolve_review_mode(proj), "recompose")
            self.assertEqual(build_review.resolve_build_mode(proj), "recompose")
            self.assertEqual(review.resolve_review_mode(proj, final_cut=True), "final-cut")
            self.assertEqual(build_review.resolve_build_mode(proj, final_cut=True), "final-cut")

            # With remotion/src/Root.tsx -> recompose (live stage)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
            self.assertEqual(review.resolve_review_mode(proj), "recompose")
            self.assertEqual(build_review.resolve_build_mode(proj), "recompose")

            proc = subprocess.run(
                [sys.executable, str(BUILD_REVIEW), str(proj), "--mode", "auto", "--allow-static"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads((proj / "review" / "review_data.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["media"]["demoProxies"]), 1)
            self.assertEqual(data["media"]["demoProxies"][0]["id"], "D01")
            self.assertEqual(data["media"]["demoProxies"][0]["proxy"], "review/demo_proxies/D01.mp4")
            manifest_paths = {item["path"] for item in data["sourceManifest"]}
            self.assertIn("storyboard.json", manifest_paths)
            self.assertIn("review/demo_proxies/D01.mp4", manifest_paths)

    def test_template_sets_isGlobalPlaying_before_syncAltAudioState_and_check_template_proves_s11(self) -> None:
        tpl = (ROOT / "visual" / "assets" / "review-page-template.html").read_text(encoding="utf-8")
        m = __import__("re").search(r"function startGlobalPlayback\(\)\s*\{(.*?)\n\s{4}\}", tpl, __import__("re").S)
        self.assertIsNotNone(m)
        live_block = m.group(1).split("return;", 1)[0]
        self.assertIn("isGlobalPlaying = true;", live_block)
        self.assertLess(live_block.index("isGlobalPlaying = true;"), live_block.index("syncAltAudioState()"))

        import check_review_template
        self.assertIn("S11", check_review_template.PROOFS)
        prove = subprocess.run([sys.executable, str(CHECK_TEMPLATE), "--prove"], capture_output=True, text=True)
        self.assertEqual(prove.returncode, 0, prove.stdout + prove.stderr)
        self.assertIn("S11", prove.stdout)

    def test_build_review_discovers_engineering_voice_polish_dry_and_shot_stills(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "v3_proj"
            (proj / "edit" / "_engineering" / "stills").mkdir(parents=True)
            (proj / "timeline").mkdir(parents=True)
            (proj / "remotion" / "src").mkdir(parents=True)
            (proj / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
            (proj / "timeline" / "timeline.json").write_text(
                json.dumps(_timeline_doc(), ensure_ascii=False), encoding="utf-8"
            )
            _write_silent_wav(proj / "edit" / "_engineering" / "voice_polish.wav", duration_s=1.5, sr=48000, channels=1)
            _write_silent_wav(proj / "edit" / "_engineering" / "voice_dry.wav", duration_s=1.5, sr=48000, channels=1)
            _write_silent_wav(proj / "edit" / "_engineering" / "soundscape.wav", duration_s=1.5, sr=48000, channels=2)
            still_png = proj / "edit" / "_engineering" / "stills" / "ch01-01_f12.png"
            Image.new("RGB", (120, 214), (24, 32, 48)).save(still_png)
            (proj / "edit" / "_engineering" / "stills" / "manifest.json").write_text(
                json.dumps({
                    "schema": "video-craft/remotion-stills/1",
                    "stills": [{"shotId": "ch01-01", "frame": 12, "path": "edit/_engineering/stills/ch01-01_f12.png", "ok": True}],
                }),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(BUILD_REVIEW), str(proj), "--mode", "auto", "--allow-static"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads((proj / "review" / "review_data.json").read_text(encoding="utf-8"))
            self.assertEqual(data["media"]["audioTracks"]["mix"], "edit/_engineering/voice_polish.wav")
            self.assertEqual(data["media"]["audioTracks"]["dry"], "edit/_engineering/voice_dry.wav")
            self.assertEqual(
                data["media"]["shotStills"],
                {"ch01-01": "edit/_engineering/stills/ch01-01_f12.png"},
            )
            manifest_paths = {item["path"] for item in data["sourceManifest"]}
            self.assertNotIn("edit/_engineering/stills/ch01-01_f12.png", manifest_paths)

    @unittest.skipUnless(shutil.which("ffmpeg") is not None, "ffmpeg required")
    def test_live_stage_plays_voice_alongside_soundscape_and_hides_missing_thumbs(self) -> None:
        import http.server
        import threading
        from PIL import Image
        from playwright.sync_api import sync_playwright
        from lib.planners_modules import resolve_module
        import review_surface

        sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
        import review_host

        def start_mock_stage(log_list: list):
            stage_html = """<!doctype html><html><body><script>
let t = 0, paused = true, muted = true, timer = null;
const post = (m) => window.parent.postMessage(Object.assign({kw: 1}, m), "*");
window.addEventListener("message", (ev) => {
  const d = ev.data || {};
  if (d.kw !== 1) return;
  log.push(d);
  if (d.type === "play") {
    paused = false;
    if (!timer) timer = setInterval(() => { if (!paused) { t += 0.1; post({type:"time", t, paused:false}); } }, 100);
    post({type:"state", paused:false, t});
  } else if (d.type === "pause") { paused = true; post({type:"state", paused:true, t}); }
  else if (d.type === "seek") { t = Number(d.t)||0; post({type:"time", t, paused}); }
  else if (d.type === "mute") { muted = !!d.muted; }
});
const log = [];
window.__stageLog = log;
post({type:"ready", t:0, paused:true});
</script></body></html>"""

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    if self.path.startswith("/stage.html"):
                        body = stage_html.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if self.path == "/api/stage-meta":
                        body = json.dumps({"ok": True, "duration": 2.0}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(404)
                    self.end_headers()

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            return srv

        # Case 1: voice_polish + soundscape + real still -> plays BOTH unmuted voice + soundscape, mutes live stage, renders .beat-thumb img
        with tempfile.TemporaryDirectory() as td1:
            srv1 = start_mock_stage([])
            host1 = None
            try:
                proj1 = Path(td1) / "live_voice_and_thumb"
                (proj1 / "edit" / "_engineering" / "stills").mkdir(parents=True)
                (proj1 / "timeline").mkdir(parents=True)
                (proj1 / "remotion" / "src").mkdir(parents=True)
                (proj1 / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
                (proj1 / "timeline" / "timeline.json").write_text(
                    json.dumps(_timeline_doc(), ensure_ascii=False), encoding="utf-8"
                )
                _write_silent_wav(proj1 / "edit" / "_engineering" / "voice_polish.wav", duration_s=2.0, sr=16000)
                _write_silent_wav(proj1 / "edit" / "_engineering" / "soundscape.wav", duration_s=2.0, sr=16000)
                Image.new("RGB", (120, 214), (24, 100, 180)).save(proj1 / "edit" / "_engineering" / "stills" / "ch01-01_f10.png")
                stage_port = srv1.server_address[1]
                (proj1 / "edit" / "_engineering" / "live-stage.json").write_text(
                    json.dumps({
                        "ok": True,
                        "engine": "remotion",
                        "serverUrl": f"http://127.0.0.1:{stage_port}",
                        "stageUrl": f"http://127.0.0.1:{stage_port}/stage.html",
                        "url": f"http://127.0.0.1:{stage_port}/stage.html",
                        "duration": 2.0,
                    }),
                    encoding="utf-8",
                )
                proc1 = subprocess.run(
                    [sys.executable, str(BUILD_REVIEW), str(proj1), "--mode", "auto"],
                    capture_output=True, text=True,
                )
                self.assertEqual(proc1.returncode, 0, proc1.stdout + proc1.stderr)
                host1 = review_surface.open_review(proj1, open_browser=False)
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 800})
                        page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
                        page.goto(host1["url"], wait_until="domcontentloaded")
                        page.wait_for_function(
                            "() => document.querySelectorAll('.beat-thumb img').length === 1"
                            " && document.querySelector('.beat-thumb img').complete"
                            " && document.querySelector('.beat-thumb img').naturalWidth > 0"
                            " && !!document.getElementById('review-audio-alt')?.getAttribute('src')"
                            " && !!document.getElementById('review-soundscape-audio')?.getAttribute('src')",
                            timeout=15000,
                        )
                        page.click("#btn-global-play")
                        page.wait_for_function(
                            "() => !document.getElementById('review-audio-alt').paused"
                            " && !document.getElementById('review-audio-alt').muted"
                            " && document.getElementById('review-audio-alt').currentTime > 0.05"
                            " && !document.getElementById('review-soundscape-audio').paused"
                            " && !document.getElementById('review-soundscape-audio').muted",
                            timeout=10000,
                        )
                        alt_src = page.evaluate("() => document.getElementById('review-audio-alt').getAttribute('src')")
                        self.assertIn("voice_polish.wav", alt_src)

                        def thumb_metrics():
                            return page.evaluate("""() => {
                                const orient = document.body.getAttribute('data-orientation');
                                const card = document.querySelector('.beat-nav-item.has-thumb');
                                const box = document.querySelector('.beat-thumb');
                                const img = document.querySelector('.beat-thumb img');
                                const csCard = getComputedStyle(card);
                                const csImg = getComputedStyle(img);
                                const br = box.getBoundingClientRect();
                                const ir = img.getBoundingClientRect();
                                return {
                                    orient,
                                    flexDir: csCard.flexDirection,
                                    boxW: br.width,
                                    boxH: br.height,
                                    imgW: ir.width,
                                    imgH: ir.height,
                                    objectFit: csImg.objectFit,
                                    objectPos: csImg.objectPosition,
                                };
                            }""")

                        l_m = thumb_metrics()
                        self.assertEqual(l_m["orient"], "landscape", l_m)
                        self.assertEqual(l_m["flexDir"], "column", l_m)
                        self.assertGreater(l_m["boxW"], l_m["boxH"], l_m)
                        self.assertLessEqual(abs(l_m["imgW"] - l_m["boxW"]), 2.5, l_m)
                        self.assertLessEqual(abs(l_m["imgH"] - l_m["boxH"]), 2.5, l_m)
                        self.assertEqual(l_m["objectFit"], "contain", l_m)
                        self.assertEqual(l_m["objectPos"], "50% 50%", l_m)

                        page.click("#btn-orientation")
                        p_m = thumb_metrics()
                        self.assertEqual(p_m["orient"], "portrait", p_m)
                        self.assertEqual(p_m["flexDir"], "row", p_m)
                        self.assertGreater(p_m["boxH"], p_m["boxW"], p_m)
                        self.assertLessEqual(abs(p_m["imgW"] - p_m["boxW"]), 2.5, p_m)
                        self.assertLessEqual(abs(p_m["imgH"] - p_m["boxH"]), 2.5, p_m)
                        self.assertEqual(p_m["objectFit"], "contain", p_m)
                        self.assertEqual(p_m["objectPos"], "50% 50%", p_m)
                    finally:
                        browser.close()
            finally:
                if host1 is not None:
                    review_host.stop_host(host1)
                srv1.shutdown()
                srv1.server_close()

        # Case 2: NO voice_polish/audio_mix and NO stills/svgs, only speakerVideo + soundscape -> speakerVideo fills #review-audio-alt & .beat-thumb omitted
        with tempfile.TemporaryDirectory() as td2:
            srv2 = start_mock_stage([])
            host2 = None
            try:
                proj2 = Path(td2) / "live_fallback_no_thumb"
                (proj2 / "edit" / "_engineering").mkdir(parents=True)
                (proj2 / "timeline").mkdir(parents=True)
                (proj2 / "review").mkdir(parents=True)
                (proj2 / "remotion" / "src").mkdir(parents=True)
                (proj2 / "remotion" / "src" / "Root.tsx").write_text("export const RemotionRoot = () => null;", encoding="utf-8")
                (proj2 / "timeline" / "timeline.json").write_text(
                    json.dumps(_timeline_doc(), ensure_ascii=False), encoding="utf-8"
                )
                subprocess.run(
                    [
                        "ffmpeg", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=#203040:s=320x180:d=2.0:r=30",
                        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=2.0",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                        str(proj2 / "edit" / "base_preview.mp4"),
                    ],
                    check=True,
                )
                _write_silent_wav(proj2 / "edit" / "_engineering" / "soundscape.wav", duration_s=2.0, sr=16000)
                (proj2 / "review" / "media.json").write_text(
                    json.dumps({"speakerVideo": "edit/base_preview.mp4"}), encoding="utf-8"
                )
                stage_port2 = srv2.server_address[1]
                (proj2 / "edit" / "_engineering" / "live-stage.json").write_text(
                    json.dumps({
                        "ok": True,
                        "engine": "remotion",
                        "serverUrl": f"http://127.0.0.1:{stage_port2}",
                        "stageUrl": f"http://127.0.0.1:{stage_port2}/stage.html",
                        "url": f"http://127.0.0.1:{stage_port2}/stage.html",
                        "duration": 2.0,
                    }),
                    encoding="utf-8",
                )
                proc2 = subprocess.run(
                    [sys.executable, str(BUILD_REVIEW), str(proj2), "--mode", "auto"],
                    capture_output=True, text=True,
                )
                self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
                host2 = review_surface.open_review(proj2, open_browser=False)
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 800})
                        page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
                        page.goto(host2["url"], wait_until="domcontentloaded")
                        page.wait_for_function(
                            "() => document.querySelectorAll('.beat-nav-item').length === 1"
                            " && !!document.getElementById('review-audio-alt')?.getAttribute('src')",
                            timeout=15000,
                        )
                        self.assertEqual(page.locator(".beat-thumb").count(), 0)
                        self.assertEqual(page.locator(".beat-id-badge").count(), 1)
                        page.click("#btn-global-play")
                        page.wait_for_function(
                            "() => !document.getElementById('review-audio-alt').paused"
                            " && !document.getElementById('review-audio-alt').muted",
                            timeout=10000,
                        )
                    finally:
                        browser.close()
            finally:
                if host2 is not None:
                    review_host.stop_host(host2)
                srv2.shutdown()
                srv2.server_close()


if __name__ == "__main__":
    unittest.main()
