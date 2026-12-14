#!/usr/bin/env python3
"""Integration & protocol tests for Remotion 4 live-stage bridge & engine auto-routing."""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
HELPERS = SKILL_ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
for _p in (str(HELPERS), str(INTERNAL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_review      # noqa: E402
import remotion_runtime  # noqa: E402
import remotion_stage    # noqa: E402
import review_surface    # noqa: E402


def _have_playwright() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def _have_ready_runtime() -> bool:
    rep = remotion_runtime.inspect_runtime()
    checks = {c["name"]: c["ok"] for c in (rep.get("checks") or [])}
    return bool(checks.get("node") and not rep.get("missingPackages"))


def _write_synthetic_remotion_project(
    proj: Path,
    *,
    duration_frames: int = 90,
    step_duration_ms: int = 1500,
) -> None:
    (proj / "remotion" / "src").mkdir(parents=True, exist_ok=True)
    (proj / "timeline").mkdir(parents=True, exist_ok=True)
    (proj / "remotion" / "src" / "Main.tsx").write_text(
        """import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";

export const MainComp: React.FC = () => {
  const frame = useCurrentFrame();
  const op = interpolate(frame, [0, 30], [0.4, 1], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill
      id="synthetic-canvas"
      style={{
        backgroundColor: "#141824",
        color: "#F8FAFC",
        alignItems: "center",
        justifyContent: "center",
        fontSize: 48,
        opacity: op,
      }}
    >
      <div id="frame-readout">frame:{frame}</div>
    </AbsoluteFill>
  );
};
""",
        encoding="utf-8",
    )
    (proj / "remotion" / "src" / "Root.tsx").write_text(
        f"""import React from "react";
import {{ Composition }} from "remotion";
import {{ MainComp }} from "./Main";

export const RemotionRoot: React.FC = () => (
  <Composition
    id="SyntheticMain"
    component={{MainComp}}
    durationInFrames={{{duration_frames}}}
    fps={{30}}
    width={{1080}}
    height={{1920}}
  />
);
""",
        encoding="utf-8",
    )
    (proj / "remotion" / "src" / "index.ts").write_text(
        'import { registerRoot } from "remotion";\n'
        'import { RemotionRoot } from "./Root";\n\n'
        "registerRoot(RemotionRoot);\n",
        encoding="utf-8",
    )
    total_duration_ms = step_duration_ms * 2
    (proj / "timeline" / "timeline.json").write_text(
        json.dumps(
            {
                "totalChapters": 1,
                "totalSteps": 2,
                "totalDurationMs": total_duration_ms,
                "chapters": [
                    {
                        "id": "c1",
                        "title": "开场",
                        "steps": [
                            {"id": "S01", "step": 1, "startMs": 0, "endMs": step_duration_ms, "durationMs": step_duration_ms, "caption": "第一句"},
                            {"id": "S02", "step": 2, "startMs": step_duration_ms, "endMs": total_duration_ms, "durationMs": step_duration_ms, "caption": "第二句"},
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (proj / "frame.json").write_text(
        json.dumps({"framePreset": "vertical-zine-head", "canvas": {"w": 1080, "h": 1920, "fps": 30}}),
        encoding="utf-8",
    )


class RemotionEngineRoutingAndSvgTests(unittest.TestCase):
    def test_detect_motion_engine_routes_remotion_and_frozen_hyperframes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rem_proj = root / "rem"
            _write_synthetic_remotion_project(rem_proj)
            eng, target = remotion_stage.detect_motion_engine(rem_proj)
            self.assertEqual(eng, "remotion")
            self.assertEqual(target, (rem_proj / "remotion").resolve())

            hf_proj = root / "hf"
            (hf_proj / "composition").mkdir(parents=True)
            (hf_proj / "composition" / "index.html").write_text("<div data-composition-id='main'></div>", encoding="utf-8")
            eng2, target2 = remotion_stage.detect_motion_engine(hf_proj)
            self.assertIsNone(eng2)
            self.assertIsNone(target2)

    def test_retired_import_svg_module_is_absent_and_native_remotion_required(self):
        self.assertFalse((INTERNAL / "remotion_svg_scene.py").exists())
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "svg-ref"
            (proj / "pages").mkdir(parents=True)
            (proj / "pages" / "s01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"><rect width="1920" height="1080" fill="#111"/></svg>',
                encoding="utf-8",
            )
            eng, target = remotion_stage.detect_motion_engine(proj)
            self.assertIsNone(eng)
            self.assertIsNone(target)

    def test_extract_metadata_resolves_pure_js_remotion_paths_at_module_top_level(self):
        if not _have_ready_runtime():
            self.skipTest("needs bootstrapped remotion external runtime packages")
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            _write_synthetic_remotion_project(proj)
            (proj / "remotion" / "src" / "Main.tsx").write_text(
                """import React from "react";
import { AbsoluteFill } from "remotion";
import { getLength } from "@remotion/paths";

const PATH_LEN = getLength("M 0 0 L 100 0");

export const MainComp: React.FC = () => (
  <AbsoluteFill>
    <div id="path-len">{PATH_LEN}</div>
  </AbsoluteFill>
);
""",
                encoding="utf-8",
            )
            (proj / "remotion" / "src" / "Root.tsx").write_text(
                """import React, { useState } from "react";
import { Composition, delayRender } from "remotion";
import { MainComp } from "./Main";

export const RemotionRoot: React.FC = () => {
  const [handle] = useState(() => delayRender("Load fonts"));
  return (
    <Composition
      id="SyntheticMain"
      component={MainComp}
      durationInFrames={90}
      fps={30}
      width={1080}
      height={1920}
      defaultProps={{ handle }}
    />
  );
};
""",
                encoding="utf-8",
            )
            meta = remotion_stage.extract_compositions_metadata(
                proj / "remotion",
                proj / "edit" / "_engineering" / "remotion-stage",
                skip_browser=True,
            )
            self.assertTrue(meta["ok"])
            self.assertEqual(meta["primary"]["id"], "SyntheticMain")
            self.assertEqual(meta["primary"]["durationInFrames"], 90)

    def test_remotion_shim_remount_keeps_primary_composition_rendered_without_black_screen(self):
        if not (_have_ready_runtime() and _have_playwright()):
            self.skipTest("needs remotion runtime and playwright")
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            _write_synthetic_remotion_project(proj)
            (proj / "remotion" / "src" / "Root.tsx").write_text(
                """import React, { useEffect, useState } from "react";
import { Composition } from "remotion";
import { MainComp } from "./Main";

export const RemotionRoot: React.FC = () => {
  const [mounted, setMounted] = useState(true);
  const [epoch, setEpoch] = useState(0);
  useEffect(() => {
    const onUnmount = () => setMounted(false);
    const onRemount = () => {
      setEpoch((n) => n + 1);
      setMounted(true);
    };
    window.addEventListener("vc-test-unmount", onUnmount);
    window.addEventListener("vc-test-remount", onRemount);
    return () => {
      window.removeEventListener("vc-test-unmount", onUnmount);
      window.removeEventListener("vc-test-remount", onRemount);
    };
  }, []);
  if (!mounted) return <div id="stage-unmounted">unmounted</div>;
  return (
    <React.Fragment key={epoch}>
      <Composition
        id="SyntheticMain"
        component={MainComp}
        durationInFrames={90}
        fps={30}
        width={1080}
        height={1920}
      />
      <Composition
        id="SecondaryPreview"
        component={MainComp}
        durationInFrames={30}
        fps={30}
        width={1080}
        height={1920}
      />
    </React.Fragment>
  );
};
""",
                encoding="utf-8",
            )
            stage_dir = proj / "edit" / "_engineering" / "remotion-stage"
            remotion_stage.bundle_stage(proj, proj / "remotion", stage_dir)
            server = remotion_stage._StageTCPServer(
                ("127.0.0.1", 0),
                remotion_stage._make_handler(stage_dir, proj / "remotion"),
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    try:
                        page = browser.new_page()
                        page.goto(f"http://127.0.0.1:{port}/stage.html", wait_until="domcontentloaded")
                        page.wait_for_selector("#remotion-stage-root[data-composition-id='SyntheticMain']", timeout=5000)
                        self.assertEqual(page.locator("#remotion-stage-root").count(), 1)

                        page.evaluate("() => window.dispatchEvent(new Event('vc-test-unmount'))")
                        page.wait_for_selector("#stage-unmounted", timeout=3000)
                        self.assertEqual(page.locator("#remotion-stage-root").count(), 0)

                        page.evaluate("() => window.dispatchEvent(new Event('vc-test-remount'))")
                        page.wait_for_selector("#remotion-stage-root[data-composition-id='SyntheticMain']", timeout=3000)
                        self.assertEqual(page.locator("#remotion-stage-root").count(), 1)
                        page.evaluate("() => window.__vcRemotionStage.seek(1.0)")
                        page.wait_for_function(
                            "() => document.getElementById('frame-readout')?.textContent === 'frame:30'",
                            timeout=3000,
                        )
                    finally:
                        browser.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_port_reuse_after_source_edit_updates_live_stage_state_and_review_snapshot(self):
        """Seam 4: reusing an active live-stage port after editing Remotion source must
        atomically persist fresh sourceHash/duration/durationInFrames/fps/dimensions to
        edit/_engineering/live-stage.json so build_review and render_gate stay in sync.
        """
        if not _have_ready_runtime():
            self.skipTest("needs bootstrapped remotion external runtime packages")

        import render_gate

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            _write_synthetic_remotion_project(proj, duration_frames=90, step_duration_ms=1500)
            state_file = proj / "edit" / "_engineering" / "live-stage.json"
            try:
                p1 = subprocess.run(
                    [sys.executable, str(INTERNAL / "live_stage.py"), str(proj), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
                info1 = json.loads(p1.stdout)
                self.assertTrue(info1["ok"])
                self.assertTrue(info1["started"])
                self.assertEqual(info1["durationInFrames"], 90)
                self.assertAlmostEqual(info1["duration"], 3.0, places=2)
                self.assertEqual(info1["fps"], 30)
                self.assertEqual(info1["width"], 1080)
                self.assertEqual(info1["height"], 1920)
                disk1 = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(disk1["sourceHash"], info1["sourceHash"])

                b1 = subprocess.run(
                    [sys.executable, str(INTERNAL / "build_review.py"), str(proj)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(b1.returncode, 0, b1.stdout + b1.stderr)
                rev1 = json.loads((proj / "review" / "review_data.json").read_text(encoding="utf-8"))
                self.assertEqual(rev1["media"]["liveStage"]["sourceHash"], info1["sourceHash"])

                # Modify Remotion source + composition metadata (durationInFrames, fps, dimensions, id)
                main_path = proj / "remotion" / "src" / "Main.tsx"
                main_path.write_text(
                    main_path.read_text(encoding="utf-8").replace("#141824", "#1E293B"),
                    encoding="utf-8",
                )
                (proj / "remotion" / "src" / "Root.tsx").write_text(
                    """import React from "react";
import { Composition } from "remotion";
import { MainComp } from "./Main";

export const RemotionRoot: React.FC = () => (
  <Composition
    id="SyntheticUpdated"
    component={MainComp}
    durationInFrames={120}
    fps={24}
    width={1920}
    height={1080}
  />
);
""",
                    encoding="utf-8",
                )
                expected_hash2 = remotion_stage.remotion_source_hash(proj / "remotion")
                self.assertNotEqual(expected_hash2, info1["sourceHash"])

                # Second invocation while server is alive must reuse the running port & refresh state
                p2 = subprocess.run(
                    [sys.executable, str(INTERNAL / "live_stage.py"), str(proj), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
                info2 = json.loads(p2.stdout)
                self.assertTrue(info2["ok"])
                self.assertFalse(info2["started"], "existing live-stage server should be reused")
                self.assertEqual(info2["port"], info1["port"])
                self.assertEqual(info2["pid"], info1["pid"])
                self.assertEqual(info2["sourceHash"], expected_hash2)
                self.assertEqual(info2["durationInFrames"], 120)
                self.assertAlmostEqual(info2["duration"], 5.0, places=2)
                self.assertEqual(info2["fps"], 24)
                self.assertEqual(info2["width"], 1920)
                self.assertEqual(info2["height"], 1080)
                self.assertEqual(info2["compositionId"], "SyntheticUpdated")
                self.assertEqual(info2["projectId"], "SyntheticUpdated")

                # On-disk live-stage.json must be atomically updated with fresh metadata
                disk2 = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(disk2["sourceHash"], expected_hash2)
                self.assertEqual(disk2["durationInFrames"], 120)
                self.assertAlmostEqual(disk2["duration"], 5.0, places=2)
                self.assertEqual(disk2["fps"], 24)
                self.assertEqual(disk2["width"], 1920)
                self.assertEqual(disk2["height"], 1080)
                self.assertEqual(disk2["compositionId"], "SyntheticUpdated")
                self.assertEqual(disk2["projectId"], "SyntheticUpdated")
                self.assertFalse(list(state_file.parent.glob(".live-stage.json.*.tmp")))

                # Downstream review_data.json and render_gate must see fresh sourceHash & snapshot
                b2 = subprocess.run(
                    [sys.executable, str(INTERNAL / "build_review.py"), str(proj)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(b2.returncode, 0, b2.stdout + b2.stderr)
                rev2 = json.loads((proj / "review" / "review_data.json").read_text(encoding="utf-8"))
                self.assertEqual(rev2["media"]["liveStage"]["sourceHash"], expected_hash2)
                self.assertEqual(rev2["media"]["liveStage"]["durationInFrames"], 120)
                self.assertAlmostEqual(rev2["media"]["liveStage"]["duration"], 5.0, places=2)
                self.assertNotEqual(rev2["snapshot"], rev1["snapshot"])

                # Stale approval from rev1 is rejected; fresh approval covering rev2 unlocks render_gate
                (proj / "review" / "review-submissions.json").write_text(
                    json.dumps({
                        "contract_version": "video-craft-review-submissions/1.0.0",
                        "records": [],
                        "approval": {
                            "kind": "browser-approval",
                            "approved": True,
                            "snapshotHash": rev1["snapshot"],
                            "liveSourceHash": rev1["liveSourceHash"],
                            "createdAt": "2026-12-14T00:00:00Z",
                        },
                    }),
                    encoding="utf-8",
                )
                self.assertFalse(render_gate.evaluate(proj, None, False)["ok"])

                (proj / "review" / "review-submissions.json").write_text(
                    json.dumps({
                        "contract_version": "video-craft-review-submissions/1.0.0",
                        "records": [],
                        "approval": {
                            "kind": "browser-approval",
                            "approved": True,
                            "snapshotHash": rev2["snapshot"],
                            "liveSourceHash": rev2["liveSourceHash"],
                            "createdAt": "2026-12-14T00:01:00Z",
                        },
                    }),
                    encoding="utf-8",
                )
                gate2 = render_gate.evaluate(proj, None, False)
                self.assertTrue(gate2["ok"], gate2)
            finally:
                remotion_stage.stop_stage(proj)


class RemotionStageHttpServerTests(unittest.TestCase):
    def _start_server(self, stage_dir: Path, remotion_dir: Path):
        server = remotion_stage._StageTCPServer(
            ("127.0.0.1", 0),
            remotion_stage._make_handler(stage_dir, remotion_dir),
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, port, thread

    def test_head_requests_return_headers_without_body(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            stage_dir = root / "stage"
            rem_dir = root / "remotion"
            (rem_dir / "public").mkdir(parents=True)
            stage_dir.mkdir(parents=True)

            stage_html = "<!doctype html><html><body>stage</body></html>\n"
            stage_meta = json.dumps({"ok": True, "engine": "remotion"}) + "\n"
            pub_bytes = b"A" * 4096
            (stage_dir / "stage.html").write_text(stage_html, encoding="utf-8")
            (stage_dir / "stage-meta.json").write_text(stage_meta, encoding="utf-8")
            (rem_dir / "public" / "sample.bin").write_bytes(pub_bytes)

            server, port, thread = self._start_server(stage_dir, rem_dir)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("HEAD", "/stage.html")
                    r1 = conn.getresponse()
                    b1 = r1.read()
                    self.assertEqual(r1.status, 200)
                    self.assertEqual(b1, b"")
                    self.assertIn("text/html", r1.getheader("Content-Type", ""))
                    self.assertEqual(r1.getheader("Accept-Ranges"), "bytes")
                    self.assertEqual(r1.getheader("Content-Length"), str(len(stage_html.encode("utf-8"))))

                    conn.request("HEAD", "/api/stage-meta")
                    r2 = conn.getresponse()
                    b2 = r2.read()
                    self.assertEqual(r2.status, 200)
                    self.assertEqual(b2, b"")
                    self.assertIn("application/json", r2.getheader("Content-Type", ""))
                    self.assertEqual(r2.getheader("Content-Length"), str(len(stage_meta.encode("utf-8"))))

                    conn.request("HEAD", "/public/sample.bin", headers={"Range": "bytes=0-1023"})
                    r3 = conn.getresponse()
                    b3 = r3.read()
                    self.assertEqual(r3.status, 206)
                    self.assertEqual(b3, b"")
                    self.assertEqual(r3.getheader("Content-Length"), "1024")
                    self.assertEqual(r3.getheader("Content-Range"), f"bytes 0-1023/{len(pub_bytes)}")
                    self.assertEqual(r3.getheader("Accept-Ranges"), "bytes")

                    conn.request("HEAD", "/public/sample.bin", headers={"Range": "bytes=99999-100000"})
                    r4 = conn.getresponse()
                    b4 = r4.read()
                    self.assertEqual(r4.status, 416)
                    self.assertEqual(b4, b"")

                    conn.request("HEAD", "/public/missing.bin")
                    r5 = conn.getresponse()
                    b5 = r5.read()
                    self.assertEqual(r5.status, 404)
                    self.assertEqual(b5, b"")
                finally:
                    conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_chunked_range_exact_bytes_and_abrupt_disconnect_keeps_server_healthy(self):
        import struct

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            stage_dir = root / "stage"
            rem_dir = root / "remotion"
            (rem_dir / "public").mkdir(parents=True)
            stage_dir.mkdir(parents=True)
            (stage_dir / "stage.html").write_text("<html></html>", encoding="utf-8")
            (stage_dir / "stage-meta.json").write_text(json.dumps({"ok": True}), encoding="utf-8")

            # >256 KB deterministic asset (2 MB so mid-stream disconnect reliably hits write loop)
            pattern = bytes((i * 31 + 7) % 251 for i in range(256))
            payload = pattern * (2 * 1024 * 1024 // len(pattern))
            asset_path = rem_dir / "public" / "large_audio.bin"
            asset_path.write_bytes(payload)

            port = remotion_stage._pick_free_port(0)
            log_path = stage_dir / "server.log"
            with log_path.open("wb") as log_fh:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(INTERNAL / "remotion_stage.py"),
                        "serve",
                        "--stage-dir",
                        str(stage_dir),
                        "--remotion-dir",
                        str(rem_dir),
                        "--port",
                        str(port),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=log_fh,
                )
            try:
                meta = None
                deadline = time.time() + 10.0
                while time.time() < deadline:
                    meta = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{port}", timeout=0.5)
                    if meta and meta.get("ok"):
                        break
                    time.sleep(0.05)
                self.assertTrue(meta and meta.get("ok"), "remotion_stage serve did not start")

                # 1) Exact Range slices on >256 KB asset
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    for start, end in ((0, 1023), (131072, 196607)):
                        conn.request("GET", "/public/large_audio.bin", headers={"Range": f"bytes={start}-{end}"})
                        resp = conn.getresponse()
                        body = resp.read()
                        self.assertEqual(resp.status, 206)
                        self.assertEqual(resp.getheader("Content-Range"), f"bytes {start}-{end}/{len(payload)}")
                        self.assertEqual(resp.getheader("Content-Length"), str(end - start + 1))
                        self.assertEqual(body, payload[start : end + 1])
                finally:
                    conn.close()

                # 2) Abrupt mid-stream client disconnects (both 200 and 206)
                for req_hdrs in (
                    f"GET /public/large_audio.bin HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n",
                    f"GET /public/large_audio.bin HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nRange: bytes=0-{len(payload) - 1}\r\nConnection: close\r\n\r\n",
                ):
                    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    sock.sendall(req_hdrs.encode("ascii"))
                    sock.recv(256)
                    sock.close()

                time.sleep(0.2)

                # 3) Server remains healthy on subsequent 200 request and server.log has no tracebacks
                conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn2.request("GET", "/public/large_audio.bin")
                    resp2 = conn2.getresponse()
                    full_body = resp2.read()
                    self.assertEqual(resp2.status, 200)
                    self.assertEqual(len(full_body), len(payload))
                    self.assertEqual(full_body, payload)
                finally:
                    conn2.close()

                log_text = log_path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("Traceback", log_text, log_text)
                self.assertNotIn("BrokenPipeError", log_text, log_text)
                self.assertNotIn("ConnectionResetError", log_text, log_text)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)

    def test_serve_singleton_pid_lock_blocks_duplicate_and_recovers_stale_lock(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            stage_dir = root / "edit" / "_engineering" / "remotion-stage"
            rem_dir = root / "remotion"
            (rem_dir / "public").mkdir(parents=True)
            stage_dir.mkdir(parents=True)
            (stage_dir / "stage.html").write_text("<html></html>", encoding="utf-8")
            (stage_dir / "stage-meta.json").write_text(json.dumps({"ok": True}), encoding="utf-8")

            p1 = remotion_stage._pick_free_port(0)
            p2 = remotion_stage._pick_free_port(0)
            if p2 == p1:
                p2 = remotion_stage._pick_free_port(0)

            proc1 = subprocess.Popen(
                [
                    sys.executable,
                    str(INTERNAL / "remotion_stage.py"),
                    "serve",
                    "--stage-dir",
                    str(stage_dir),
                    "--remotion-dir",
                    str(rem_dir),
                    "--port",
                    str(p1),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.time() + 10.0
                meta = None
                while time.time() < deadline:
                    meta = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{p1}", timeout=0.5)
                    if meta and meta.get("ok"):
                        break
                    time.sleep(0.05)
                self.assertTrue(meta and meta.get("ok"), "first serve did not start")

                lock_file = stage_dir / "server.lock"
                self.assertTrue(lock_file.is_file(), "server.lock should exist while serving")
                lock_doc = json.loads(lock_file.read_text(encoding="utf-8"))
                self.assertEqual(int(lock_doc["pid"]), proc1.pid)

                # Duplicate serve for same stage_dir must fail cleanly without killing proc1
                dup = subprocess.run(
                    [
                        sys.executable,
                        str(INTERNAL / "remotion_stage.py"),
                        "serve",
                        "--stage-dir",
                        str(stage_dir),
                        "--remotion-dir",
                        str(rem_dir),
                        "--port",
                        str(p2),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertNotEqual(dup.returncode, 0, "duplicate serve should fail")
                self.assertIn(str(proc1.pid), dup.stderr + dup.stdout)
                self.assertIsNone(proc1.poll(), "original server should stay alive")

                # Clean SIGTERM stops proc1 and removes lockfile
                proc1.terminate()
                rc = proc1.wait(timeout=5)
                self.assertEqual(rc, 0)
                self.assertFalse(lock_file.exists(), "server.lock should be removed on SIGTERM")
            finally:
                if proc1.poll() is None:
                    proc1.kill()
                    proc1.wait(timeout=2)

            # Stale dead-PID lockfile must be recovered automatically
            stale_pid = 999999
            while remotion_stage._pid_alive(stale_pid):
                stale_pid += 1
            (stage_dir / "server.lock").write_text(json.dumps({"pid": stale_pid, "port": p1}), encoding="utf-8")

            p3 = remotion_stage._pick_free_port(0)
            proc3 = subprocess.Popen(
                [
                    sys.executable,
                    str(INTERNAL / "remotion_stage.py"),
                    "serve",
                    "--stage-dir",
                    str(stage_dir),
                    "--remotion-dir",
                    str(rem_dir),
                    "--port",
                    str(p3),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.time() + 10.0
                meta3 = None
                while time.time() < deadline:
                    if proc3.poll() is not None:
                        break
                    meta3 = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{p3}", timeout=0.5)
                    if meta3 and meta3.get("ok"):
                        break
                    time.sleep(0.05)
                self.assertTrue(meta3 and meta3.get("ok"), "serve failed to recover stale lock")
                lock_doc3 = json.loads((stage_dir / "server.lock").read_text(encoding="utf-8"))
                self.assertEqual(int(lock_doc3["pid"]), proc3.pid)
            finally:
                proc3.terminate()
                try:
                    proc3.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc3.kill()
                    proc3.wait(timeout=2)

    def test_serve_idle_timeout_auto_exits_releases_port_and_cleans_lockfile(self):
        self.assertEqual(remotion_stage.DEFAULT_SERVE_IDLE_TIMEOUT, 1800.0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            eng_dir = root / "edit" / "_engineering"
            stage_dir = eng_dir / "remotion-stage"
            rem_dir = root / "remotion"
            (rem_dir / "public").mkdir(parents=True)
            stage_dir.mkdir(parents=True)
            (stage_dir / "stage.html").write_text("<html></html>", encoding="utf-8")
            (stage_dir / "stage-meta.json").write_text(json.dumps({"ok": True}), encoding="utf-8")

            port = remotion_stage._pick_free_port(0)
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(INTERNAL / "remotion_stage.py"),
                    "serve",
                    "--stage-dir",
                    str(stage_dir),
                    "--remotion-dir",
                    str(rem_dir),
                    "--port",
                    str(port),
                    "--idle-timeout",
                    "0.5",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.time() + 10.0
                meta = None
                while time.time() < deadline:
                    meta = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{port}", timeout=0.5)
                    if meta and meta.get("ok"):
                        break
                    time.sleep(0.05)
                self.assertTrue(meta and meta.get("ok"), "serve did not start")

                # Write live-stage.json pointing to this server to verify cleanup on idle exit
                state_file = eng_dir / "live-stage.json"
                state_file.write_text(json.dumps({"pid": str(proc.pid), "port": port}), encoding="utf-8")

                # Active requests keep server alive past 0.5s
                for _ in range(3):
                    time.sleep(0.25)
                    alive_meta = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{port}", timeout=0.5)
                    self.assertTrue(alive_meta and alive_meta.get("ok"))
                    self.assertIsNone(proc.poll())

                # Once idle for >0.5s, watchdog exits cleanly within <2s
                rc = proc.wait(timeout=2.5)
                self.assertEqual(rc, 0)
                self.assertFalse((stage_dir / "server.lock").exists())
                self.assertFalse((stage_dir / "server.pid").exists())
                self.assertFalse(state_file.exists())

                # Port must be closed (connection refused) and re-bindable with SO_REUSEADDR
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
                    self.assertNotEqual(probe_sock.connect_ex(("127.0.0.1", port)), 0)
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("127.0.0.1", port))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)

            # Also verify VIDEO_CRAFT_SERVE_IDLE_TIMEOUT env override works without CLI flag
            port2 = remotion_stage._pick_free_port(0)
            env2 = dict(os.environ)
            env2["VIDEO_CRAFT_SERVE_IDLE_TIMEOUT"] = "0.4"
            proc2 = subprocess.Popen(
                [
                    sys.executable,
                    str(INTERNAL / "remotion_stage.py"),
                    "serve",
                    "--stage-dir",
                    str(stage_dir),
                    "--remotion-dir",
                    str(rem_dir),
                    "--port",
                    str(port2),
                ],
                env=env2,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.time() + 10.0
                meta2 = None
                while time.time() < deadline:
                    meta2 = remotion_stage.fetch_stage_meta(f"http://127.0.0.1:{port2}", timeout=0.5)
                    if meta2 and meta2.get("ok"):
                        break
                    time.sleep(0.05)
                self.assertTrue(meta2 and meta2.get("ok"), "env-override serve did not start")
                rc2 = proc2.wait(timeout=2.0)
                self.assertEqual(rc2, 0)
                self.assertFalse((stage_dir / "server.lock").exists())
            finally:
                if proc2.poll() is None:
                    proc2.kill()
                    proc2.wait(timeout=2)


@unittest.skipUnless(_have_playwright(), "needs playwright")
@unittest.skipUnless(_have_ready_runtime(), "needs bootstrapped remotion external runtime")
class RemotionLiveStageBrowserProtocolTests(unittest.TestCase):
    def test_kw1_postmessage_protocol_and_review_stage_integration(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            _write_synthetic_remotion_project(proj)

            # Check static contract (no project node_modules)
            proc_chk = subprocess.run(
                [sys.executable, str(INTERNAL / "check_live_stage.py"), str(proj), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_chk.returncode, 0, proc_chk.stdout + proc_chk.stderr)

            host = None
            try:
                # Start zero-render Remotion loopback server
                info = remotion_stage.start_or_reuse_stage(proj, proj / "remotion", port=0)
                self.assertTrue(info["ok"])
                self.assertEqual(info["engine"], "remotion")
                self.assertAlmostEqual(info["duration"], 3.0, places=2)
                self.assertFalse((proj / "remotion" / "node_modules").exists())

                # Build full review page pointing at Remotion stage
                data = build_review.build_review_data(proj, proj / "edit")
                self.assertEqual(data["media"]["liveStage"]["engine"], "remotion")
                build_review.write_review_files(proj, data)
                host = review_surface.open_review(proj, open_browser=False)

                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    try:
                        page = browser.new_page(viewport={"width": 1440, "height": 900})
                        page.goto(host["url"], wait_until="domcontentloaded")
                        page.wait_for_function(
                            "() => window.__vcLiveStage && window.__vcLiveStage.ready === true",
                            timeout=20000,
                        )
                        self.assertEqual(page.evaluate("() => document.body.dataset.stage"), "live")
                        self.assertAlmostEqual(
                            page.evaluate("() => window.__vcLiveStage.durationMs"),
                            3000.0,
                            delta=50.0,
                        )

                        # Seek to t=1.5s via bridge
                        page.evaluate("() => window.__vcLiveStage.seek(1.5)")
                        page.wait_for_timeout(300)
                        t_after_seek = page.evaluate("() => window.__vcLiveStage.currentMs")
                        self.assertAlmostEqual(t_after_seek, 1500.0, delta=120.0)
                        stage_frame = next(f for f in page.frames if "stage.html" in f.url)
                        readout = stage_frame.inner_text("#frame-readout")
                        self.assertIn("frame:45", readout)

                        # Play and wait deterministically for 200ms ticks to advance time
                        page.evaluate("() => window.__vcLiveStage.play()")
                        page.wait_for_function(
                            "(target) => Boolean(window.__vcLiveStage && window.__vcLiveStage.currentMs > target)",
                            arg=t_after_seek + 150.0,
                            timeout=5000,
                        )
                        t_during_play = page.evaluate("() => window.__vcLiveStage.currentMs")
                        self.assertGreater(t_during_play, t_after_seek + 150.0)

                        # Pause and confirm time holds steady
                        page.evaluate("() => window.__vcLiveStage.pause()")
                        page.wait_for_timeout(150)
                        t_paused_1 = page.evaluate("() => window.__vcLiveStage.currentMs")
                        page.wait_for_timeout(350)
                        t_paused_2 = page.evaluate("() => window.__vcLiveStage.currentMs")
                        self.assertAlmostEqual(t_paused_1, t_paused_2, delta=80.0)
                    finally:
                        browser.close()
            finally:
                if host is not None:
                    review_surface.review_host.stop_host(host)
                remotion_stage.stop_stage(proj)

    def test_live_playback_throttles_small_audio_drift_while_step_click_and_seek_snap_immediately(self):
        import wave
        from playwright.sync_api import sync_playwright

        def write_wav(path: Path, seconds: float = 6.0, sr: int = 16000) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(b"\x00\x00" * int(seconds * sr))

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td).resolve()
            # 6.0s (180 frames @ 30fps) so playback has room
            _write_synthetic_remotion_project(proj, duration_frames=180, step_duration_ms=3000)
            write_wav(proj / "edit" / "audio_mix.wav", seconds=6.0)
            write_wav(proj / "edit" / "_engineering" / "soundscape.wav", seconds=6.0)

            host = None
            try:
                info = remotion_stage.start_or_reuse_stage(proj, proj / "remotion", port=0)
                self.assertTrue(info["ok"])
                data = build_review.build_review_data(proj, proj / "edit")
                build_review.write_review_files(proj, data)
                host = review_surface.open_review(proj, open_browser=False)

                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    try:
                        page = browser.new_page(viewport={"width": 1440, "height": 900})
                        wav_requests = []
                        page.on("request", lambda req: wav_requests.append(req.url) if ".wav" in req.url else None)

                        page.goto(host["url"], wait_until="domcontentloaded")
                        page.wait_for_function(
                            "() => window.__vcLiveStage && window.__vcLiveStage.ready === true"
                            " && !!document.getElementById('review-audio-alt')?.getAttribute('src')"
                            " && !!document.getElementById('review-soundscape-audio')?.getAttribute('src')",
                            timeout=20000,
                        )

                        # Start live playback via real play button (user activation)
                        page.click("#btn-global-play")
                        page.wait_for_function(
                            "() => window.__vcLiveStage.currentMs > 700"
                            " && document.getElementById('review-audio-alt').readyState >= 2"
                            " && document.getElementById('review-soundscape-audio').readyState >= 2"
                            " && !document.getElementById('review-audio-alt').paused"
                            " && !document.getElementById('review-soundscape-audio').paused",
                            timeout=10000,
                        )

                        # Sync to a fresh 200ms stage tick, then introduce small drift (~0.16s behind live clock: < 0.35s, > old 0.12s)
                        page.evaluate(
                            """() => new Promise((resolve) => {
                              const alt = document.getElementById("review-audio-alt");
                              const snd = document.getElementById("review-soundscape-audio");
                              let seekLatency = 0;
                              const runInject = () => {
                                const onMsg = (ev) => {
                                  const d = ev.data;
                                  if (!d || d.kw !== 1 || d.type !== "time") return;
                                  window.removeEventListener("message", onMsg);
                                  const started = performance.now();
                                  const desiredLag = 0.16;
                                  const target = Math.max(0, Number(d.t) - desiredLag + Math.min(0.10, seekLatency));
                                  let left = 2;
                                  const done = () => {
                                    if (--left !== 0) return;
                                    const dt = (performance.now() - started) / 1000;
                                    const estDrift = (Number(d.t) + dt) - alt.currentTime;
                                    if (estDrift > 0.24 && seekLatency === 0) {
                                      seekLatency = dt;
                                      runInject();
                                    } else {
                                      resolve();
                                    }
                                  };
                                  alt.addEventListener("seeked", done, { once: true });
                                  snd.addEventListener("seeked", done, { once: true });
                                  alt.currentTime = target;
                                  snd.currentTime = target;
                                };
                                window.addEventListener("message", onMsg);
                              };
                              runInject();
                            })"""
                        )

                        # Start counting heartbeat-triggered seeking & WAV requests across ~900ms (4+ 200ms ticks)
                        wav_count_before = len(wav_requests)
                        page.evaluate(
                            """() => {
                              window.__hbAltSeeks = 0;
                              window.__hbSndSeeks = 0;
                              document.getElementById("review-audio-alt").addEventListener("seeking", () => { window.__hbAltSeeks += 1; });
                              document.getElementById("review-soundscape-audio").addEventListener("seeking", () => { window.__hbSndSeeks += 1; });
                            }"""
                        )
                        page.wait_for_timeout(900)
                        hb_seeks = page.evaluate("() => ({ alt: window.__hbAltSeeks, snd: window.__hbSndSeeks })")
                        self.assertEqual(hb_seeks["alt"], 0, f"small drift triggered alt re-seeks: {hb_seeks}")
                        self.assertEqual(hb_seeks["snd"], 0, f"small drift triggered soundscape re-seeks: {hb_seeks}")
                        self.assertEqual(len(wav_requests) - wav_count_before, 0, wav_requests[wav_count_before:])

                        # Explicit step click (S02 starts at 3.0s) must snap immediately
                        page.locator('.beat-nav-item[data-step-id="S02"]').click()
                        page.wait_for_function(
                            "() => Math.abs((document.getElementById('review-audio-alt')?.currentTime || 0) - 3.0) <= 0.35"
                            " && Math.abs((document.getElementById('review-soundscape-audio')?.currentTime || 0) - 3.0) <= 0.35",
                            timeout=3000,
                        )

                        # Explicit timeline scrubber click at 25% (1.5s) must snap immediately
                        scrubber = page.locator("#nle-track")
                        box = scrubber.bounding_box()
                        self.assertIsNotNone(box)
                        page.mouse.click(box["x"] + box["width"] * 0.25, box["y"] + box["height"] / 2)
                        page.wait_for_function(
                            "() => Math.abs((document.getElementById('review-audio-alt')?.currentTime || 0) - 1.5) <= 0.35"
                            " && Math.abs((document.getElementById('review-soundscape-audio')?.currentTime || 0) - 1.5) <= 0.35",
                            timeout=3000,
                        )

                        # Next-screen transport button calls switchToScreen(S02, true) directly and must snap audio immediately
                        page.click("#btn-next-screen")
                        page.wait_for_function(
                            "() => Math.abs((document.getElementById('review-audio-alt')?.currentTime || 0) - 3.0) <= 0.35"
                            " && Math.abs((document.getElementById('review-soundscape-audio')?.currentTime || 0) - 3.0) <= 0.35",
                            timeout=3000,
                        )
                    finally:
                        browser.close()
            finally:
                if host is not None:
                    review_surface.review_host.stop_host(host)
                remotion_stage.stop_stage(proj)


if __name__ == "__main__":
    unittest.main()
