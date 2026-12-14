#!/usr/bin/env python3
"""Unified safe-zone contact sheet builder for multimodal Visual QA.

Composes frame stills (or evenly-spaced frames sampled from a delivered MP4) into a
single crisp RGB JPEG contact sheet with semi-transparent safe-zone overlays derived
directly from `resolve_project_frame(project)`:
  - `personSlot` (coral circle or rectangle)
  - `stage` (cyan dashed inner breathing boundary)
  - `captionSafe` (amber subtitle safety band)
"""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# High-contrast RGBA overlay palette visible on both dark (#0A0B0E) and light (#EAEAEF) frames
_PERSON_FILL = (255, 77, 136, 46)
_PERSON_STROKE = (255, 77, 136, 238)
_CAPTION_FILL = (255, 190, 46, 48)
_CAPTION_STROKE = (255, 190, 46, 238)
_STAGE_STROKE = (56, 224, 245, 238)

_SHEET_BG = (18, 20, 26)
_TILE_BORDER = (62, 68, 84)
_LABEL_BG = (26, 29, 38)
_TEXT_FG = (236, 240, 248)
_MUTED_FG = (166, 174, 192)

_FONT_CANDIDATES = (
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/SFNSMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _load_font(size: int) -> ImageFont.ImageFont:
    for cand in _FONT_CANDIDATES:
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _resample_lanczos():
    resampling = getattr(Image, "Resampling", None)
    return resampling.LANCZOS if resampling is not None else Image.LANCZOS


def _draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    *,
    color: tuple[int, int, int, int],
    width: int = 2,
    dash: int = 10,
    gap: int = 6,
) -> None:
    if x2 <= x1 or y2 <= y1:
        return
    step = max(2, dash + gap)
    for x in range(x1, x2, step):
        seg_end = min(x + dash, x2)
        draw.line([(x, y1), (seg_end, y1)], fill=color, width=width)
        draw.line([(x, y2), (seg_end, y2)], fill=color, width=width)
    for y in range(y1, y2, step):
        seg_end = min(y + dash, y2)
        draw.line([(x1, y), (x1, seg_end)], fill=color, width=width)
        draw.line([(x2, y), (x2, seg_end)], fill=color, width=width)


def _clamp_box_coords(
    x: float,
    y: float,
    w: float,
    h: float,
    sx: float,
    sy: float,
    tile_w: int,
    tile_h: int,
) -> tuple[int, int, int, int]:
    x1 = max(1, min(tile_w - 2, int(round(x * sx))))
    y1 = max(1, min(tile_h - 2, int(round(y * sy))))
    x2 = max(x1 + 1, min(tile_w - 2, int(round((x + w) * sx))))
    y2 = max(y1 + 1, min(tile_h - 2, int(round((y + h) * sy))))
    return x1, y1, x2, y2


def _apply_safezone_overlay(tile: Image.Image, geo: dict[str, Any] | None) -> Image.Image:
    if not isinstance(geo, dict):
        return tile.convert("RGB")
    geo_w = float(geo.get("width") or (geo.get("canvas") or {}).get("w") or 0)
    geo_h = float(geo.get("height") or (geo.get("canvas") or {}).get("h") or 0)
    if geo_w <= 0 or geo_h <= 0:
        return tile.convert("RGB")

    tile_w, tile_h = tile.size
    sx = tile_w / geo_w
    sy = tile_h / geo_h
    stroke_w = max(2, int(round(min(tile_w, tile_h) / 140)))

    base = tile.convert("RGBA")
    overlay = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 1) Caption safety band (amber translucent fill + outline)
    caption = geo.get("captionSafe") or geo.get("caption")
    if isinstance(caption, dict) and float(caption.get("w") or 0) > 0 and float(caption.get("h") or 0) > 0:
        cx1, cy1, cx2, cy2 = _clamp_box_coords(
            float(caption.get("x", 0)),
            float(caption.get("y", 0)),
            float(caption["w"]),
            float(caption["h"]),
            sx, sy, tile_w, tile_h,
        )
        draw.rectangle([cx1, cy1, cx2, cy2], fill=_CAPTION_FILL, outline=_CAPTION_STROKE, width=stroke_w)

    # 2) Person slot (coral circle when circular, otherwise rectangle)
    person_circle = geo.get("personCircle")
    person = geo.get("personSlot") or geo.get("person")
    if isinstance(person_circle, dict) and float(person_circle.get("r") or 0) > 0:
        pcx = float(person_circle["cx"]) * sx
        pcy = float(person_circle["cy"]) * sy
        prx = float(person_circle["r"]) * sx
        pry = float(person_circle["r"]) * sy
        px1 = max(1, int(round(pcx - prx)))
        py1 = max(1, int(round(pcy - pry)))
        px2 = min(tile_w - 2, int(round(pcx + prx)))
        py2 = min(tile_h - 2, int(round(pcy + pry)))
        if px2 > px1 and py2 > py1:
            draw.ellipse([px1, py1, px2, py2], fill=_PERSON_FILL, outline=_PERSON_STROKE, width=stroke_w)
    elif isinstance(person, dict) and float(person.get("w") or 0) > 0 and float(person.get("h") or 0) > 0:
        px1, py1, px2, py2 = _clamp_box_coords(
            float(person.get("x", 0)),
            float(person.get("y", 0)),
            float(person["w"]),
            float(person["h"]),
            sx, sy, tile_w, tile_h,
        )
        draw.rectangle([px1, py1, px2, py2], fill=_PERSON_FILL, outline=_PERSON_STROKE, width=stroke_w)

    # 3) Inner breathing stage boundary (cyan dashed outline, unobstructed interior)
    stage = geo.get("stage")
    if isinstance(stage, dict) and float(stage.get("w") or 0) > 0 and float(stage.get("h") or 0) > 0:
        stx1, sty1, stx2, sty2 = _clamp_box_coords(
            float(stage.get("x", 0)),
            float(stage.get("y", 0)),
            float(stage["w"]),
            float(stage["h"]),
            sx, sy, tile_w, tile_h,
        )
        _draw_dashed_rect(
            draw, stx1, sty1, stx2, sty2,
            color=_STAGE_STROKE, width=stroke_w, dash=10, gap=6,
        )

    return Image.alpha_composite(base, overlay).convert("RGB")


