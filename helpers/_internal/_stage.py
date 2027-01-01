"""阶段脚本的公共壳：路径解析、统一退出码、JSON 输出、下一步提示。

阶段脚本不重新实现任何制作逻辑——它只把同一阶段里原本要手敲的几条命令串起来，
并把"缺什么 / 下一步做什么"说成人话。旧命令继续可用。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

INTERNAL = Path(__file__).resolve().parent
HELPERS = INTERNAL.parent

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_PREREQ = 2


class Prereq(Exception):
    """前置条件不满足：还没到能跑这一步的时候。"""


class Failed(Exception):
    """某条被包装的命令退非零：把它的退出码原样带出去。"""

    def __init__(self, message: str, code: int = EXIT_FAIL) -> None:
        super().__init__(message)
        self.code = code


def resolve_project(value: str) -> tuple[Path, Path]:
    """项目根 → (项目根, edit)。两个都不存在时给明确的前置错误。"""
    project = Path(value).expanduser().resolve()
    if not project.is_dir():
        raise Prereq(f"项目目录不存在：{project}")
    edit = project / "edit"
    if not edit.is_dir():
        raise Prereq(f"没有编辑目录：{edit}（先建项目或确认 --project 指对了）")
    return project, edit


class Stage:
    """一次阶段动作：跑若干条既有命令，收集结果，最后统一输出。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.steps: list[dict] = []
        self.notes: list[str] = []
        self.next: str | None = None
        self.extra: dict = {}

    def run(self, tool: str, *args: object, allow_fail: bool = False) -> int:
        target = (HELPERS / tool) if (HELPERS / tool).is_file() else (INTERNAL / tool)
        cmd = [sys.executable, str(target), *[str(a) for a in args]]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        ok = proc.returncode == 0
        self.steps.append({"tool": tool, "code": proc.returncode, "ok": ok})
        if proc.stdout:
            print(proc.stdout, end="")
        if proc.stderr:
            print(proc.stderr, end="", file=sys.stderr)
        if not ok and not allow_fail:
            raise Failed(f"{tool} 退出 {proc.returncode}", proc.returncode or EXIT_FAIL)
        return proc.returncode

    def note(self, text: str) -> None:
        self.notes.append(text)
        print(f"  · {text}")

    def finish(self, action: str, as_json: bool) -> int:
        payload = {
            "stage": self.name,
            "action": action,
            "ok": True,
            "steps": self.steps,
            "notes": self.notes,
            "next": self.next,
            **self.extra,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        elif self.next:
            print(f"  → 下一步：{self.next}")
        return EXIT_OK


def report_error(stage_name: str, action: str, exc: Exception, as_json: bool,
                 code: int) -> int:
    if as_json:
        print(json.dumps({"stage": stage_name, "action": action, "ok": False,
                          "error": str(exc), "exit": code}, ensure_ascii=False, indent=2))
    else:
        print(f"✗ {stage_name} / {action}：{exc}", file=sys.stderr)
    return code


_TOKENS_PLACEHOLDER = "/*__WORKBENCH_TOKENS__*/"
_TOKENS_BEGIN = "/*===WORKBENCH_TOKENS_BEGIN===*/"
_TOKENS_END = "/*===WORKBENCH_TOKENS_END===*/"


def inline_review_receipts(template_html: str) -> str:
    script = Path(__file__).resolve().parents[2] / "visual/assets/review-receipts.js"
    return template_html.replace("/* INLINE_REVIEW_RECEIPTS */", script.read_text(encoding="utf-8"), 1)


def inline_workbench_tokens(template_html: str, tokens_css: str) -> str:
    """Inline canonical workbench-tokens.css verbatim and validate <style> braces/parens."""
    stripped_tokens = tokens_css.rstrip()
    payload = f"{_TOKENS_BEGIN}\n{stripped_tokens}\n{_TOKENS_END}"
    if _TOKENS_BEGIN in template_html and _TOKENS_END in template_html:
        start = template_html.index(_TOKENS_BEGIN)
        stop = template_html.index(_TOKENS_END) + len(_TOKENS_END)
        out = template_html[:start] + payload + template_html[stop:]
    elif _TOKENS_PLACEHOLDER in template_html:
        out = template_html.replace(_TOKENS_PLACEHOLDER, payload, 1)
    else:
        raise ValueError("模板缺少 WORKBENCH_TOKENS 注入占位符")
    styles = re.findall(r"<style[^>]*>(.*?)</style>", out, flags=re.S | re.I)
    if not styles:
        raise ValueError("页面里没有 <style> 块")
    for css in styles:
        if css.count("(") != css.count(")") or css.count("{") != css.count("}"):
            raise ValueError(
                f"内联 workbench-tokens.css 后 <style> 括号不配对：( {css.count('(')} / ) {css.count(')')}，"
                f"{{ {css.count('{')} / }} {css.count('}')}"
            )
    if "--wb-canvas" not in out:
        raise ValueError("内联后缺少 --wb-canvas 令牌")
    if stripped_tokens and stripped_tokens[:40] not in out:
        raise ValueError("工作台令牌表内联不完整")
    return out
