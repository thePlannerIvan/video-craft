#!/usr/bin/env python3
"""Thin deterministic build-time visual quality gate for Remotion 4 and screen-demo assets.

Enforces ONLY 100% deterministic binary facts (see ADR-0005):
  - `screen-demo` / `demo-footage` asset integrity:
      DEMO_SOURCE / DEMO_IN_ASSETS / DEMO_MISSING / DEMO_UNREADABLE /
      DEMO_RANGE / DEMO_BLACK_FRAME / DEMO_SAFEZONE (declarative demo.box)
  - Remotion external font integrity & glyph coverage:
      Q5_FONT_MISSING_FILE / Q5_UNREGISTERED_FONT / Q_FONT_GLYPH_COVERAGE

Layout aesthetics, safe-zone visual breathing room, and on-screen copy semantics are
owned by multimodal Visual QA on the safe-zone contact sheet, NOT static JSX/SVG regex.

Exit codes: 0 = pass, 1 = error findings, 2 = missing project/usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import unicodedata
import zlib
from pathlib import Path

INTERNAL = Path(__file__).resolve().parent
if str(INTERNAL) not in sys.path:
    sys.path.insert(0, str(INTERNAL))

from _geometry import box_intersects, resolve_project_frame  # noqa: E402

SKIP_DIRS = {"node_modules", "_render", "renders", ".git", ".cache"}
REMOTION_SUFFIXES = {".tsx", ".ts", ".jsx", ".js", ".css", ".svg"}
REMOTION_CODE_SUFFIXES = {".tsx", ".ts", ".jsx", ".js"}
FONT_FILE_SUFFIXES = {".woff", ".woff2", ".ttf", ".otf", ".ttc"}

SYSTEM_AND_GENERIC_FONTS = {
    "sans-serif", "serif", "monospace", "cursive", "fantasy", "system-ui",
    "-apple-system", "blinkmacsystemfont", "pingfang sc", "pingfangsc-regular",
    "pingfangsc-medium", "pingfangsc-semibold", "hiragino sans gb",
    "microsoft yahei", "noto sans sc", "noto serif sc", "noto sans",
    "noto sans cjk sc", "noto serif cjk sc",
    "source han sans sc", "source han sans", "source han serif sc",
    "helvetica", "helvetica neue", "arial", "inter", "sf pro",
    "sf pro display", "sf pro text", "sf mono", "jetbrains mono",
    "menlo", "monaco", "consolas", "georgia", "times new roman",
    "inherit", "initial", "unset", "currentcolor",
}

MOTION_SHOT_KINDS = ("motion", "model", "card-deck", "xhs")
DEMO_SHOT_KINDS = ("screen-demo", "demo-footage")


def _strip_comments(text: str, suffix: str) -> str:
    """Strip block/line/XML comments while preserving string literals and JSX apostrophes."""
    if suffix in {".html", ".htm", ".svg"}:
        return re.sub(r"<!--.*?-->", "", text, flags=re.S)
    if suffix not in {".css", ".js", ".mjs", ".ts", ".tsx", ".jsx"}:
        return text

    allow_line_comments = suffix != ".css"
    out: list[str] = []
    i = 0
    n = len(text)
    in_block = False
    in_template = False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if in_block:
            if ch == "*" and nxt == "/":
                in_block = False
                out.append(" ")
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
            continue

        if in_template:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == "`":
                in_template = False
            i += 1
            continue

        if ch == "/" and nxt == "*":
            in_block = True
            i += 2
            continue

        if allow_line_comments and ch == "/" and nxt == "/":
            prev = text[i - 1] if i > 0 else ""
            if prev not in (":", "\\"):
                while i < n and text[i] != "\n":
                    i += 1
                continue

        if ch == "`" and allow_line_comments:
            in_template = True
            out.append(ch)
            i += 1
            continue

        if ch in ('"', "'"):
            # Guard against English apostrophes in raw JSX text (e.g. "It's")
            is_apostrophe = (
                ch == "'"
                and i > 0
                and i + 1 < n
                and text[i - 1].isalpha()
                and text[i + 1].isalpha()
            )
            if not is_apostrophe:
                # Single/double-quoted JS/CSS strings must terminate on the same line.
                line_end = text.find("\n", i + 1)
                if line_end == -1:
                    line_end = n
                j = i + 1
                found_close = -1
                while j < line_end:
                    c2 = text[j]
                    if c2 == "\\" and j + 1 < line_end:
                        j += 2
                        continue
                    if c2 == ch:
                        found_close = j
                        break
                    j += 1
                if found_close != -1:
                    out.append(text[i : found_close + 1])
                    i = found_close + 1
                    continue

        out.append(ch)
        i += 1

    return "".join(out)


def _collect_files(comp_dir: Path, suffixes: set[str] | None = None) -> list[Path]:
    if not comp_dir.is_dir():
        return []
    want = suffixes or REMOTION_SUFFIXES
    out: list[Path] = []
    for p in sorted(comp_dir.rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(comp_dir).parts):
            continue
        if p.name.endswith((".min.js", ".min.css")):
            continue
        if p.suffix.lower() in want:
            out.append(p)
    return out


def _resolve_remotion_dir(project: Path, comp_name: str | None) -> Path | None:
    """Return the Remotion project directory when Remotion is the active engine."""
    import remotion_stage  # noqa: E402

    if comp_name is not None:
        raw = Path(comp_name).expanduser()
        cand = (raw if raw.is_absolute() else (project / raw)).resolve()
        if remotion_stage.find_root_file(cand) is not None or (cand / "src").is_dir():
            return cand

    engine, rem_dir = remotion_stage.detect_motion_engine(project, explicit_composition=comp_name)
    if engine == "remotion" and rem_dir is not None:
        return rem_dir
    if comp_name is None:
        fallback = (project / "remotion").resolve()
        if (fallback / "src").is_dir():
            return fallback
    return None


def _ffprobe_duration(path: Path) -> float | None:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return None
    try:
        return float((proc.stdout or "").strip())
    except ValueError:
        return None


def _frame_mean_luma(path: Path, at_sec: float) -> float | None:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, at_sec):.3f}", "-i", str(path),
         "-frames:v", "1", "-vf", "scale=160:90,format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    return sum(proc.stdout) / len(proc.stdout)


def _check_demo_segments(
    project: Path, plan: dict, geo: dict, errors: list[dict], *, rem_dir: Path | None = None
) -> None:
    proj_resolved = project.resolve()
    blocked_assets: list[tuple[Path, str]] = [
        ((project / "remotion" / "public" / "assets").resolve(), "remotion/public/assets"),
    ]
    if rem_dir is not None:
        rem_assets = (rem_dir / "public" / "assets").resolve()
        if all(rem_assets != d for d, _ in blocked_assets):
            try:
                label = rem_assets.relative_to(proj_resolved).as_posix()
            except ValueError:
                label = str(rem_assets)
            blocked_assets.append((rem_assets, label))

    person = geo["person"]
    caption = geo["caption"]
    for idx, seg in enumerate(plan.get("segments") or []):
        if not isinstance(seg, dict) or seg.get("tier") != "demo-footage":
            continue
        sid = str(seg.get("id") or f"demo-{idx + 1}")
        demo = seg.get("demo")
        if not isinstance(demo, dict) or not demo.get("source"):
            errors.append({"rule": "DEMO_SOURCE", "id": sid, "detail": f"{sid}: 缺少 demo.source"})
            continue
        raw = Path(str(demo["source"])).expanduser()
        src = (raw if raw.is_absolute() else (project / raw)).resolve()
        blocked_label = next(
            (lbl for d, lbl in blocked_assets if src == d or src.is_relative_to(d)),
            None,
        )
        if blocked_label is not None:
            errors.append({
                "rule": "DEMO_IN_ASSETS",
                "id": sid,
                "detail": f"{sid}: 原录屏不得放入 {blocked_label}/: {demo['source']}",
            })
            continue
        if not src.is_file():
            errors.append({"rule": "DEMO_MISSING", "id": sid, "detail": f"{sid}: 找不到实机录屏文件 {src}"})
            continue

        in_s = float(demo.get("inSec", 0.0))
        out_s = float(demo.get("outSec", 0.0))
        src_dur = _ffprobe_duration(src)
        if src_dur is None:
            errors.append({"rule": "DEMO_UNREADABLE", "id": sid, "detail": f"{sid}: 无法读取实机录屏时长 {src}"})
            continue
        if in_s < 0 or out_s <= in_s or out_s > src_dur + 0.05:
            errors.append({
                "rule": "DEMO_RANGE",
                "id": sid,
                "detail": f"{sid}: demo 入出点越界 [{in_s:.2f}, {out_s:.2f}]s（源文件仅 {src_dur:.2f}s）",
            })
            continue

        mid = (in_s + out_s) / 2.0
        luma = _frame_mean_luma(src, mid)
        if luma is not None and luma < 6.0:
            errors.append({
                "rule": "DEMO_BLACK_FRAME",
                "id": sid,
                "detail": f"{sid}: 实机录屏片段在 {mid:.2f}s 处接近全黑 (luma={luma:.1f})",
            })

        box = demo.get("box") if isinstance(demo.get("box"), dict) else geo["stage"]
        if person["w"] > 0 and box_intersects(box, person):
            errors.append({
                "rule": "DEMO_SAFEZONE",
                "id": sid,
                "detail": f"{sid}: 实机录屏显示区域 {box} 侵入人物区 {person}",
            })
        if caption["h"] > 0 and box_intersects(box, caption):
            errors.append({
                "rule": "DEMO_SAFEZONE",
                "id": sid,
                "detail": f"{sid}: 实机录屏显示区域 {box} 侵入字幕安全区 {caption}",
            })


def _resolve_font_url(raw_url: str, source_file: Path, public_dir: Path | None) -> Path | None:
    """Resolve a local font URL from `@font-face` / `FontFace` / `staticFile` against `public/` or source dir."""
    u = raw_url.strip().split("?", 1)[0].split("#", 1)[0].strip()
    if not u or "${" in u or u.startswith(("data:", "http://", "https://")):
        return None
    if public_dir is None:
        if u.startswith("/"):
            return None
        return (source_file.parent / u).resolve()
    if u.startswith("/"):
        return (public_dir / u.lstrip("/")).resolve()
    cand = (source_file.parent / u).resolve()
    if not cand.is_file() and public_dir.is_dir() and not u.startswith(".."):
        cand = (public_dir / u.lstrip("./")).resolve()
    return cand


def _unquote_js_literal(expr: str, *, allow_interpolation: bool = False) -> str | None:
    """Unquote a single-, double-, or backtick-quoted JS string literal."""
    s = expr.strip()
    if len(s) < 2 or s[0] not in ("'", '"', "`") or s[-1] != s[0]:
        return None
    quote = s[0]
    inner = s[1:-1]
    if quote == "`" and not allow_interpolation and "${" in inner:
        return None
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt in ("'", '"', "`", "\\"):
                out.append(nxt)
                i += 2
                continue
        elif ch == quote:
            # Unescaped matching quote inside means this is a compound expression, e.g. "a" + "b".
            return None
        out.append(ch)
        i += 1
    return "".join(out)


def _iter_fontface_calls(raw: str) -> list[list[str]]:
    """Extract top-level argument lists for every `new FontFace(...)` call with balanced delimiters."""
    calls: list[list[str]] = []
    n = len(raw)
    for m in re.finditer(r"\bnew\s+FontFace\s*\(", raw):
        i = m.end()
        arg_start = i
        args: list[str] = []
        depth = 1
        quote: str | None = None
        # Stack of open brace depths for `${...}` interpolations inside template literals.
        tpl_expr_braces: list[int] = []
        closed = False

        while i < n:
            ch = raw[i]
            if quote is not None:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if quote == "`" and ch == "$" and i + 1 < n and raw[i + 1] == "{":
                    tpl_expr_braces.append(0)
                    quote = None
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue

            if ch in ("'", '"', "`"):
                quote = ch
                i += 1
                continue

            if tpl_expr_braces:
                if ch == "{":
                    tpl_expr_braces[-1] += 1
                elif ch == "}":
                    if tpl_expr_braces[-1] == 0:
                        tpl_expr_braces.pop()
                        quote = "`"
                    else:
                        tpl_expr_braces[-1] -= 1
                i += 1
                continue

            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
                if depth == 0:
                    args.append(raw[arg_start:i].strip())
                    closed = True
                    break
            elif ch == "," and depth == 1:
                args.append(raw[arg_start:i].strip())
                arg_start = i + 1
            i += 1

        if closed and len(args) >= 2:
            calls.append(args)
    return calls


def _collect_registered_fonts(
    files: list[Path],
    suffixes: set[str],
    errors: list[dict],
    *,
    public_dir: Path | None = None,
) -> tuple[set[str], list[Path]]:
    """Collect registered font families and declared local font files referenced in Remotion source."""
    registered: set[str] = set()
    declared_files: list[Path] = []
    seen_declared: set[Path] = set()

    def _record_declared(cand: Path) -> None:
        rp = cand.resolve()
        if rp not in seen_declared:
            seen_declared.add(rp)
            declared_files.append(rp)

    if public_dir is not None:
        for search_dir in (public_dir / "assets", public_dir):
            if not search_dir.is_dir():
                continue
            for fp in search_dir.rglob("*"):
                if fp.is_file() and fp.suffix.lower() in FONT_FILE_SUFFIXES:
                    stem = fp.stem.lower()
                    registered.add(stem)
                    registered.add(re.sub(r"[-_]+", " ", stem).strip())

    static_file_re = re.compile(r"\bstaticFile\s*\(\s*(['\"`])([^'\"`]+)\1\s*\)")
    font_import_re = re.compile(
        r"\bimport\s+(?:[^;'\"]+\s+from\s+)?(['\"])([^'\"]+\.(?:ttf|otf|woff2?|ttc)(?:[?#][^'\"]*)?)\1",
        re.I,
    )

    for path in files:
        suf = path.suffix.lower()
        if suf not in suffixes:
            continue
        raw = _strip_comments(path.read_text(encoding="utf-8", errors="ignore"), suf)

        for m in re.finditer(r"@font-face\s*\{([^}]*)\}", raw, re.I | re.S):
            block = m.group(1)
            fm = re.search(r"font-family\s*:\s*([^;]+)", block, re.I)
            if fm:
                fam = fm.group(1).strip().strip("\"'").lower()
                if fam:
                    registered.add(fam)
            for um in re.finditer(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", block, re.I):
                u = um.group(2).strip()
                cand = _resolve_font_url(u, path, public_dir)
                if cand is None:
                    continue
                if not cand.is_file():
                    errors.append({
                        "rule": "Q5_FONT_MISSING_FILE",
                        "file": str(path),
                        "detail": f"{path.name} @font-face 引用缺失字体文件：{u}",
                    })
                elif cand.suffix.lower() in FONT_FILE_SUFFIXES:
                    _record_declared(cand)

        for ff_args in _iter_fontface_calls(raw):
            fam_raw = _unquote_js_literal(ff_args[0])
            if fam_raw:
                fam = fam_raw.strip().lower()
                if fam:
                    registered.add(fam)
            src_arg = ff_args[1]
            src_scan = _unquote_js_literal(src_arg, allow_interpolation=True)
            if src_scan is None:
                src_scan = src_arg
            for um in re.finditer(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", src_scan, re.I):
                u = um.group(2).strip()
                cand = _resolve_font_url(u, path, public_dir)
                if cand is None:
                    continue
                if not cand.is_file():
                    errors.append({
                        "rule": "Q5_FONT_MISSING_FILE",
                        "file": str(path),
                        "detail": f"{path.name} new FontFace 引用缺失字体文件：{u}",
                    })
                elif cand.suffix.lower() in FONT_FILE_SUFFIXES:
                    _record_declared(cand)

        if public_dir is not None:
            for sf_m in static_file_re.finditer(raw):
                rel = sf_m.group(2).strip()
                clean_rel = rel.split("?", 1)[0].split("#", 1)[0].strip()
                if "${" in clean_rel or Path(clean_rel).suffix.lower() not in FONT_FILE_SUFFIXES:
                    continue
                cand = (public_dir / clean_rel.lstrip("/")).resolve()
                if not cand.is_file():
                    errors.append({
                        "rule": "Q5_FONT_MISSING_FILE",
                        "file": str(path),
                        "detail": f"{path.name} staticFile 引用缺失字体文件：{rel}",
                    })
                else:
                    _record_declared(cand)

        for imp_m in font_import_re.finditer(raw):
            rel = imp_m.group(2).strip()
            clean_rel = rel.split("?", 1)[0].split("#", 1)[0].strip()
            if not clean_rel.startswith((".", "/")):
                continue
            cand = _resolve_font_url(rel, path, public_dir)
            if cand is None:
                continue
            if not cand.is_file():
                errors.append({
                    "rule": "Q5_FONT_MISSING_FILE",
                    "file": str(path),
                    "detail": f"{path.name} import 引用缺失字体文件：{rel}",
                })
            else:
                _record_declared(cand)

    return registered, declared_files


def _validate_font_stacks(
    path: Path,
    stacks: list[str],
    registered: set[str],
    errors: list[dict],
    *,
    missing_hint: str,
) -> None:
    """Validate comma-separated font-family stacks against system/generic and registered fonts."""
    for raw_stack in stacks:
        if "${" in raw_stack:
            continue
        for item in raw_stack.split(","):
            name = item.strip().strip("\"'")
            if not name or name.startswith("var("):
                continue
            low = name.lower()
            if low not in SYSTEM_AND_GENERIC_FONTS and low not in registered:
                errors.append({
                    "rule": "Q5_UNREGISTERED_FONT",
                    "file": str(path),
                    "detail": f"{path.name} 引用未注册外部/本地字体 '{name}'（{missing_hint}）",
                })


def _load_plan_or_storyboard(project: Path) -> dict | None:
    """Load `storyboard.json` into normalized segments."""
    for rel in ("storyboard.json", "edit/storyboard.json"):
        sb_path = project / rel
        if not sb_path.is_file():
            continue
        try:
            sb = json.loads(sb_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sb = None
        if isinstance(sb, dict):
            segs = []
            for idx, shot in enumerate(sb.get("shots") or []):
                if not isinstance(shot, dict):
                    continue
                kind = str(shot.get("kind") or "talk-only")
                if kind in DEMO_SHOT_KINDS:
                    tier = "demo-footage"
                elif kind in MOTION_SHOT_KINDS or shot.get("engine") == "remotion":
                    tier = "logic-diagram"
                else:
                    tier = "talk-only"
                demo = shot.get("demo")
                if tier == "demo-footage" and not isinstance(demo, dict):
                    raw_src = shot.get("clip") or shot.get("source") or shot.get("material")
                    if raw_src:
                        demo = {
                            "source": raw_src,
                            "inSec": shot.get("clipIn") if shot.get("clipIn") is not None else shot.get("inSec", 0.0),
                            "outSec": shot.get("clipOut") if shot.get("clipOut") is not None else shot.get("outSec", 0.0),
                        }
                        if isinstance(shot.get("box"), dict):
                            demo["box"] = shot["box"]
                seg: dict = {
                    "id": str(shot.get("id") or f"shot-{idx + 1}"),
                    "tier": tier,
                    "kind": kind,
                    "startMs": int(round(float(shot.get("startSec", 0.0)) * 1000)),
                    "endMs": int(round(float(shot.get("endSec", 0.0)) * 1000)),
                }
                if isinstance(demo, dict):
                    seg["demo"] = demo
                segs.append(seg)
            return {"version": sb.get("version", "storyboard/3"), "segments": segs}

    return None


def _check_remotion_fonts(files: list[Path], rem_dir: Path, errors: list[dict]) -> list[Path]:
    public_dir = rem_dir / "public"
    registered, declared_files = _collect_registered_fonts(files, REMOTION_SUFFIXES, errors, public_dir=public_dir)

    for path in files:
        suf = path.suffix.lower()
        if suf not in REMOTION_SUFFIXES:
            continue
        raw = _strip_comments(path.read_text(encoding="utf-8", errors="ignore"), suf)
        stripped_ff = re.sub(r"@font-face\s*\{[^}]*\}", "", raw, flags=re.I | re.S)
        stacks: list[str] = []
        if suf in {".css", ".svg"}:
            stacks.extend(m.group(1) for m in re.finditer(r"font-family\s*:\s*([^;}{]+)", stripped_ff, re.I))
        stacks.extend(
            m.group(1) or m.group(2)
            for m in re.finditer(r'\b(?:font-family|fontFamily)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', stripped_ff)
            if m.group(1) or m.group(2)
        )
        stacks.extend(
            m.group(2)
            for m in re.finditer(r"\bfontFamily\s*:\s*(['\"])([^'\"]+)\1", stripped_ff)
            if m.group(2)
        )
        _validate_font_stacks(
            path,
            stacks,
            registered,
            errors,
            missing_hint="缺 @font-face 或 remotion/public/assets/ 字体文件，渲染期可能卡死",
        )
    return declared_files


def _parse_cmap_table(cmap_data: bytes) -> set[int]:
    """Parse an OpenType/TrueType `cmap` table into its set of covered Unicode codepoints."""
    if len(cmap_data) < 4:
        raise ValueError("cmap table too short")
    _version, num_tables = struct.unpack_from(">HH", cmap_data, 0)
    if 4 + num_tables * 8 > len(cmap_data):
        raise ValueError("cmap encoding records truncated")

    subtable_offsets: list[int] = []
    for idx in range(num_tables):
        platform_id, encoding_id, sub_off = struct.unpack_from(">HHI", cmap_data, 4 + idx * 8)
        is_unicode = platform_id == 0 or (platform_id == 3 and encoding_id in (1, 10))
        if is_unicode and 0 < sub_off < len(cmap_data) and sub_off not in subtable_offsets:
            subtable_offsets.append(sub_off)

    codepoints: set[int] = set()
    for sub_off in subtable_offsets:
        if sub_off + 2 > len(cmap_data):
            continue
        (fmt,) = struct.unpack_from(">H", cmap_data, sub_off)

        if fmt == 4:
            if sub_off + 14 > len(cmap_data):
                continue
            seg_count_x2 = struct.unpack_from(">H", cmap_data, sub_off + 6)[0]
            seg_count = seg_count_x2 // 2
            end_off = sub_off + 14
            start_off = end_off + seg_count_x2 + 2
            delta_off = start_off + seg_count_x2
            range_off = delta_off + seg_count_x2
            if range_off + seg_count_x2 > len(cmap_data):
                continue
            end_codes = struct.unpack_from(f">{seg_count}H", cmap_data, end_off)
            start_codes = struct.unpack_from(f">{seg_count}H", cmap_data, start_off)
            id_deltas = struct.unpack_from(f">{seg_count}h", cmap_data, delta_off)
            id_range_offsets = struct.unpack_from(f">{seg_count}H", cmap_data, range_off)
            for s_idx in range(seg_count):
                s_cp = start_codes[s_idx]
                e_cp = end_codes[s_idx]
                if s_cp == 0xFFFF and e_cp == 0xFFFF:
                    break
                delta = id_deltas[s_idx]
                r_off = id_range_offsets[s_idx]
                if r_off == 0:
                    for cp in range(s_cp, e_cp + 1):
                        if ((cp + delta) & 0xFFFF) != 0:
                            codepoints.add(cp)
                else:
                    entry_pos = range_off + s_idx * 2
                    for cp in range(s_cp, e_cp + 1):
                        gid_pos = entry_pos + r_off + (cp - s_cp) * 2
                        if gid_pos + 2 > len(cmap_data):
                            continue
                        (raw_gid,) = struct.unpack_from(">H", cmap_data, gid_pos)
                        if raw_gid != 0 and ((raw_gid + delta) & 0xFFFF) != 0:
                            codepoints.add(cp)

        elif fmt == 12:
            if sub_off + 16 > len(cmap_data):
                continue
            (num_groups,) = struct.unpack_from(">I", cmap_data, sub_off + 12)
            groups_off = sub_off + 16
            if groups_off + num_groups * 12 > len(cmap_data):
                continue
            for g_idx in range(num_groups):
                start_cp, end_cp, start_gid = struct.unpack_from(">III", cmap_data, groups_off + g_idx * 12)
                if end_cp < start_cp or end_cp > 0x10FFFF:
                    continue
                if start_gid > 0:
                    codepoints.update(range(start_cp, end_cp + 1))
                elif end_cp > start_cp:
                    codepoints.update(range(start_cp + 1, end_cp + 1))

        elif fmt == 13:
            if sub_off + 16 > len(cmap_data):
                continue
            (num_groups,) = struct.unpack_from(">I", cmap_data, sub_off + 12)
            groups_off = sub_off + 16
            if groups_off + num_groups * 12 > len(cmap_data):
                continue
            for g_idx in range(num_groups):
                start_cp, end_cp, gid = struct.unpack_from(">III", cmap_data, groups_off + g_idx * 12)
                if gid != 0 and start_cp <= end_cp <= 0x10FFFF:
                    codepoints.update(range(start_cp, end_cp + 1))

        elif fmt == 6:
            if sub_off + 10 > len(cmap_data):
                continue
            first_code, entry_count = struct.unpack_from(">HH", cmap_data, sub_off + 6)
            if sub_off + 10 + entry_count * 2 > len(cmap_data):
                continue
            gids = struct.unpack_from(f">{entry_count}H", cmap_data, sub_off + 10)
            for offset_i, gid in enumerate(gids):
                if gid != 0:
                    codepoints.add(first_code + offset_i)

        elif fmt == 0:
            if sub_off + 6 + 256 > len(cmap_data):
                continue
            for cp, gid in enumerate(cmap_data[sub_off + 6 : sub_off + 262]):
                if gid != 0:
                    codepoints.add(cp)

    return codepoints


def _extract_sfnt_cmap_at(data: bytes, font_offset: int) -> set[int]:
    if font_offset + 12 > len(data):
        raise ValueError("SFNT header truncated")
    sfnt_ver = data[font_offset : font_offset + 4]
    if sfnt_ver not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        raise ValueError(f"unsupported SFNT signature {sfnt_ver!r}")
    (num_tables,) = struct.unpack_from(">H", data, font_offset + 4)
    rec_base = font_offset + 12
    if rec_base + num_tables * 16 > len(data):
        raise ValueError("SFNT table directory truncated")
    for idx in range(num_tables):
        tag, _csum, offset, length = struct.unpack_from(">4sIII", data, rec_base + idx * 16)
        if tag == b"cmap":
            if offset + length > len(data):
                raise ValueError("cmap table out of file bounds")
            return _parse_cmap_table(data[offset : offset + length])
    raise ValueError("SFNT font missing cmap table")


def _extract_stdlib_font_codepoints(data: bytes) -> set[int]:
    """Zero-dependency pure-Python cmap parser for TTF, OTF, TTC, and WOFF 1.0."""
    if len(data) < 12:
        raise ValueError("font binary too short")
    magic = data[:4]
    if magic in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        return _extract_sfnt_cmap_at(data, 0)
    if magic == b"ttcf":
        if len(data) < 12:
            raise ValueError("TTC header truncated")
        (num_fonts,) = struct.unpack_from(">I", data, 8)
        if 12 + num_fonts * 4 > len(data):
            raise ValueError("TTC offset table truncated")
        offsets = struct.unpack_from(f">{num_fonts}I", data, 12)
        covered: set[int] = set()
        for off in offsets:
            covered.update(_extract_sfnt_cmap_at(data, off))
        return covered
    if magic == b"wOFF":
        if len(data) < 44:
            raise ValueError("WOFF header truncated")
        (num_tables,) = struct.unpack_from(">H", data, 12)
        rec_base = 44
        if rec_base + num_tables * 20 > len(data):
            raise ValueError("WOFF table directory truncated")
        for idx in range(num_tables):
            tag, offset, comp_len, orig_len, _csum = struct.unpack_from(">4sIIII", data, rec_base + idx * 20)
            if tag == b"cmap":
                if offset + comp_len > len(data):
                    raise ValueError("WOFF cmap table out of file bounds")
                raw_slice = data[offset : offset + comp_len]
                cmap_bytes = zlib.decompress(raw_slice) if comp_len < orig_len else raw_slice
                return _parse_cmap_table(cmap_bytes)
        raise ValueError("WOFF font missing cmap table")
    raise ValueError(f"unsupported font container magic {magic!r}")


def extract_font_codepoints(font_path: Path) -> set[int]:
    """Return the set of Unicode codepoints mapped to non-zero glyphs in `font_path`.

    Uses pure-Python stdlib parsing for TTF/OTF/TTC/WOFF1 and falls back to `fontTools`
    for WOFF2 or exotic containers so the gate works reliably across formats.
    """
    data = font_path.read_bytes()
    if data[:4] != b"wOF2":
        try:
            return _extract_stdlib_font_codepoints(data)
        except (ValueError, struct.error, zlib.error):
            pass

    try:
        from fontTools.ttLib import TTCollection, TTFont
    except ImportError as exc:
        raise ValueError(
            f"无法解析字体 {font_path.name}（若为 WOFF2 需安装 fontTools+brotli 或转换为 TTF/OTF）"
        ) from exc

    try:
        if data[:4] == b"ttcf":
            ttc = TTCollection(str(font_path), lazy=True)
            covered: set[int] = set()
            for font in ttc.fonts:
                cmap = font.getBestCmap() or {}
                covered.update(cmap.keys())
            return covered
        with TTFont(str(font_path), lazy=True) as font:
            cmap = font.getBestCmap() or {}
            return set(cmap.keys())
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"字体 {font_path.name} cmap 解析失败：{exc}") from exc


def _is_checked_non_ascii(ch: str) -> bool:
    cp = ord(ch)
    if cp <= 127 or ch.isspace():
        return False
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return False
    return not unicodedata.category(ch).startswith("C")


def _collect_source_non_ascii(files: list[Path]) -> set[str]:
    """Collect all visible non-ASCII characters in Remotion TS/TSX/JS/JSX source (excluding comments)."""
    chars: set[str] = set()
    for path in files:
        suf = path.suffix.lower()
        if suf not in REMOTION_CODE_SUFFIXES:
            continue
        cleaned = _strip_comments(path.read_text(encoding="utf-8", errors="ignore"), suf)
        for ch in cleaned:
            if _is_checked_non_ascii(ch):
                chars.add(ch)
    return chars


def _check_font_glyph_coverage(
    files: list[Path],
    rem_dir: Path,
    declared_fonts: list[Path],
    errors: list[dict],
) -> None:
    """Block when any non-ASCII glyph in Remotion source is absent from the union of declared fonts' cmaps."""
    if not declared_fonts:
        return

    covered: set[int] = set()
    readable_fonts: list[Path] = []
    for font_path in declared_fonts:
        try:
            covered.update(extract_font_codepoints(font_path))
            readable_fonts.append(font_path)
        except (OSError, ValueError) as exc:
            errors.append({
                "rule": "Q_FONT_GLYPH_COVERAGE",
                "file": str(font_path),
                "fonts": [str(font_path)],
                "detail": f"无法解析声明字体字符映射表（cmap）：{font_path.name}（{exc}）",
            })

    if not readable_fonts:
        return

    used_chars = _collect_source_non_ascii(files)
    if not used_chars:
        return

    missing = sorted(ch for ch in used_chars if ord(ch) not in covered)
    if missing:
        sample = missing[:20]
        ellipsis = "..." if len(missing) > 20 else ""
        font_names = ", ".join(p.name for p in readable_fonts)
        errors.append({
            "rule": "Q_FONT_GLYPH_COVERAGE",
            "file": str(rem_dir / "src"),
            "missingCount": len(missing),
            "missingChars": sample,
            "fonts": [str(p) for p in readable_fonts],
            "detail": (
                f"声明字体缺少 {len(missing)} 个源码非 ASCII 字符字形："
                f"{''.join(sample)}{ellipsis}（已检查字体：{font_names}）"
            ),
        })


