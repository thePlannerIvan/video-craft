#!/usr/bin/env python3
"""`frame` —— 画框几何真源解析（canvas / personSlot / captionSafe / stage）。

用法：
    python3 helpers/frame.py resolve [<project>] [--tokens <frame.json>] [--json]

退出码：0 = 成功；1 = token 读写或格式问题；2 = 用法错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_internal"))
from _geometry import resolve_project_frame


class FrameError(Exception):
    """token 文件读写或格式问题，退出码 1。"""


def _cmd_resolve(args: argparse.Namespace) -> int:
    token_doc = None
    if args.tokens:
        tok_path = Path(args.tokens).expanduser()
        if not tok_path.is_file():
            raise FrameError(f"读不到 token 文件 {tok_path}")
        try:
            loaded = json.loads(tok_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FrameError(f"token 解析失败 {tok_path}：{exc}") from exc
        if not isinstance(loaded, dict):
            raise FrameError(f"token 顶层必须是对象：{tok_path}")
        token_doc = loaded
    proj = Path(args.project).expanduser().resolve() if args.project else None
    try:
        geo = resolve_project_frame(proj, frame_tokens=token_doc)
    except ValueError as exc:
        raise FrameError(str(exc)) from exc
    print(json.dumps(geo, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="frame.py",
        description="画框几何真源解析（canvas / personSlot / captionSafe / stage）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    resolve = sub.add_parser("resolve", help="按单一真源解析画布、人物孔位与字幕安全区")
    resolve.add_argument("project", nargs="?", default=None, help="<project> 目录（可选）")
    resolve.add_argument("--tokens", default=None, help="显式画框 token / frame.json")
    resolve.add_argument("--json", action="store_true", help="输出 JSON（默认即 JSON）")
    resolve.set_defaults(func=_cmd_resolve)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FrameError as exc:
        print(f"frame: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
