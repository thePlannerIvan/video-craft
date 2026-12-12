#!/usr/bin/env python3
"""静态断言：Remotion 4 工程能否进审阅面实时预览舞台（不启动浏览器）。

退出 0 = 没有 error（warning 不影响放行）；退出 1 = 至少一条 error；
退出 2 = 找不到 remotion 工程。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SKIP_DIRS = {"node_modules", ".git", "renders", "_render", ".cache"}
MAX_JS_BYTES = 4_000_000
MEDIA_SUFFIXES = {".mp4", ".mov", ".webm", ".m4a", ".mp3", ".wav", ".aac", ".png",
                  ".jpg", ".jpeg", ".webp"}
LIVE_STAGE_ASSET_MB = 4.0


class Report:
    def __init__(self, project: Path, comp: Path):
        self.project = project
        self.comp = comp
        self.checks: list[dict] = []

    def add(self, cid: str, ok: bool, detail: str, *, hint: str = "",
            level: str = "error") -> None:
        self.checks.append({"id": cid, "ok": ok, "detail": detail,
                            "hint": hint, "level": level})

    @property
    def errors(self) -> list[dict]:
        return [c for c in self.checks if not c["ok"] and c["level"] == "error"]

    @property
    def warnings(self) -> list[dict]:
        return [c for c in self.checks if not c["ok"] and c["level"] == "warning"]

    def as_dict(self) -> dict:
        return {
            "ok": not self.errors,
            "project": str(self.project),
            "composition": str(self.comp),
            "checks": self.checks,
            "errors": [c["detail"] for c in self.errors],
            "warnings": [c["detail"] for c in self.warnings],
        }


def _inspect_remotion(root: Path, remotion_dir: Path) -> Report:
    internal_dir = str(Path(__file__).resolve().parent)
    if internal_dir not in sys.path:
        sys.path.insert(0, internal_dir)
    import remotion_runtime  # noqa: E402
    import remotion_stage    # noqa: E402

    report = Report(root, remotion_dir)
    root_file = remotion_stage.find_root_file(remotion_dir)
    if root_file is None:
        report.add(
            "remotion-root",
            False,
            f"找不到 {remotion_dir / 'src' / 'Root.tsx'}：缺少 Remotion 根合成定义",
            hint="新建 remotion/src/Root.tsx 并导出 RemotionRoot（包含 <Composition>）",
        )
        return report
    report.add("remotion-root", True, f"入口 {root_file.relative_to(root).as_posix() if root_file.is_relative_to(root) else root_file}")

    entry_file = remotion_stage.find_entry_file(remotion_dir)
    if entry_file is None:
        report.add(
            "remotion-entry",
            False,
            f"找不到 {remotion_dir / 'src' / 'index.ts'}：缺少 registerRoot 入口",
            hint="创建 remotion/src/index.ts 并调用 registerRoot(RemotionRoot)",
        )
    else:
        report.add("remotion-entry", True, f"注册入口 {entry_file.relative_to(root).as_posix() if entry_file.is_relative_to(root) else entry_file}")

    root_text = root_file.read_text(encoding="utf-8", errors="ignore")
    has_comp_tag = "<Composition" in root_text
    report.add(
        "remotion-composition",
        has_comp_tag,
        "Root.tsx 已声明 <Composition>" if has_comp_tag else "Root.tsx 未声明 <Composition>",
        hint="至少注册一个 <Composition id=... durationInFrames=... fps=... width=... height=... />",
    )

    nm_inside = remotion_dir / "node_modules"
    report.add(
        "no-inproject-node-modules",
        not nm_inside.exists(),
        "项目内无 node_modules 污染" if not nm_inside.exists() else f"项目内存在 {nm_inside}：禁止在视频项目安装依赖",
        hint="移除项目内 node_modules，依赖由 helpers/remotion_runtime.py setup 统一安装在外部缓存目录",
    )

    rt = remotion_runtime.inspect_runtime()
    if not rt.get("ok"):
        if any(c.get("name") in ("node_packages", "esbuild_bundler") and not c.get("ok") for c in rt.get("checks", [])):
            remotion_runtime.ensure_runtime(auto_setup=True, skip_browser=True)
            rt = remotion_runtime.inspect_runtime()
    core_ok = all(
        c.get("ok") for c in rt.get("checks", []) if c.get("name") != "headless_browser"
    )
    report.add(
        "external-runtime",
        core_ok,
        f"外部运行壳就绪（{rt.get('runtimeHome')}）" if core_ok else f"外部运行壳未就绪：{rt.get('fixCommand')}",
        hint=str(rt.get("fixCommand") or remotion_runtime.FIX_COMMAND),
    )
    browser_ok = any(c.get("name") == "headless_browser" and c.get("ok") for c in rt.get("checks", []))
    if not browser_ok:
        probe = remotion_runtime.resolve_browser_executable()
        browser_ok = probe[0] is not None
    if browser_ok:
        report.add("headless-browser", True, "无头浏览器可用于出片与抽帧")
    else:
        report.add(
            "headless-browser",
            False,
            f"无头浏览器尚未确保（出片与抽静帧前请运行 {remotion_runtime.FIX_COMMAND}）",
            hint=str(rt.get("fixCommand") or remotion_runtime.FIX_COMMAND),
            level="warning",
        )

    big = []
    for path in sorted(remotion_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(remotion_dir).parts):
            continue
        mb = path.stat().st_size / 1e6
        if mb > LIVE_STAGE_ASSET_MB:
            big.append((path.relative_to(remotion_dir).as_posix(), mb))
    if big:
        sample = "、".join(f"{rel} {mb:.1f}MB" for rel, mb in big[:4])
        report.add(
            "media-budget",
            False,
            f"{len(big)} 个 remotion 内媒体超过实时预览舞台单件预算 {LIVE_STAGE_ASSET_MB:.0f}MB：{sample}",
            hint="建议保持公共媒体轻量或走 review/proxies/",
            level="warning",
        )
    else:
        report.add("media-budget", True, f"remotion 内媒体都在 {LIVE_STAGE_ASSET_MB:.0f}MB 单件预算内")

    return report


def inspect(project: Path, explicit: str | None = None) -> Report:
    internal_dir = str(Path(__file__).resolve().parent)
    if internal_dir not in sys.path:
        sys.path.insert(0, internal_dir)
    import remotion_stage  # noqa: E402

    p = Path(project).expanduser().resolve()
    root = p.parent if (p.name in {"remotion", "edit"} and p.parent.is_dir()) else p
    engine, target_dir = remotion_stage.detect_motion_engine(root, explicit_composition=explicit)
    if engine == "remotion" and target_dir is not None:
        return _inspect_remotion(root, target_dir)
    report = Report(root, root / (explicit or "remotion"))
    report.add("remotion-root", False, f"找不到 Remotion 入口 ({root / 'remotion' / 'src' / 'Root.tsx'})")
    return report


def print_report(report: Report) -> None:
    rel_comp = report.comp
    try:
        rel_comp = report.comp.relative_to(report.project)
    except ValueError:
        pass
    print(f"实时预览舞台契约检查 · {report.project}")
    print(f"  remotion = {rel_comp}")
    for check in report.checks:
        mark = "✓" if check["ok"] else ("!" if check["level"] == "warning" else "×")
        print(f"  {mark} {check['detail']}")
        if not check["ok"] and check.get("hint"):
            for line in str(check["hint"]).splitlines():
                print(f"      {line}")
    print()
    if report.errors:
        print(f"结论：FAIL —— {len(report.errors)} 个 error"
              + (f"，{len(report.warnings)} 个 warning" if report.warnings else ""))
    else:
        print("结论：PASS —— 可以 build_review"
              + (f"（{len(report.warnings)} 个 warning 不拦路）" if report.warnings else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="静态断言 Remotion 工程是否符合审阅面实时预览舞台契约（不启动浏览器）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 无 error；1 有 error；2 找不到 Remotion 工程。")
    ap.add_argument("project", help="项目根（也可以是 edit/ 或 remotion/）")
    ap.add_argument("--composition", default=None, help="可选 Remotion 子目录名")
    ap.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = ap.parse_args(argv)

    project = Path(args.project).expanduser()
    if not project.exists():
        print(f"✗ 项目不存在：{project}", file=sys.stderr)
        return 2
    internal_dir = str(Path(__file__).resolve().parent)
    if internal_dir not in sys.path:
        sys.path.insert(0, internal_dir)
    import remotion_stage  # noqa: E402
    eng, rem_dir = remotion_stage.detect_motion_engine(project, explicit_composition=args.composition)
    if eng != "remotion" or rem_dir is None:
        print(f"✗ 找不到 Remotion 入口 (remotion/src/Root.tsx)：{project}", file=sys.stderr)
        return 2
    report = inspect(project, args.composition)
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print_report(report)
    return 0 if not report.errors else 1


if __name__ == "__main__":
    sys.exit(main())
