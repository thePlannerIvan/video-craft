"""画框几何薄内核（Thin Core, Rich Data）：声明式预设加载、等比缩放、覆写合并与互斥舞台不变量。

为什么单独一个模块
------------------
1. 预览与交付必须共享同一份画框几何与落位算法（`resolve_project_frame` 与 `fit_in_band`），
   避免两套口径产生裁切或遮挡偏差。
2. 具体画框预设（画布尺寸、人物孔位、字幕安全区、可选呼吸留白舞台与默认底色）外置为
   `assets/frames/*.json` 声明式数据；内核不包含任何按预设名称硬编码像素坐标的特判分支，
   仅维护普世几何不变式：`stage` 必须完全落在 `canvas` 内且与 `personSlot`、`captionSafe` 严格不相交。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parents[2]
FRAMES_ASSETS_DIR = SKILL_ROOT / "assets" / "frames"
DEFAULT_FRAME_PRESET = "landscape-16x9"
DEFAULT_BG_COLOR = "#0A0B0E"

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_PRESET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_FALLBACK_PRESET: dict[str, Any] = {
    "framePreset": DEFAULT_FRAME_PRESET,
    "canvas": {"w": 1920, "h": 1080, "fps": 30},
    "bgColor": DEFAULT_BG_COLOR,
    "personSlot": {"x": 0, "y": 0, "w": 620, "h": 1080},
    "captionSafe": {"x": 0, "y": 885, "w": 1920, "h": 195},
}


def normalize_bg_color(raw: Any, default: str = DEFAULT_BG_COLOR) -> str:
    """Validate and normalize a CSS hex color (`#RGB` or `#RRGGBB`) to uppercase `#RRGGBB`."""
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise ValueError(f"非法 bgColor：{raw!r}（需要 #RRGGBB 或 #RGB 十六进制颜色）")
    s = raw.strip()
    if not _HEX_COLOR_RE.fullmatch(s):
        raise ValueError(f"非法 bgColor：{raw!r}（需要 #RRGGBB 或 #RGB 十六进制颜色）")
    if len(s) == 4:
        return f"#{s[1]*2}{s[2]*2}{s[3]*2}".upper()
    return s.upper()


def bg_color_to_ffmpeg(hex_color: str) -> str:
    """Convert normalized `#RRGGBB` hex color into FFmpeg `0xRRGGBB` syntax."""
    norm = normalize_bg_color(hex_color)
    return "0x" + norm[1:]


def normalize_box(box: dict[str, Any] | None, fallback: dict[str, int | float]) -> dict[str, int]:
    """Normalize a rectangle {x,y,w,h} or circle {cx,cy,r} into integer {x,y,w,h}."""
    target = box if isinstance(box, dict) else fallback
    if not isinstance(target, dict):
        return dict(fallback)
    if all(k in target for k in ("x", "y", "w", "h")):
        try:
            return {
                "x": int(round(float(target["x"]))),
                "y": int(round(float(target["y"]))),
                "w": max(0, int(round(float(target["w"])))),
                "h": max(0, int(round(float(target["h"])))),
            }
        except (TypeError, ValueError):
            return dict(fallback) if all(k in fallback for k in ("x", "y", "w", "h")) else {"x": 0, "y": 0, "w": 0, "h": 0}
    if all(k in target for k in ("cx", "cy", "r")):
        try:
            cx, cy, r = float(target["cx"]), float(target["cy"]), max(0.0, float(target["r"]))
            return {
                "x": int(round(cx - r)),
                "y": int(round(cy - r)),
                "w": int(round(2 * r)),
                "h": int(round(2 * r)),
            }
        except (TypeError, ValueError):
            return dict(fallback) if all(k in fallback for k in ("x", "y", "w", "h")) else {"x": 0, "y": 0, "w": 0, "h": 0}
    return dict(fallback) if all(k in fallback for k in ("x", "y", "w", "h")) else {"x": 0, "y": 0, "w": 0, "h": 0}


def _scale_box_linear(
    box: dict[str, Any],
    ref_w: int,
    ref_h: int,
    target_w: int,
    target_h: int,
) -> dict[str, int | float]:
    """Linearly scale a preset rectangle {x,y,w,h} or circle {cx,cy,r} between canvas sizes."""
    if ref_w <= 0 or ref_h <= 0 or (ref_w == target_w and ref_h == target_h):
        return dict(box)
    sx = target_w / ref_w
    sy = target_h / ref_h
    if all(k in box for k in ("cx", "cy", "r")):
        return {
            "cx": int(round(float(box["cx"]) * sx)),
            "cy": int(round(float(box["cy"]) * sy)),
            "r": max(0, int(round(float(box["r"]) * min(sx, sy)))),
        }
    if all(k in box for k in ("x", "y", "w", "h")):
        x1 = int(round(float(box["x"]) * sx))
        y1 = int(round(float(box["y"]) * sy))
        x2 = int(round((float(box["x"]) + float(box["w"])) * sx))
        y2 = int(round((float(box["y"]) + float(box["h"])) * sy))
        x1 = max(0, min(target_w, x1))
        y1 = max(0, min(target_h, y1))
        x2 = max(x1, min(target_w, x2))
        y2 = max(y1, min(target_h, y2))
        return {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1}
    return dict(box)


def box_intersects(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Return True iff two {x,y,w,h} boxes overlap with strictly positive area."""
    ax, ay, aw, ah = int(a["x"]), int(a["y"]), int(a["w"]), int(a["h"])
    bx, by, bw, bh = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return False
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


