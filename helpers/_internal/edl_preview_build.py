#!/usr/bin/env python3
"""Build edl_preview.html in <edit_dir> from visual/assets/cut-workbench-template.html.

Usage: edl_preview_build.py <edit_dir>
       edl_review_surface.py <edit_dir>         # 写 surface + 起审阅宿主（公共缝）

Reads edl.json (+ sources) and, when present, subtitles.srt (output-timeline
subtitles). Plays the cut directly from the SOURCE clips — no render needed — by
mapping the output timeline to segment + source offset:

  output time T → segment i (offset_i <= T < offset_i+1)
                 → source clip at start_i + (T - offset_i)
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import sys
from pathlib import Path

INTERNAL_DIR = Path(__file__).resolve().parent
SKILL_ROOT = INTERNAL_DIR.parents[1]
TEMPLATE_PATH = SKILL_ROOT / "visual" / "assets" / "cut-workbench-template.html"
TOKENS_PATH = SKILL_ROOT / "assets" / "workbench-tokens.css"

if str(INTERNAL_DIR) not in sys.path:
    sys.path.insert(0, str(INTERNAL_DIR))

from _edl import edl_digest  # noqa: E402
from _stage import inline_review_receipts, inline_workbench_tokens  # noqa: E402
from _timecode import flatten as _flatten, parse_srt_file as _parse_srt_file  # noqa: E402

PREVIEW_KEY = "__PREVIEW__"


def parse_srt(path: Path) -> list[dict]:
    """统一实现见 `helpers/_internal/_timecode.py`（合并地图 M1）；输出 {"s","e","t"} 形状不变。"""
    return [
        {
            "s": round(cue["startMs"] / 1000, 3),
            "e": round(cue["endMs"] / 1000, 3),
            "t": _flatten(cue, ""),
        }
        for cue in _parse_srt_file(path)
    ]


def _covered_fraction(word: dict, s: float, e: float) -> float:
    return max(0.0, min(word["end"], e) - max(word["start"], s))


def _coarse_token(word: dict) -> bool:
    """A sentence-level token (>1.5s with >=6 Han chars), not a long English word."""
    text = str(word.get("text") or "").strip()
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return (
        word.get("type", "word") != "spacing"
        and han >= 6
        and float(word["end"]) - float(word["start"]) > 1.5
    )


def _compute_deleted_chunks(edl: dict, trans: dict[str, list[dict]]) -> list[dict]:
    deleted = []
    for src, src_words in trans.items():
        cov = sorted((r["start"], r["end"]) for r in edl["ranges"] if r["source"] == src)
        merged: list[tuple[float, float]] = []
        if cov:
            cur = [cov[0][0], cov[0][1]]
            for a, b in cov[1:]:
                if a <= cur[1]:
                    cur[1] = max(cur[1], b)
                else:
                    merged.append((cur[0], cur[1]))
                    cur = [a, b]
            merged.append((cur[0], cur[1]))

        chunks, cur_chunk = [], []
        for w in src_words:
            visible = max((_covered_fraction(w, s, e) for s, e in merged), default=0.0)
            if visible >= 0.8 * (w["end"] - w["start"]):
                if cur_chunk:
                    chunks.append(cur_chunk)
                    cur_chunk = []
                continue
            if cur_chunk and w["start"] - cur_chunk[-1]["end"] > 0.5:
                chunks.append(cur_chunk)
                cur_chunk = []
            cur_chunk.append(w)
        if cur_chunk:
            chunks.append(cur_chunk)

        for ch in chunks:
            deleted.append({
                "src": src,
                "start": round(ch[0]["start"], 2),
                "end": round(ch[-1]["end"], 2),
                "text": "".join(w["text"] for w in ch)[:70],
                "words": [
                    {"ws": round(w["start"], 3), "we": round(w["end"], 3), "t": w["text"]}
                    for w in ch
                ],
            })

    for ci, ch in enumerate(deleted):
        ch["ci"] = ci
        after = -1
        for i, r in enumerate(edl["ranges"]):
            if r["source"] == ch["src"] and r["end"] <= ch["start"]:
                after = i
        ch["after_seg"] = after
    return deleted


def build_preview(edit_dir: Path, rendered_preview: Path | None = None, parser: argparse.ArgumentParser | None = None) -> Path:
    edit = edit_dir.resolve()
    edl = json.loads((edit / "edl.json").read_text(encoding="utf-8"))
    src_map = {
        k: (edit / v).resolve() if not Path(v).is_absolute() else Path(v).resolve()
        for k, v in edl["sources"].items()
    }
    total = round(sum((r["end"] - r["start"]) / r.get("speed", 1.0) for r in edl["ranges"]), 2)

    preview_video = None
    if rendered_preview is not None:
        preview_video = (edit / rendered_preview).resolve()
        if not preview_video.is_relative_to(edit) or not preview_video.is_file():
            msg = "--rendered-preview must be an existing file inside edit_dir"
            if parser is not None:
                parser.error(msg)
            raise ValueError(msg)
    use_rendered = preview_video is not None

    try:
        root = Path(os.path.commonpath([edit, *src_map.values()]))
    except ValueError:
        root = edit
    page_rel = edit.relative_to(root) / "edl_preview.html"

    segments = []
    offset = 0.0
    for r in edl["ranges"]:
        s, e = r["start"], r["end"]
        speed = r.get("speed", 1.0)
        out0, out1 = offset, offset + (e - s) / speed
        if use_rendered:
            p_start, p_end, p_speed = round(out0, 3), round(out1, 3), 1
        else:
            p_start, p_end, p_speed = round(s, 3), round(e, 3), speed
        segments.append({
            "src": PREVIEW_KEY if use_rendered else r["source"],
            "orig_src": r["source"],
            "label": preview_video.name if use_rendered else src_map[r["source"]].name,
            "start": p_start,
            "end": p_end,
            "o0": round(out0, 3),
            "o1": round(out1, 3),
            "speed": p_speed,
            "beat": r.get("beat", ""),
            "quote": r.get("quote", ""),
            "reason": r.get("reason", ""),
        })
        offset = out1

    if use_rendered:
        src_map_web = {PREVIEW_KEY: preview_video.relative_to(root).as_posix()}
    else:
        src_map_web = {k: v.relative_to(root).as_posix() for k, v in src_map.items()}

    cues = parse_srt(edit / "subtitles.srt") if (edit / "subtitles.srt").exists() else []

    fixes: dict[str, str] = {}
    sel_file = edit / "selections.json"
    if sel_file.exists():
        for fx in json.loads(sel_file.read_text(encoding="utf-8")).get("fixes", []):
            fixes[f"{fx['src']}|{fx['start']}|{fx['end']}"] = fx["text"]

    trans: dict[str, list[dict]] = {}
    for k in src_map:
        tf = edit / "transcripts" / f"{k}.json"
        if tf.exists():
            trans[k] = [
                w for w in json.loads(tf.read_text(encoding="utf-8"))["words"]
                if w.get("type", "word") != "spacing"
            ]

    gidx = 0
    for i, r in enumerate(edl["ranges"]):
        src = r["source"]
        s, e = r["start"], r["end"]
        speed = r.get("speed", 1.0)
        words = [
            w for w in trans.get(src, [])
            if w["end"] > s and w["start"] < e
            and (min(w["end"], e) - max(w["start"], s)) >= 0.8 * (w["end"] - w["start"])
        ]
        items = []
        for w in words:
            key = f"{src}|{w['start']}|{w['end']}"
            items.append({
                "t": fixes.get(key, w["text"]),
                "f": key in fixes,
                "ws": round(w["start"], 3),
                "we": round(w["end"], 3),
                "g": gidx,
                "o0": round(max(0.0, (w["start"] - s) / speed) + segments[i]["o0"], 3),
                "o1": round((min(e, w["end"]) - s) / speed + segments[i]["o0"], 3),
            })
            gidx += 1
        gaps = []
        for a, b in zip(items, items[1:]):
            gap = b["ws"] - a["we"]
            if gap >= 0.25:
                gaps.append({
                    "gs": round(a["we"], 3),
                    "ge": round(b["ws"], 3),
                    "o0": round((a["o1"] + b["o0"]) / 2, 3),
                    "long": gap > 1.0,
                })
        segments[i]["items"] = items
        segments[i]["gaps"] = gaps

    deleted = _compute_deleted_chunks(edl, trans)

    coarse_tokens = [w for words in trans.values() for w in words if _coarse_token(w)]
    coarse_info = {
        "count": len(coarse_tokens),
        "max_seconds": round(max((float(w["end"]) - float(w["start"]) for w in coarse_tokens), default=0.0), 2),
    }
    if coarse_tokens:
        print(
            f"[warn] {edit.name}: {len(coarse_tokens)} 个 token 超过 1.5s（最长 "
            f"{coarse_info['max_seconds']:.1f}s）—— 这份 transcript 还是句子级，"
            f"页面只能整句选。先跑 helpers/_internal/refine_transcript.py 补词级时间戳再重建。",
            file=sys.stderr,
        )

    project_title = edit.parent.name if edit.name == "edit" and edit.parent.name else edit.name

    tokens_text = TOKENS_PATH.read_text(encoding="utf-8")
    html_text = inline_workbench_tokens(inline_review_receipts(TEMPLATE_PATH.read_text(encoding="utf-8")), tokens_text)

    replacements = {
        "__EDL_SHA256__": edl_digest(edit / "edl.json"),
        "__PROJECT_TITLE_HTML__": html_lib.escape(project_title),
        "__SEGS__": json.dumps(segments, ensure_ascii=False),
        "__SRC__": json.dumps(src_map_web, ensure_ascii=False),
        "__CUES__": json.dumps(cues, ensure_ascii=False),
        "__DELETED__": json.dumps(deleted, ensure_ascii=False),
        "__COARSE__": json.dumps(coarse_info, ensure_ascii=False),
        "__TOTAL__": repr(total),
        "__EDIT_REL__": json.dumps("/" + edit.relative_to(root).as_posix()),
        "__PROJECT_TITLE__": json.dumps(project_title, ensure_ascii=False),
    }
    for k, v in replacements.items():
        if k in ("__EDL_SHA256__", "__PROJECT_TITLE_HTML__"):
            html_text = html_text.replace(k, v)
        else:
            html_text = html_text.replace(k, v.replace("<", "\\u003c"))

    out = edit / "edl_preview.html"
    out.write_text(html_text, encoding="utf-8")
    print(
        f"edl_preview.html written ({out.stat().st_size / 1024:.0f} KB, {len(segments)} segments, "
        f"{total}s, {len(cues)} caption cues, {gidx} words, {len(deleted)} deleted chunks, "
        f"sources: {sorted(set(s['src'] for s in segments))})"
    )
    print(
        f"serve root: {root}（审阅宿主会 serve 它）→ {page_rel.as_posix()} "
        f"(run helpers/_internal/edl_review_surface.py {edit})"
    )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edit_dir", nargs="?", default=".")
    parser.add_argument(
        "--rendered-preview",
        type=Path,
        help="Explicit rendered comparison file, relative to edit_dir",
    )
    args = parser.parse_args(argv)
    build_preview(Path(args.edit_dir), rendered_preview=args.rendered_preview, parser=parser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