def _choose_columns(count: int, tile_w: int, tile_h: int, explicit: int | None) -> int:
    if explicit is not None and explicit >= 1:
        return min(count, int(explicit))
    if count <= 1:
        return 1
    if count == 2:
        return 2
    if count <= 4:
        return 2 if tile_w > tile_h else count
    if count <= 8:
        return 4
    return 4 if tile_w >= tile_h else 5


def build_contact_sheet(
    frames: list[tuple[Path, str]],
    out_path: Path,
    *,
    geo: dict[str, Any] | None = None,
    columns: int | None = None,
    tile_max_edge: int = 480,
    quality: int = 88,
    title: str | None = None,
) -> dict[str, Any]:
    """Compose labeled frame images into a single safe-zone annotated RGB JPEG contact sheet."""
    if not frames:
        raise ValueError("build_contact_sheet requires at least one frame")

    loaded: list[tuple[Image.Image, str]] = []
    for img_path, label in frames:
        p = Path(img_path)
        if not p.is_file() or p.stat().st_size == 0:
            continue
        with Image.open(p) as im:
            loaded.append((im.convert("RGB").copy(), str(label)))
    if not loaded:
        raise ValueError("build_contact_sheet found no readable frame images")

    ref_w, ref_h = loaded[0][0].size
    scale = min(1.0, float(tile_max_edge) / float(max(1, ref_w, ref_h)))
    tile_w = max(64, int(round(ref_w * scale)))
    tile_h = max(64, int(round(ref_h * scale)))
    resample = _resample_lanczos()

    cols = _choose_columns(len(loaded), tile_w, tile_h, columns)
    rows = int(math.ceil(len(loaded) / cols))

    pad = 14
    gutter = 12
    header_h = 38
    label_h = 26
    cell_h = tile_h + label_h

    sheet_w = pad * 2 + cols * tile_w + (cols - 1) * gutter
    sheet_h = header_h + pad + rows * cell_h + (rows - 1) * gutter + pad

    sheet = Image.new("RGB", (sheet_w, sheet_h), _SHEET_BG)
    draw = ImageDraw.Draw(sheet)
    header_font = _load_font(13)
    label_font = _load_font(12)

    # Header bar + legend
    preset = str(geo.get("framePreset") or "") if isinstance(geo, dict) else ""
    dims = (
        f"{int(geo['width'])}x{int(geo['height'])}"
        if isinstance(geo, dict) and geo.get("width") and geo.get("height")
        else f"{ref_w}x{ref_h}"
    )
    header_parts = [p for p in (title or "Visual QA Contact Sheet", preset, dims, f"{len(loaded)} frames") if p]
    draw.text((pad, 11), " · ".join(header_parts), fill=_TEXT_FG, font=header_font)

    legend_items = (
        ("PERSON", _PERSON_STROKE[:3]),
        ("STAGE", _STAGE_STROKE[:3]),
        ("CAPTION", _CAPTION_STROKE[:3]),
    )
    lx = sheet_w - pad
    for name, rgb in reversed(legend_items):
        text_w = int(draw.textlength(name, font=label_font)) if hasattr(draw, "textlength") else len(name) * 7
        lx -= text_w
        draw.text((lx, 12), name, fill=_MUTED_FG, font=label_font)
        lx -= 16
        draw.rectangle([lx, 14, lx + 10, 24], fill=rgb)
        lx -= 14

    for idx, (im, label) in enumerate(loaded):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (tile_w + gutter)
        y0 = header_h + pad + r * (cell_h + gutter)

        resized = im.resize((tile_w, tile_h), resample) if im.size != (tile_w, tile_h) else im
        annotated = _apply_safezone_overlay(resized, geo)
        sheet.paste(annotated, (x0, y0))
        draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + tile_h - 1], outline=_TILE_BORDER, width=1)

        # Dedicated footer label strip beneath the tile (never obscures top personSlot or bottom captionSafe)
        draw.rectangle([x0, y0 + tile_h, x0 + tile_w - 1, y0 + cell_h - 1], fill=_LABEL_BG, outline=_TILE_BORDER, width=1)
        draw.text((x0 + 8, y0 + tile_h + 6), label[:42], fill=_TEXT_FG, font=label_font)

    out_path = Path(out_path).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.tmp.{os.getpid()}.jpg")
    try:
        sheet.save(tmp_path, format="JPEG", quality=int(quality), optimize=True)
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return {
        "path": str(out_path),
        "frameCount": len(loaded),
        "columns": cols,
        "rows": rows,
        "width": sheet_w,
        "height": sheet_h,
    }