def compute_stage_box(canvas: dict[str, int], person: dict[str, int], caption: dict[str, int]) -> dict[str, int]:
    """Compute maximal safe main visual stage rectangle strictly disjoint from personSlot & captionSafe."""
    cw, ch = max(0, int(canvas["w"])), max(0, int(canvas["h"]))
    ax1, ay1, ax2, ay2 = 0, 0, cw, ch

    cap_w, cap_h = int(caption["w"]), int(caption["h"])
    cap_x, cap_y = int(caption["x"]), int(caption["y"])
    if cap_w > 0 and cap_h > 0:
        cx1, cy1 = max(ax1, cap_x), max(ay1, cap_y)
        cx2, cy2 = min(ax2, cap_x + cap_w), min(ay2, cap_y + cap_h)
        if cx2 > cx1 and cy2 > cy1:
            if (cy1 + cy2) >= ch:
                ay2 = min(ay2, cy1)
            else:
                ay1 = max(ay1, cy2)
    ay2 = max(ay1, ay2)

    pw, ph = int(person["w"]), int(person["h"])
    px, py = int(person["x"]), int(person["y"])
    if pw > 0 and ph > 0:
        px1 = max(ax1, px)
        py1 = max(ay1, py)
        px2 = min(ax2, px + pw)
        py2 = min(ay2, py + ph)
        if px2 > px1 and py2 > py1:
            # Candidate maximal disjoint rectangles inside [ax1..ax2, ay1..ay2],
            # tie-broken in order: Right > Bottom > Left > Top.
            candidates = [
                (px2, ay1, max(0, ax2 - px2), max(0, ay2 - ay1)),
                (ax1, py2, max(0, ax2 - ax1), max(0, ay2 - py2)),
                (ax1, ay1, max(0, px1 - ax1), max(0, ay2 - ay1)),
                (ax1, ay1, max(0, ax2 - ax1), max(0, py1 - ay1)),
            ]
            best = max(candidates, key=lambda r: r[2] * r[3])
            return {"x": int(best[0]), "y": int(best[1]), "w": int(best[2]), "h": int(best[3])}

    return {
        "x": int(ax1),
        "y": int(ay1),
        "w": max(0, int(ax2 - ax1)),
        "h": max(0, int(ay2 - ay1)),
    }


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def list_frame_presets(*, presets_dir: Path | None = None) -> list[str]:
    """List available declarative frame preset names under `assets/frames/`."""
    base = presets_dir if presets_dir is not None else FRAMES_ASSETS_DIR
    if not base.is_dir():
        return []
    return sorted(p.stem for p in base.glob("*.json") if p.is_file())


