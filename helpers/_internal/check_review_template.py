#!/usr/bin/env python3
"""Static guardrail for the Bento Studio visual review-page template.

Checks (S1-S12)
---------------
  S1  舞台选择函数不得把调用方传进来的参数改写掉
  S2  标记里每个可交互的 `id` 都必须在脚本里被引用
  S3  标记里仅保留双舞台与静态回退（零旧 SVG 动效引擎与 HyperFrames 壳）
  S4  每次非必需 `review.readText(...)` 都必须带 `{ optional: true }`
  S5  字幕不得在匹配不到当前句时退回整屏字幕
  S6  点一屏的分支里，seek 后必须驱动播放
  S7  标记里不得出现未定义的自定义元素（零空壳）
  S8  舞台提升必须在初始化 IIFE 之外也被调用一次
  S9  D1 顶层授权载荷与普通反馈完全分账，且键盘事件带 IME `isComposing` 护栏
  S10 严格遵守 Bento 令牌、Video Craft 印记、三级圆角/五级字阶与零旧控件/零工程术语
  S11 音频 A/B 与画面声景试听（#btn-broll-bed / #review-soundscape-audio）接线完整
  S12 横竖屏/安全区、聚焦静默暂停锁时与 D3 可达性跨模式切换接线完整

Usage
-----
    check_review_template.py
    check_review_template.py --template PATH
    check_review_template.py --json
    check_review_template.py --prove
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from urllib.parse import unquote
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEMPLATE = SKILL_ROOT / "visual/assets/review-page-template.html"
TOKENS_PATH = SKILL_ROOT / "assets/workbench-tokens.css"

STAGE_WRAPS = ["live-stage-wrap", "composite-player-wrap", "static-stage-wrap"]
FALLBACK_STAGE = "static-stage-wrap"
FRAMEWORK_ELEMENTS: set[str] = set()
REQUIRED_READS = {"REVIEW_SURFACE_REL", "TIMELINE_REL"}


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return text


def _strip_all_comments(text: str) -> str:
    """Strip HTML comments and JS/CSS comments outside string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_quote: str | None = None
    while i < n:
        ch = text[i]
        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            i = n if end < 0 else end + 3
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            end = text.find("\n", i + 2)
            i = n if end < 0 else end
            continue
        if ch in ('"', "'", "`"):
            in_quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _balanced_body(html: str, open_brace: int) -> str:
    depth = 0
    for i in range(open_brace, len(html)):
        ch = html[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return html[open_brace + 1:i]
    return html[open_brace + 1:]


def _visible_html_and_string_literals(stripped: str) -> list[str]:
    chunks: list[str] = []
    no_blocks = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", stripped, flags=re.S | re.I)
    for txt in re.findall(r">([^<]+)<", no_blocks):
        t = txt.strip()
        if t:
            chunks.append(t)
    _rel_path_re = re.compile(r"^(?:\.\./)?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.\-${}]+)+$")
    for script in re.findall(r"<script\b[^>]*>(.*?)</script>", stripped, flags=re.S | re.I):
        for m in re.finditer(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`', script, flags=re.S):
            val = m.group(0)[1:-1]
            if _rel_path_re.match(val):
                continue
            chunks.append(val)
    return chunks


def s1_stage_function_keeps_its_argument(html: str) -> list[str]:
    out = []
    matches = list(re.finditer(r"function\s+setStageViewMode\s*\(\s*(\w+)\s*\)\s*\{", html))
    if not matches:
        return ["找不到 setStageViewMode() 函数"]
    for m in matches:
        param = m.group(1)
        body = _balanced_body(html, m.end() - 1)
        for hit in re.finditer(rf'(?m)^\s*{re.escape(param)}\s*=\s*(".*?"|\'.*?\')\s*;', body):
            line = body[:hit.start()].count("\n") + 1
            out.append(f"setStageViewMode() 第 {line} 行把参数 {param} 改写成了字面量 {hit.group(1)}")
    return out


def s2_buttons_are_wired(html: str) -> list[str]:
    out = []
    for m in re.finditer(r"<button[^>]*>", html):
        tag = m.group(0)
        idm = re.search(r'\bid="([^"]+)"', tag)
        if not idm:
            continue
        el = idm.group(1)
        if html.count(f'"{el}"') > 1 or html.count(f"'{el}'") > 0:
            continue
        rest = html.replace(tag, "", 1)
        hooks = [h for h in re.findall(r'\b(data-[a-z0-9-]+)=', tag) if h != "data-tip"]
        if any(re.search(rf'\b{re.escape(hook)}\b', rest) for hook in hooks):
            continue
        out.append(f'<button id="{el}"> 在脚本里未被引用，也未挂载被监听的 data-* 钩子')
    return out


def s3_dual_stage_clean_and_safe_default(html: str) -> list[str]:
    out: list[str] = []
    stripped = _strip_all_comments(html)
    for legacy in ("svg-stage-wrap", "svg-stage-host", "hyperframes-player", "VideoCraftAnimEngine", "svg-anim-engine"):
        if legacy in stripped:
            out.append(f"模板仍残留已退役旧舞台标识 `{legacy}`")
    visible = [s for s in STAGE_WRAPS if re.search(rf'id="{re.escape(s)}"(?![^>]*\bhidden\b)', html)]
    if len(visible) != 1:
        out.append(f"标记里可见舞台有 {len(visible)} 块（{'、'.join(visible) or '无'}）；必须恰好 1 块")
    elif visible[0] != FALLBACK_STAGE:
        out.append(f"标记默认可见舞台是 {visible[0]}，安全零数据回退必须是 {FALLBACK_STAGE}")
    for req_wrap in ("live-stage-wrap", "composite-player-wrap"):
        if f'id="{req_wrap}"' not in html:
            out.append(f"缺少双舞台容器 #{req_wrap}")
    return out


def s4_reads_are_optional(html: str) -> list[str]:
    out = []
    for m in re.finditer(r"review\.readText\(([^;]{0,200}?)\)", html):
        args = m.group(1)
        if "optional" in args:
            continue
        target = args.split(",")[0].strip()
        if target in REQUIRED_READS:
            continue
        out.append(f"review.readText({target[:60]}…) 缺少 {{ optional: true }}")
    return out


def s5_subtitle_no_whole_step_fallback(html: str) -> list[str]:
    out = []
    if re.search(r"if\s*\(\s*!\s*matchedText\s*&&\s*\w+\s*\)", html):
        out.append("字幕更新器里存在匹配不到时退回 st.caption 的分支")
    if "captions.length" not in html:
        out.append("字幕更新器缺少 captions.length 判断")
    return out


def s6_step_click_plays(html: str) -> list[str]:
    m = re.search(r"async\s+function\s+selectAndPlayStep\s*\([^)]*\)\s*\{", html)
    if not m:
        return ["找不到分屏点击播放函数 selectAndPlayStep()"]
    body = _balanced_body(html, m.end() - 1)
    if "compVid.currentTime" in body and "compVid.play()" not in body:
        return ["selectAndPlayStep() seek 了成片播放器却未调用 compVid.play()"]
    if "liveStage.seek" in body and "liveStage.play()" not in body:
        return ["selectAndPlayStep() seek 了实时预览舞台却未调用 liveStage.play()"]
    return []


def s7_no_undeclared_custom_elements(html: str) -> list[str]:
    tags = set(re.findall(r"<([a-z][a-z0-9]*-[a-z0-9-]+)[\s>/]", html))
    defined = set(re.findall(r"customElements\.define\(\s*[\"']([^\"']+)[\"']", html))
    out = []
    for tag in sorted(tags - defined - FRAMEWORK_ELEMENTS):
        out.append(f"<{tag}> 未通过 customElements.define 声明")
    return out


def s8_stage_promotion_survives_init_failure(html: str) -> list[str]:
    code = _strip_comments(html)
    if not re.search(r"function\s+promoteStage\s*\(", code):
        return ["找不到 promoteStage() 函数"]
    m = re.search(r"\(async\s*\(\)\s*=>\s*\{", code)
    if not m:
        return ["找不到初始化 async IIFE"]
    body_start = m.end() - 1
    body = _balanced_body(code, body_start)
    span = (body_start, body_start + len(body) + 2)
    calls = [mm.start() for mm in re.finditer(r"(?m)^\s*promoteStage\(\)\s*;", code)]
    if not calls:
        return ["promoteStage() 定义了但从未被调用"]
    if not [i for i in calls if not (span[0] <= i < span[1])]:
        return ["promoteStage() 只在初始化 IIFE 内部被调用"]
    return []


def s9_d1_approval_separated_and_ime_guarded(html: str) -> list[str]:
    code = _strip_all_comments(html)
    out: list[str] = []
    if 'id="btn-approve"' not in html:
        out.append("缺少顶栏导出确认按钮 #btn-approve")
    m_write = re.search(r"async\s+function\s+writeSubmissionsDoc\s*\([^)]*\)\s*\{", code)
    if not m_write:
        out.append("缺少 writeSubmissionsDoc() 提交信封写入函数")
    else:
        wbody = _balanced_body(code, m_write.end() - 1)
        if "approval" not in wbody or "records" not in wbody:
            out.append("writeSubmissionsDoc() 未同时支持顶层 approval 载荷与 records[] 数组")
    if re.search(r"records\.push\([^)]*(?:browser-approval|phase\s*:\s*[\"']approval)", code):
        out.append("D1 违规：把 browser-approval 塞进了 records[]")
    if "browser-approval" not in code or "snapshotHash" not in code or "liveSourceHash" not in code:
        out.append("D1 顶层 approval 载荷缺少 browser-approval / snapshotHash / liveSourceHash 字段")
    keydown_bodies = [
        _balanced_body(code, m.end() - 1)
        for m in re.finditer(r'addEventListener\(\s*["\']keydown["\']\s*,\s*\([^)]*\)\s*=>\s*\{', code)
    ]
    if not keydown_bodies or any(not re.search(r"e\.isComposing\s*\|\|\s*e\.keyCode\s*===\s*229", b) for b in keydown_bodies):
        out.append("存在未加中文输入法 e.isComposing || e.keyCode === 229 护栏的 keydown 监听")
    return out


LEGACY_CONTROL_IDS = (
    "view-verbatim-btn",
    "verbatim-iframe-wrap",
    "density-panel",
    "elem-edit-bar",
    "interaction-mode-group",
    "btn-play-screen",
    "btn-show-all",
    "btn-focus-toggle",
    "advanced-toggle",
    "btn-toggle-cues",
    "choreo-deck",
    "dens-submit",
    "density-on",
    "fb-type",
    "mode-overall",
    "mode-step",
    "svg-stage-wrap",
    "svg-stage-host",
    "hyperframes-player",
    "mode-cut-link",
    "mode-review-link",
    "link-visual-review",
    "wb-mode-switch",
)
ENGINEERING_SCRIPTS = (
    "live_stage.py",
    "edl_review_surface.py",
    "review_open",
    "build_review",
    "encode_transparent.py",
    "serve-review.mjs",
)
VISIBLE_JARGON_TERMS = (
    "composition",
    "recompose",
    "storyboard",
    "HyperFrames",
    "Remotion",
    "EDL",
    "VIDEO CRAFT",
    "review-core",
    "审阅桥",
    "审阅宿主",
    "宿主",
    "快照",
    "工程态",
    "成片态",
    "Agent",
)


def s10_bento_tokens_brand_radii_type_and_zero_jargon(html: str) -> list[str]:
    stripped = _strip_all_comments(html)
    out: list[str] = []

    # 1) Verbatim workbench-tokens.css presence
    if TOKENS_PATH.is_file():
        tokens_text = TOKENS_PATH.read_text(encoding="utf-8").strip()
        if tokens_text not in html and "/*__WORKBENCH_TOKENS__*/" not in html:
            out.append("模板未内联最新版 assets/workbench-tokens.css")
    if "data-ds-dark-theme" not in html or "prefers-color-scheme: dark" not in html:
        out.append("缺少双宿主暗色主题透传规则（data-ds-dark-theme / prefers-color-scheme: dark）")

    # 2) Match the standalone Video Craft icon shipped with this skill.
    icon = (SKILL_ROOT / "assets/video-craft.svg").read_text(encoding="utf-8").strip()
    mark = re.search(r'<svg class="brand-mark"[^>]*>.*?</svg>', html, re.S)
    paths = re.findall(r'<path [^>]+>', icon)
    if (not mark or 'viewBox="0 0 24 24"' not in mark[0] or 'aria-label="Video Craft"' not in mark[0]
            or not paths or re.findall(r'<path [^>]+>', mark[0]) != paths):
        out.append("顶栏缺少 Video Craft 标志或图形与产品不一致")
    favicon = re.search(r'<link rel="icon"[^>]*href="data:image/svg\+xml,([^"]+)"', html)
    if not favicon or unquote(favicon[1]) != icon:
        out.append("缺少明暗自适应 SVG data-URI favicon")

    # 3) Strict 3-level radii & 5-token type scale inside custom CSS (outside WORKBENCH_TOKENS block)
    styles = re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S | re.I)
    custom_css = "\n".join(styles)
    custom_css = re.sub(
        r"/\*===WORKBENCH_TOKENS_BEGIN===\*/.*?/\*===WORKBENCH_TOKENS_END===\*/",
        "",
        custom_css,
        flags=re.S,
    )
    custom_css_nocomments = re.sub(r"/\*.*?\*/", "", custom_css, flags=re.S)
    for bad_rad in re.findall(r"border-radius\s*:\s*([^;}{]+)", custom_css_nocomments):
        val = bad_rad.strip()
        if any(tok in val for tok in ("999px", "9999px", "5px", "4px", "2px")):
            out.append(f"自定义样式违反三级同心圆角（12/8/6px）：border-radius: {val}")
    for fs_match in re.findall(r"font-size\s*:\s*([^;}{]+)", custom_css_nocomments):
        val = fs_match.strip()
        if not val.startswith("var(--type-") and val not in ("11px", "12px", "13px", "14px", "16px"):
            out.append(f"自定义样式出现五级字阶之外的 font-size: {val}")
    if re.search(r"--wb-topbar-h\s*:", custom_css_nocomments):
        out.append("自定义样式不得覆盖规范顶栏高度 --wb-topbar-h（应直接继承 workbench-tokens.css 的 48px）")
    if re.search(r"::-webkit-scrollbar-thumb\b", custom_css_nocomments):
        out.append("自定义样式不得覆盖 workbench-tokens.css 的 ::-webkit-scrollbar-thumb")

    # 4) Zero legacy controls / scripts / visible jargon
    for token in LEGACY_CONTROL_IDS:
        if re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", stripped):
            out.append(f"模板仍包含已下线控件/样式标识 `{token}`")
    for script_name in ENGINEERING_SCRIPTS:
        if script_name in stripped:
            out.append(f"模板仍暴露内部脚本/工具名 `{script_name}`")
    visible_blob = "\n".join(_visible_html_and_string_literals(stripped))
    for term in VISIBLE_JARGON_TERMS:
        pat = rf"\b{re.escape(term)}\b" if term.isascii() else re.escape(term)
        if re.search(pat, visible_blob):
            out.append(f"模板用户可见文本或提示字符串仍含工程术语 `{term}`")
    return out


def s11_soundscape_controls_wired(html: str) -> list[str]:
    out: list[str] = []
    code = _strip_comments(html)
    for token in ('id="btn-broll-bed"', 'id="review-soundscape-audio"', 'id="btn-audio-ab"', 'id="review-audio-alt"'):
        if token not in html:
            out.append(f"缺少音频控件 {token}")
    m = re.search(r"function\s+syncAltAudioState\s*\(\s*\)\s*\{", code)
    if not m:
        out.append("缺少 syncAltAudioState() 音频同步函数")
    else:
        body = _balanced_body(code, m.end() - 1)
        if "review-soundscape-audio" not in body or "brollBedMode" not in body:
            out.append("syncAltAudioState() 未同步 #review-soundscape-audio 与 brollBedMode")
    return out


def s12_bento_layout_autopause_and_stage_badge_wired(html: str) -> list[str]:
    code = _strip_comments(html)
    out: list[str] = []
    for token in (
        'id="btn-orientation"',
        'id="btn-safe-zone"',
        'id="bento-beats"',
        'id="bento-notes"',
        'id="nle-track"',
        'id="scope-toggle"',
        'id="time-toggle"',
        'id="wb-stage-badge"',
    ):
        if token not in html:
            out.append(f"模板缺少 Bento 工作台关键元素 {token}")
    for sym in ("applyOrientation", "data-orientation", "handleFeedbackFocus", "lockFeedbackTarget", "beat-nav-body", "object-fit: contain"):
        if sym not in html:
            out.append(f"模板缺少关键状态机或自适应缩略图规则 `{sym}`")
    m_focus = re.search(r"function\s+handleFeedbackFocus\s*\(\s*\)\s*\{", code)
    if not m_focus:
        out.append("缺少 handleFeedbackFocus() 聚焦自动暂停与锁时处理")
    else:
        fbody = _balanced_body(code, m_focus.end() - 1)
        if "pauseGlobalPlayback" not in fbody or "lockFeedbackTarget" not in fbody:
            out.append("handleFeedbackFocus() 未同时执行 pauseGlobalPlayback() 与 lockFeedbackTarget()")
    return out


CHECKS = [
    ("S1", "舞台选择函数保住参数", s1_stage_function_keeps_its_argument),
    ("S2", "可交互 id 都挂了事件", s2_buttons_are_wired),
    ("S3", "双舞台洁净且默认回退零数据占位", s3_dual_stage_clean_and_safe_default),
    ("S4", "非必需 readText 都是 optional", s4_reads_are_optional),
    ("S5", "字幕不退回整屏", s5_subtitle_no_whole_step_fallback),
    ("S6", "点一屏即播", s6_step_click_plays),
    ("S7", "没有未定义自定义元素", s7_no_undeclared_custom_elements),
    ("S8", "舞台提升不依赖初始化成败", s8_stage_promotion_survives_init_failure),
    ("S9", "D1 顶层授权分账与 IME 护栏", s9_d1_approval_separated_and_ime_guarded),
    ("S10", "Bento 令牌、品牌印记、圆角字阶与零工程词", s10_bento_tokens_brand_radii_type_and_zero_jargon),
    ("S11", "音频 A/B 与画面声景接线完整", s11_soundscape_controls_wired),
    ("S12", "Bento 布局、聚焦静默暂停锁时与阶段标签", s12_bento_layout_autopause_and_stage_badge_wired),
]


def _proof_s1(h):
    return h.replace("function setStageViewMode(mode) {",
                     'function setStageViewMode(mode) {\n      mode = "composite";', 1)


def _proof_s2(h):
    return re.sub(r'(<button[^>]*\bid=")btn-safe-zone(")',
                  r"\1btn-a-button-nobody-wires\2", h, count=1)


def _proof_s3(h):
    return re.sub(r'(id="(?:live-stage-wrap|composite-player-wrap)")\s+hidden', r"\1", h)


def _proof_s4(h):
    return h.replace("review.readText(DRAFT_REL, { optional: true })",
                     "review.readText(DRAFT_REL)", 1)


def _proof_s5(h):
    return h.replace("function updateStageSubtitle(st, curTimeSec) {",
                     "function updateStageSubtitle(st, curTimeSec) {\n"
                     '      let matchedText = "";\n'
                     '      if (!matchedText && st) { matchedText = st.caption || ""; }', 1)


def _proof_s6(h):
    m = re.search(r"async\s+function\s+selectAndPlayStep\s*\([^)]*\)\s*\{", h)
    if not m:
        return h
    body = _balanced_body(h, m.end() - 1)
    if "compVid.play()" not in body:
        return h
    stripped = body.replace("compVid.play()", "/*play removed*/")
    return h[:m.end() - 1] + "{" + stripped + "}" + h[m.end() - 1 + len(body) + 2:]


def _proof_s7(h):
    return h.replace("</body>", "<undefined-preview></undefined-preview>\n</body>", 1)


def _proof_s8(h):
    i = h.find("\n  promoteStage();\n")
    if i < 0:
        return h
    return h[:i] + "\n" + h[i + len("\n  promoteStage();\n"):]


def _proof_s9(h):
    return h.replace("e.isComposing || e.keyCode === 229", "false /*ime guard removed*/", 1)


def _proof_s10(h):
    return h.replace(
        "</body>",
        '<button type="button" id="view-verbatim-btn">逐字剪辑</button>\n'
        '<script>console.log("live_stage.py");</script>\n</body>',
        1,
    )


def _proof_s11(h):
    return h.replace('id="review-soundscape-audio"', 'id="review-soundscape-removed"', 1)


def _proof_s12(h):
    return h.replace('id="btn-orientation"', 'id="btn-orientation-removed"', 1)


PROOFS = {
    "S1": _proof_s1,
    "S2": _proof_s2,
    "S3": _proof_s3,
    "S4": _proof_s4,
    "S5": _proof_s5,
    "S6": _proof_s6,
    "S7": _proof_s7,
    "S8": _proof_s8,
    "S9": _proof_s9,
    "S10": _proof_s10,
    "S11": _proof_s11,
    "S12": _proof_s12,
}


def check_template(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    results = []
    for code, title, fn in CHECKS:
        findings = fn(html)
        results.append({"code": code, "title": title, "ok": not findings, "findings": findings})
    return {"template": str(path), "checks": results, "failed": sum(1 for r in results if not r["ok"])}


def prove() -> int:
    html = DEFAULT_TEMPLATE.read_text(encoding="utf-8")
    by_code = {code: fn for code, _t, fn in CHECKS}
    print(f"反空洞自证：把 {len(PROOFS)} 个历史缺陷逐个打回去，看对应检查是否响")
    vacuous = []
    for code, mutate in PROOFS.items():
        mutated = mutate(html)
        if mutated == html:
            vacuous.append((code, "缺陷没打回去（锚点对不上），这条自证是空的"))
            continue
        fired = bool(by_code[code](mutated))
        print(f"  {'✓' if fired else '✗'} {code} {'响' if fired else '没响'}")
        if not fired:
            vacuous.append((code, "把缺陷打回去之后检查仍然通过 —— 这条检查抓不住它"))
    if vacuous:
        print("\n✗ 有检查是空洞的：")
        for code, why in vacuous:
            print(f"   {code}: {why}")
        return 1
    print(f"\n✓ {len(PROOFS)} 条检查都能被对应的缺陷触发（没有一条是永远不会失败的判据）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--prove", action="store_true")
    args = ap.parse_args()

    if args.prove:
        return prove()

    path = Path(args.template)
    if not path.is_file():
        print(f"✗ no template at {path}", file=sys.stderr)
        return 2

    report = check_template(path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"审阅面模板静态检查：{path}")
        for r in report["checks"]:
            if r["ok"]:
                print(f"  ✓ {r['code']} {r['title']}")
            else:
                print(f"  ✗ {r['code']} {r['title']}")
                for f in r["findings"]:
                    print(f"      · {f}")
        print(f"\n{report['failed']} 项不通过")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