def _probe_video_duration(video_path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return 0.0
    try:
        return max(0.0, float((proc.stdout or "").strip()))
    except ValueError:
        return 0.0


def _extract_single_frame(video_path: Path, timestamp: float, dest_png: Path) -> bool:
    for candidate in (max(0.0, timestamp), max(0.0, timestamp - 0.15), 0.0):
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-ss", f"{candidate:.3f}",
                "-i", str(video_path),
                "-frames:v", "1",
                str(dest_png),
            ],
            capture_output=True,
        )
        if proc.returncode == 0 and dest_png.is_file() and dest_png.stat().st_size > 0:
            return True
    return False


def _format_ts(sec: float) -> str:
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins:02d}:{rem:05.2f}"


def build_video_contact_sheet(
    video_path: Path,
    out_path: Path,
    *,
    geo: dict[str, Any] | None = None,
    num_frames: int = 8,
    columns: int = 4,
    tile_max_edge: int = 480,
    quality: int = 88,
    title: str | None = None,
) -> dict[str, Any]:
    """Extract `num_frames` evenly-spaced frames from `video_path` and compose a safe-zone contact sheet."""
    video_path = Path(video_path).expanduser().resolve()
    if not video_path.is_file():
        raise FileNotFoundError(f"contact sheet source video not found: {video_path}")
    count = max(1, int(num_frames))
    dur = _probe_video_duration(video_path)
    safe_max = max(0.0, dur - 0.04) if dur > 0.08 else max(0.0, dur * 0.5)
    timestamps = [
        round(min(safe_max, ((i + 0.5) / count) * dur), 3) if dur > 0 else 0.0
        for i in range(count)
    ]

    with tempfile.TemporaryDirectory(prefix="vc-contact-sheet-", dir="/tmp") as td:
        td_path = Path(td)
        tasks = [(idx, ts, td_path / f"frame_{idx:02d}.png") for idx, ts in enumerate(timestamps, start=1)]

        def _worker(item: tuple[int, float, Path]) -> tuple[int, float, Path, bool]:
            idx, ts, dest = item
            return idx, ts, dest, _extract_single_frame(video_path, ts, dest)

        with ThreadPoolExecutor(max_workers=min(4, count)) as pool:
            results = list(pool.map(_worker, tasks))

        results.sort(key=lambda r: r[0])
        frames: list[tuple[Path, str]] = []
        used_ts: list[float] = []
        for idx, ts, dest, ok in results:
            if ok:
                frames.append((dest, f"#{idx:02d} · {_format_ts(ts)}"))
                used_ts.append(ts)

        if not frames:
            raise RuntimeError(f"无法从视频抽取任何帧用于联系表：{video_path}")

        meta = build_contact_sheet(
            frames,
            out_path,
            geo=geo,
            columns=columns,
            tile_max_edge=tile_max_edge,
            quality=quality,
            title=title or f"Delivery QA · {video_path.name}",
        )
    meta["sourceVideo"] = str(video_path)
    meta["durationSec"] = round(dur, 3)
    meta["timestamps"] = used_ts
    return meta