def load_frame_preset(preset_name: str, *, presets_dir: Path | None = None) -> dict[str, Any] | None:
    """Load declarative preset JSON by name from `assets/frames/<name>.json`."""
    if not isinstance(preset_name, str) or not preset_name.strip():
        raise ValueError(f"非法 framePreset 名称：{preset_name!r}")
    name = preset_name.strip()
    if not _PRESET_NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(f"非法 framePreset 名称（含非法字符或路径穿越）：{preset_name!r}")
    base = presets_dir if presets_dir is not None else FRAMES_ASSETS_DIR
    preset_path = base / f"{name}.json"
    if not preset_path.is_file():
        return None
    try:
        doc = json.loads(preset_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"画框预设解析失败 {preset_path}：{exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"画框预设顶层必须是 JSON 对象：{preset_path}")
    return doc


def _parse_stage_rect(raw_stage: Any, *, label: str) -> dict[str, int]:
    if not isinstance(raw_stage, dict) or not all(k in raw_stage for k in ("x", "y", "w", "h")):
        raise ValueError(f"{label} 必须是包含 x/y/w/h 的矩形对象：{raw_stage!r}")
    try:
        x = int(round(float(raw_stage["x"])))
        y = int(round(float(raw_stage["y"])))
        w = int(round(float(raw_stage["w"])))
        h = int(round(float(raw_stage["h"])))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 坐标必须为数值：{raw_stage!r}") from exc
    return {"x": x, "y": y, "w": w, "h": h}


def _stage_violation_reason(
    stage: dict[str, int],
    canvas: dict[str, int],
    person: dict[str, int],
    caption: dict[str, int],
) -> str | None:
    cw, ch = int(canvas["w"]), int(canvas["h"])
    if stage["w"] <= 0 or stage["h"] <= 0:
        return f"stage 宽高必须大于 0（得到 {stage}）"
    if stage["x"] < 0 or stage["y"] < 0 or stage["x"] + stage["w"] > cw or stage["y"] + stage["h"] > ch:
        return f"stage {stage} 超出画布边界 {cw}×{ch}"
    if box_intersects(stage, person):
        return f"stage {stage} 与 personSlot {person} 重叠"
    if box_intersects(stage, caption):
        return f"stage {stage} 与 captionSafe {caption} 重叠"
    return None


def _parse_positive_int(raw_val: Any, default: int, *, label: str) -> int:
    val = default if raw_val is None else raw_val
    try:
        parsed = int(round(float(val)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"非法 {label}：{raw_val!r}") from exc
    if parsed <= 0:
        raise ValueError(f"{label} 必须为正整数：{raw_val!r}")
    return parsed


def resolve_project_frame(
    project: Path | str | None = None,
    *,
    frame_tokens: dict[str, Any] | None = None,
    presets_dir: Path | None = None,
) -> dict[str, Any]:
    """Resolve authoritative project frame geometry (Single Source of Truth).

    Precedence:
      1. Explicit `frame_tokens` dict
      2. `<project>/frame.json`
      3. `<project>/material/frame/tokens.json`
      4. `<project>/storyboard.json` or `<project>/edit/storyboard.json`
      5. Declarative default preset (`assets/frames/landscape-16x9.json`)
    """
    raw: dict[str, Any] | None = None
    source = "default"

    if isinstance(frame_tokens, dict):
        raw = frame_tokens
        source = "explicit"
    elif project is not None:
        proj = Path(project)
        for rel in ("frame.json", "material/frame/tokens.json",
                    "storyboard.json", "edit/storyboard.json"):
            candidate = proj / rel
            loaded = _read_json_dict(candidate)
            if loaded is not None:
                raw = loaded
                source = rel
                break

    raw = raw or {}

    has_raw_person = isinstance(raw.get("personSlot"), dict) or isinstance(raw.get("person"), dict)
    has_raw_caption = isinstance(raw.get("captionSafe"), dict) or isinstance(raw.get("caption"), dict)

    requested_preset = raw.get("framePreset")
    preset_doc: dict[str, Any] | None = None
    preset_matched = False
    if requested_preset is not None:
        preset_doc = load_frame_preset(requested_preset, presets_dir=presets_dir)
        if preset_doc is not None:
            preset_matched = True
        elif not (has_raw_person or has_raw_caption):
            avail = list_frame_presets(presets_dir=presets_dir)
            raise ValueError(
                f"未知 framePreset：{requested_preset!r}（可用预设：{', '.join(avail) or '无'}）"
            )
    if preset_doc is None:
        preset_doc = load_frame_preset(DEFAULT_FRAME_PRESET, presets_dir=presets_dir) or dict(_FALLBACK_PRESET)

    ref_canvas = preset_doc.get("canvas") if isinstance(preset_doc.get("canvas"), dict) else {}
    ref_w = _parse_positive_int(ref_canvas.get("w") or ref_canvas.get("width"), 1920, label="preset canvas.w")
    ref_h = _parse_positive_int(ref_canvas.get("h") or ref_canvas.get("height"), 1080, label="preset canvas.h")
    ref_fps = _parse_positive_int(ref_canvas.get("fps"), 30, label="preset canvas.fps")

    c_raw = raw.get("canvas") if isinstance(raw.get("canvas"), dict) else {}
    w = _parse_positive_int(c_raw.get("w") if c_raw.get("w") is not None else c_raw.get("width"), ref_w, label="canvas.w")
    h = _parse_positive_int(c_raw.get("h") if c_raw.get("h") is not None else c_raw.get("height"), ref_h, label="canvas.h")
    fps = _parse_positive_int(c_raw.get("fps"), ref_fps, label="canvas.fps")
    canvas = {"w": w, "h": h, "fps": fps}

    preset_bg = normalize_bg_color(preset_doc.get("bgColor"), default=DEFAULT_BG_COLOR)
    bg_color = normalize_bg_color(raw.get("bgColor"), default=preset_bg)

    preset_person_raw = preset_doc.get("personSlot") or preset_doc.get("person") or _FALLBACK_PRESET["personSlot"]
    preset_caption_raw = preset_doc.get("captionSafe") or preset_doc.get("caption") or _FALLBACK_PRESET["captionSafe"]
    person_fallback = _scale_box_linear(preset_person_raw, ref_w, ref_h, w, h)
    cap_fallback = _scale_box_linear(preset_caption_raw, ref_w, ref_h, w, h)

    band = raw.get("band") if isinstance(raw.get("band"), dict) else {}
    has_raw_band_bottom = (not has_raw_caption) and ("bottom" in band)
    if has_raw_band_bottom:
        b_bottom = max(0, min(h, int(round(float(band["bottom"])))))
        cap_fallback = {"x": 0, "y": b_bottom, "w": w, "h": max(0, h - b_bottom)}

    raw_person_spec = (
        raw.get("personSlot")
        if isinstance(raw.get("personSlot"), dict)
        else (raw.get("person") if isinstance(raw.get("person"), dict) else person_fallback)
    )
    person_circle: dict[str, int] | None = None
    if isinstance(raw_person_spec, dict) and all(k in raw_person_spec for k in ("cx", "cy", "r")):
        try:
            person_circle = {
                "cx": int(round(float(raw_person_spec["cx"]))),
                "cy": int(round(float(raw_person_spec["cy"]))),
                "r": max(0, int(round(float(raw_person_spec["r"])))),
            }
        except (TypeError, ValueError):
            person_circle = None

    person = normalize_box(raw.get("personSlot") or raw.get("person"), person_fallback)
    caption = normalize_box(raw.get("captionSafe") or raw.get("caption"), cap_fallback)

    has_explicit_stage = ("stageBox" in raw and raw["stageBox"] is not None) or ("stage" in raw and raw["stage"] is not None)
    explicit_stage_raw = raw.get("stageBox") if ("stageBox" in raw and raw["stageBox"] is not None) else raw.get("stage")
    preset_stage_raw = preset_doc.get("stageBox") if isinstance(preset_doc.get("stageBox"), dict) else (
        preset_doc.get("stage") if isinstance(preset_doc.get("stage"), dict) else None
    )

    if has_explicit_stage:
        cand_stage = _parse_stage_rect(explicit_stage_raw, label="显式 stage/stageBox")
        violation = _stage_violation_reason(cand_stage, canvas, person, caption)
        if violation is not None:
            raise ValueError(f"非法画框配置：{violation}")
        stage = cand_stage
    elif preset_stage_raw is not None:
        scaled_stage_raw = _scale_box_linear(preset_stage_raw, ref_w, ref_h, w, h)
        cand_stage = _parse_stage_rect(scaled_stage_raw, label="预设 stage")
        violation = _stage_violation_reason(cand_stage, canvas, person, caption)
        if violation is None:
            stage = cand_stage
        elif has_raw_person or has_raw_caption or has_raw_band_bottom:
            stage = compute_stage_box(canvas, person, caption)
        else:
            raise ValueError(f"画框预设 {preset_doc.get('framePreset')!r} 配置非法：{violation}")
    else:
        stage = compute_stage_box(canvas, person, caption)

    if requested_preset is not None:
        resolved_preset = (
            str(preset_doc.get("framePreset") or str(requested_preset).strip())
            if preset_matched
            else "custom"
        )
    else:
        resolved_preset = str(preset_doc.get("framePreset") or DEFAULT_FRAME_PRESET)

    return {
        "width": w,
        "height": h,
        "fps": fps,
        "canvas": canvas,
        "bgColor": bg_color,
        "framePreset": resolved_preset,
        "person": dict(person),
        "caption": dict(caption),
        "personSlot": dict(person),
        "personCircle": dict(person_circle) if person_circle is not None else None,
        "captionSafe": dict(caption),
        "stage": stage,
        "source": source,
    }


def fit_in_band(src_w: int, src_h: int, canvas_w: int, band_h: int) -> tuple[int, int]:
    """等比缩放到「宽不超过画布、高不超过素材带」，返回偶数化的 (宽, 高)。

    偶数化是为了 yuv420p 编码；调用方自己按 (canvas_w - fw) // 2 与
    (band_h - fh) // 2 居中。
    """
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"素材尺寸不合法：{src_w}×{src_h}")
    if canvas_w < 2 or band_h < 2:
        raise ValueError(f"目标区域至少 2×2（需要偶数 yuv420p 编码）：{canvas_w}×{band_h}")
    scale = min(canvas_w / src_w, band_h / src_h)
    fw = max(2, int(src_w * scale) // 2 * 2)
    fh = max(2, int(src_h * scale) // 2 * 2)
    return fw, fh
