#!/usr/bin/env python3
"""`审阅` —— 一条命令把工程变成**能给人看的**页面，不绿不放行。

它藏起来的是四件零件 + 两道门禁
--------------------------------
旧流程要调用者自己拼：`check_live_stage.py` → `live_stage.py` → `build_review.py` →
`review_surface.py` →（可选）`review_inbox.py`。拿到手的是一堆输出，而不是"能给人看"的结果：
2026-10-21 那份页面**能提交反馈、但看不到画面、也没有声音**，为了让人听到声音，只能另写
一个原生播放器页面绕过它。这里把那件事收进模块。

接口（只有这一个）
------------------
    python3 helpers/review.py <project> [--open|--no-open] [--no-live] [--json]

它保证（否则退出非 0 并指出该修哪一层）：
1. 实时预览桥契约通过（`check_live_stage.py`，退 0）；
2. 审阅面构建完成，并给出 surface 绝对路径（有 `review_open` 插件时直接交给它，没有就起本地宿主）；
3. **运行时判据通过**（`check_review_playable.py`）：挂上哪条播放通道、时间轴真的构建了、
   时长相符、能 seek 出画面、有声音且未静音。

两个"分层失败"的设计：静态契约红 → 修 Remotion 工程；运行时红 → 修审阅装配/媒体通道。
调用者不需要知道这件事由五个脚本完成。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HELPERS = Path(__file__).resolve().parent
INTERNAL = HELPERS / "_internal"
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(INTERNAL))


def _free_port() -> int:
    """挑一个空闲端口，避开"三条片都挤在默认端口、同 id 互相顶掉"。"""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _expected_duration(project: Path, *, fresh_snapshot: bool = False) -> float | None:
    from _paths import timeline_file, timeline_span_ms
    timeline = timeline_file(project / "edit")
    if timeline is not None:
        span = timeline_span_ms(timeline)
        if span is not None and span > 0:
            return span / 1000
    if not fresh_snapshot:
        return None
    path = project / "review" / "review_data.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            ms = data.get("totalDurationMs")
            if isinstance(ms, (int, float)) and ms > 0:
                return float(ms) / 1000.0
        except json.JSONDecodeError:
            pass
    return None


def _run(args: list[str], expect_ok: bool = True) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, *args], capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    if expect_ok and proc.returncode != 0:
        return proc.returncode, out
    return proc.returncode, out


def _json_tail(text: str) -> dict:
    start = text.find("{")
    while start != -1:
        try:
            return json.loads(text[start:])
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
    return {}


# 时长相容性检查，不承担工程身份判定；身份由 live_stage 的路由核验证据提供。
# 用 2s 而不是 0.5s，是因为同一份工程的 Remotion 舞台时长与 timeline 允许有小漂移
# （V2 实测 354.85 vs 354.10 = 0.75s）；真正的"端错工程"是十几秒级（V1 367.61 vs V2 354.10）。
SAME_PROJECT_TOLERANCE = 2.0
# 超过这个差值就值得警告（不是错工程，但会让交付核验对不上）
DRIFT_WARN = 0.5


def _same_project(expected: float | None, served: float | None,
                  tolerance: float = SAME_PROJECT_TOLERANCE) -> bool | None:
    """时长是否相容（None=缺证据），不证明工程身份。"""
    if expected is None or served is None:
        return None
    return abs(served - expected) <= tolerance


def _served_timeline_duration(stage_url: str, *, info: dict | None = None) -> float | None:
    """从 Remotion 实时预览桥服务端元数据读时长。"""
    import urllib.request
    if info and info.get("engine") == "remotion":
        if isinstance(info.get("duration"), (int, float)) and info["duration"] > 0:
            return float(info["duration"])
        srv = info.get("serverUrl")
        if srv:
            try:
                with urllib.request.urlopen(srv.rstrip("/") + "/api/stage-meta", timeout=4) as resp:
                    meta = json.loads(resp.read().decode("utf-8"))
                    if isinstance(meta.get("duration"), (int, float)) and meta["duration"] > 0:
                        return float(meta["duration"])
            except Exception:
                pass
    return None


def _requires_live_stage(project: Path) -> bool:
    """判断工程态审阅是否需要启动 Remotion 实时预览桥。"""
    import remotion_stage
    engine, _ = remotion_stage.detect_motion_engine(project)
    if engine == "remotion":
        return True
    if (project / "recompose.json").is_file():
        return True
    for cand in (project / "storyboard.json", project / "edit" / "storyboard.json"):
        if cand.is_file():
            try:
                doc = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return False
            for shot in (doc.get("shots") or []) if isinstance(doc, dict) else []:
                if not isinstance(shot, dict):
                    continue
                if shot.get("kind") in ("motion", "model", "card-deck", "xhs") or shot.get("engine") == "remotion":
                    return True
            return False
    return False


def resolve_review_mode(project: Path, final_cut: bool = False) -> str:
    """这个工程该按哪种形态审：`recompose`（工程态）还是 `final-cut`（成片态）。

    含 Remotion (`remotion/src/Root.tsx`) 或 `storyboard.json` / `recompose.json` 的项目默认走工程态预览；
    仅含已导出成片或显式传入 `--final-cut` 时走成片态。
    """
    import remotion_stage
    engine, _ = remotion_stage.detect_motion_engine(project)
    if engine == "remotion":
        return "recompose"
    if (project / "recompose.json").is_file():
        return "recompose"
    if final_cut:
        return "final-cut"
    if (project / "storyboard.json").is_file() or (project / "edit" / "storyboard.json").is_file():
        return "recompose"
    print("✗ 这个工程既没有 remotion/src/Root.tsx、recompose.json 也没有 storyboard.json —— "
          "审阅面只支持工程态预览或成片态（final-cut）。", file=sys.stderr)
    print(f"  · 有 recompose 工程：先跑 python3 helpers/_internal/recompose_plan.py init {project}", file=sys.stderr)
    print("  · 有统一执行分镜：先跑 python3 helpers/film.py init " + str(project), file=sys.stderr)
    print("  · 只有渲好的成片：加 --final-cut 再跑（成片态审阅不要求工程态）", file=sys.stderr)
    raise SystemExit(2)


def _has_review_open_bridge() -> bool:
    """在不触发模块初始化或 notify() 的前提下探测是否存在 review_open_bridge。"""
    if "review_open_bridge" in sys.modules:
        return sys.modules["review_open_bridge"] is not None
    try:
        return importlib.util.find_spec("review_open_bridge") is not None
    except ValueError:
        return True


def _import_review_host():
    from lib.planners_modules import resolve_module
    lib_dir = str(resolve_module("planners-review-core") / "scripts" / "lib")
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)
    import review_host
    return review_host


def _probe_host_alive(surface: Path):
    try:
        return _import_review_host().host_alive(surface)
    except Exception:
        return None


def _stop_orphan_probe_host(surface: Path) -> None:
    try:
        rh = _import_review_host()
        state = rh.host_state(surface)
        if state:
            rh.stop_host(state)
    except Exception:
        pass


def review(project: Path, open_surface: bool = True, live: bool = True,
           as_json: bool = False, port: int | None = None,
           build_mode: str = "recompose") -> int:
    steps: list[dict] = []

    def step(name: str, ok: bool, detail: str, fix_layer: str = "") -> bool:
        steps.append({"step": name, "ok": ok, "detail": detail, "fix": fix_layer})
        if not as_json:
            print(f"{'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail else ""))
        return ok

    def stop() -> int:
        print(json.dumps({"ok": False, "steps": steps, "failed": steps[-1] if steps else None,
                          "next": "按失败步骤的 fix 修复后重建工程审阅"}, ensure_ascii=False, indent=1))
        return 1

    info = {}
    import remotion_stage
    detected_engine, detected_dir = remotion_stage.detect_motion_engine(project)
    # 成片态或纯实拍/录屏分镜（无 Remotion 动效）直接跳过实时预览桥，构建工程合成审阅面。
    live = bool(live) and build_mode == "recompose" and _requires_live_stage(project)
    # 1) 静态契约 + 统一画面质量体检
    if live:
        code, out = _run([str(INTERNAL / "check_live_stage.py"), str(project)])
        if not step("实时预览桥契约（静态）", code == 0, out.strip().splitlines()[-1] if out.strip() else "",
                    "remotion/src：入口定义与共享运行环境需就绪"):
            if not as_json:
                print("\n".join(out.strip().splitlines()[-8:]))
            return stop()
        if detected_engine == "remotion" and (INTERNAL / "remotion_gates.py").is_file():
            qcode, qout = _run([str(INTERNAL / "remotion_gates.py"), str(project), "--only", "typecheck,sync", "--json"])
            qinfo = _json_tail(qout)
            qerrs = qinfo.get("errors") or []
            qdetail = "；".join(str(e) for e in qerrs[:3]) or (qout.strip().splitlines()[-1] if qout.strip() else "ok")
            qok = qcode == 0 and (qinfo.get("ok") is not False)
            if not step("构建期静态与分镜门禁", qok, "ok" if qok else qdetail,
                        "helpers/_internal/remotion_gates.py --only typecheck,sync"):
                if not as_json and qout.strip():
                    print("\n".join(qout.strip().splitlines()[-8:]))
                return stop()
        use_port = port or _free_port()
        stage_args = [str(INTERNAL / "live_stage.py"), str(project), "--json", "--port", str(use_port)]
        code, out = _run(stage_args)
        info = _json_tail(out)
        if not step("编译服务", code == 0 and info.get("ok", False),
                    f"port={use_port} stageUrl={info.get('stageUrl', '')}", "live_stage.py 的报错原文"):
            if not as_json:
                print(out.strip().splitlines()[-6:])
            return stop()

        identity = info.get("identity") or {}
        expected_root = str((detected_dir or (project / "remotion")).resolve())
        ours = (identity.get("verified") is True
                and identity.get("projectRoot") == str(project.resolve())
                and identity.get("remotionRoot") == expected_root)
        if not step("工程路由身份", ours, json.dumps(identity, ensure_ascii=False),
                    "live_stage.py：重新证明当前工程的编译路由；时长相同不证明身份"):
            return stop()

    # 2) 构建审阅面
    build_args = [str(INTERNAL / "build_review.py"), str(project), "--mode", "auto", "--slices", "off"]
    if build_mode == "final-cut":
        build_args.append("--final-cut")
    code, out = _run(build_args)
    built = (project / "review" / "index.html").is_file()
    soundscape_meta = None
    data_path = project / "review" / "review_data.json"
    if code == 0 and built and data_path.is_file():
        try:
            soundscape_meta = (json.loads(data_path.read_text(encoding="utf-8")).get("media") or {}).get("soundscape")
        except (OSError, ValueError):
            soundscape_meta = None
    build_detail = "review/index.html" + ("（含画面声景试听）" if soundscape_meta else "")
    if not step("审阅面构建", code == 0 and built, build_detail,
                "build_review.py（看它报的 mediaNotes / 缺的输入）"):
        if not as_json:
            print("\n".join(out.strip().splitlines()[-10:]))
        return stop()

    # Only a successful build may supply snapshot duration; never read last round's snapshot.
    try:
        expect = _expected_duration(project, fresh_snapshot=True)
    except (OSError, ValueError) as exc:
        step("当前时间依据", False, str(exc), "_paths / timeline：统一采用版后重建")
        return stop()
    if live:
        served = _served_timeline_duration(info.get("stageUrl", ""), info=info)
        compatible = _same_project(expect, served)
        if not step("当前工程时长", compatible is True,
                    f"当前={expect}s，编译路由={served}s", "当前 timeline / Remotion 舞台元数据时长；缺证据不能放行"):
            return stop()
        drift = abs(served - expect)
        if not step("画面源码与时间轴一致", drift <= DRIFT_WARN,
                    f"差 {drift:.3f}s", "更新源码时间绑定后重建，不改字幕时间掩盖漂移"):
            return stop()

    # 3) surface：有插件交给 review_open，没有就起本地宿主
    code, out = _run([str(INTERNAL / "review_surface.py"), str(project), "--surface-only"])
    surface = (project / "review" / "review-surface.json")
    if not step("surface 契约", code == 0 and surface.is_file(), str(surface),
                "review_surface.py 的校验报错"):
        if not as_json:
            print("\n".join(out.strip().splitlines()[-8:]))
        return stop()

    # 4) 运行时判据：这页到底能不能给人看
    will_use_local_host = bool(open_surface and not _has_review_open_bridge())
    pre_existing_host = _probe_host_alive(surface) if will_use_local_host else None
    playable_args = [str(INTERNAL / "check_review_playable.py"), str(project), "--quiet"]
    if will_use_local_host:
        playable_args.append("--keep-host")
    code, out = _run(playable_args)
    detail = ""
    verdict = _json_tail(out)
    playable = (code == 0 and verdict.get('ok') is True
                and verdict.get('channel') in ('live', 'speaker', 'composite')
                and isinstance(verdict.get('checks'), list) and bool(verdict['checks'])
                and all(c.get('ok') is True for c in verdict['checks'])
                and verdict.get('failures') == [])
    if verdict:
        fails = verdict.get("failures") or []
        detail = f"channel={verdict.get('channel')}；" + (
            "全部通过" if playable else "；".join(f["name"] for f in fails[:3]))
    step("运行时判据（能播 / 有画面 / 有声音）", playable, detail,
         "看上一行的 layer 提示：Remotion 工程或审阅装配")
    if not playable:
        if will_use_local_host and pre_existing_host is None:
            _stop_orphan_probe_host(surface)
        if not as_json:
            print("\n".join(l for l in out.splitlines() if l.startswith(("✗", "  ")))[:2000])
        return stop()

    # 5) 交付给人
    if open_surface:
        try:
            from review_open_bridge import notify  # 可选：DSH 侧栏
            notify(surface)
            host = "DSH 侧栏（review_open）"
        except Exception:
            code, out = _run([str(INTERNAL / "review_surface.py"),
                              str(project), "--no-open", "--port", "0"])
            info = _json_tail(out)
            host = info.get("url") or info.get("path") or "本地宿主"
    else:
        host = "（--open 关掉了，surface 已就绪）"

    result = {
        "ok": True,
        "surface": str(surface),
        "host": host,
        "channel": (verdict or {}).get("channel"),
        "soundscape": soundscape_meta,
        "steps": steps,
        "next": "把 surface 交给 review_open（有插件）或打开 host；作者提交后跑 review_inbox.py 收件",
    }
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    open_grp = parser.add_mutually_exclusive_group()
    open_grp.add_argument("--open", dest="open_surface", action="store_true",
                          help="构建后起本地宿主或交给 review_open（默认行为）")
    open_grp.add_argument("--no-open", dest="open_surface", action="store_false",
                          help="只准备 surface，不起宿主、不交给 review_open")
    parser.set_defaults(open_surface=True)
    parser.add_argument("--no-live", dest="live", action="store_false",
                        help="跳过实时预览桥（成片/预览通道项目用）")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--port", type=int, default=None,
                        help="编译服务端口；默认自动挑空闲端口。三条片共用同一 project id，"
                             "挤在默认端口会互相顶掉（会把 A 片的画面当 B 片交出去）")
    parser.add_argument("--final-cut", action="store_true",
                        help="成片态审阅：项目只有渲好的成片（没有 Remotion / recompose）")
    args = parser.parse_args(argv)
    project = args.project.expanduser().resolve()
    build_mode = resolve_review_mode(project, final_cut=args.final_cut)
    return review(project, args.open_surface, args.live,
                  args.json, args.port, build_mode=build_mode)


if __name__ == "__main__":
    raise SystemExit(main())