def run_checks(project: Path, comp_name: str | None = None) -> dict:
    geo = resolve_project_frame(project)
    plan = _load_plan_or_storyboard(project)
    rem_dir = _resolve_remotion_dir(project, comp_name)
    comp_dir = rem_dir if rem_dir is not None else (project / (comp_name or "remotion"))

    errors: list[dict] = []
    warnings: list[dict] = []

    if plan:
        _check_demo_segments(project, plan, geo, errors, rem_dir=rem_dir)
    if rem_dir is not None:
        rem_files = _collect_files(rem_dir / "src", REMOTION_SUFFIXES)
        if rem_files:
            declared_fonts = _check_remotion_fonts(rem_files, rem_dir, errors)
            _check_font_glyph_coverage(rem_files, rem_dir, declared_fonts, errors)

    return {
        "ok": not errors,
        "project": str(project),
        "composition": str(comp_dir),
        "geometry": {"width": geo["width"], "height": geo["height"],
                     "person": geo["person"], "caption": geo["caption"], "stage": geo["stage"]},
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Thin deterministic build-time visual quality gate (fonts + demo-footage)")
    ap.add_argument("project", type=Path)
    ap.add_argument("--composition", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    project = args.project.expanduser().resolve()
    if not project.is_dir():
        print(json.dumps({"ok": False, "error": f"找不到项目目录：{project}"}), file=sys.stderr)
        return 2

    report = run_checks(project, args.composition)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if report["ok"]:
            print(f"✓ 画面质量体检通过（warnings={len(report['warnings'])}）")
        else:
            print(f"✗ 画面质量体检拦截（{len(report['errors'])} 条错误）：")
            for err in report["errors"]:
                print(f"  - [{err['rule']}] {err['detail']}")
        for warn in report["warnings"]:
            print(f"  ! [{warn['rule']}] {warn['detail']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
