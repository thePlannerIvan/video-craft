#!/usr/bin/env python3
"""Apply the author's word/gap selections to the EDL.

**Only edits the EDL — it does not render.** The delivery master is produced at the
"确认后输出底片" step, after the cuts are confirmed; rendering here used to happen and
no longer does (the docstring said "and re-render" long after the code stopped).

Reads selections.json (written by the word picker via POST /api/save):
  {"words": [{"src","start","end"}...],
   "pauses": [{"src","start","end","target"}...],
   "restore": [{"src","start","end"}...],
   "fixes": [{"src","start","end","text"}...]}

Rules:
- Word selections delete exactly [word.start, word.end] — cut edges land on
  word boundaries, never mid-word.
- Selections are merged only when genuinely adjacent (<= 0.02s apart); a bigger
  tolerance silently re-joined deletions of short duplicated tokens.
- Sub-ranges left with no complete word are dropped (pure-silence slivers that
  would otherwise add cut points and fades).
- A word selection is IGNORED if the word's start is not inside any current
  EDL range (e.g. a token that was already cut, or page-render padding noise).
- Pause selections keep `target` seconds of that gap (delete the excess silence).
- Restore selections un-delete a span: it is added back as a kept range and
  merged with its neighbours.
- Merged per source (overlapping/nearby < 0.12s). Each EDL range is cut
  against the intervals; surviving sub-ranges become the new EDL. Original
  EDL is backed up to edl.previous.json — the same rolling one-step-back file
  every other EDL edit writes. Three overlapping backup names (previous /
  preselection / ad-hoc pre*) meant "which file is one step back?" had three
  answers, and clean_edit_dir already classified two of them as sediment.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _words import load_words, normalize, words_inside  # noqa: E402

if any(a in ("-h", "--help") for a in sys.argv[1:]):
    print(__doc__)
    print("Usage: apply_selection.py <edit_dir> [selection_file]")
    sys.exit(0)

EDIT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd().resolve()
# Only genuinely adjacent intervals may be joined. At 0.12s this tolerance
# re-absorbed deletions of short tokens (a 0.04s duplicated "想" left a 0.10s
# hole that got merged back), silently undoing the user's review decision.
MERGE_TOL = 0.02
MIN_SUBSEG = 0.25

edl_path = EDIT / "edl.json"
sel_path = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else EDIT / "selections.json"
if not sel_path.exists():
    sys.exit("no selections.json — save a selection from the word picker first")

selections = json.loads(sel_path.read_text(encoding="utf-8"))
edl = json.loads(edl_path.read_text(encoding="utf-8"))
ranges = edl["ranges"]

# word selections must anchor to a word actually inside a current range
valid_words = []
for rec in selections.get("words", []):
    s, e = rec["start"], rec["end"]
    inside = any(r["source"] == rec["src"] and r["start"] <= s <= r["end"]
                 for r in ranges)
    if inside and e - s > 0.01:
        valid_words.append(rec)
    elif not inside:
        print(f"  ignore word {rec['src'][-4:]} {s:.2f}-{e:.2f} (not in current cut)")

by_src = {}
for rec in valid_words:
    by_src.setdefault(rec["src"], []).append((rec["start"], rec["end"], "word"))
# pauses: keep `target` seconds of each selected gap, delete the excess silence
for rec in selections.get("pauses", []):
    gs, ge, t = rec["start"], rec["end"], float(rec.get("target", 0))
    if ge - gs > t:
        by_src.setdefault(rec["src"], []).append((round(gs + t, 3), ge, "pause"))


def snap_word_edges(src, ivs):
    """Word selections are already on token boundaries; only float rounding
    puts an edge 1-30ms inside a token. Snap to the nearest boundary so a
    character-level transcript never gets a cut through the middle of a
    character (which used to run the silence-edge chain through the sentence).
    """
    words = load_words(EDIT, src)
    if not words:
        return ivs
    boundaries = sorted({round(w["start"], 3) for w in words}
                        | {round(w["end"], 3) for w in words})
    out = []
    for a, b in ivs:
        def nearest(value):
            point = min(boundaries, key=lambda x: abs(x - value))
            return point if abs(point - value) <= 0.05 else value
        a2, b2 = nearest(a), nearest(b)
        if b2 > a2:
            out.append((a2, b2))
    return out


def align_gap_edges(src, ivs):
    """Gap (silence) edges measured with silencedetect can fall a few ms inside
    a word's quiet tail/onset (Scribe drift), clipping real speech. Walk the
    chain of contiguous words around an edge and extend the interval to the
    chain's word boundary. Tokens longer than 0.5s are swallowed-tail artifacts
    (Scribe pads trailing silence into the word) — never extend through those.
    """
    words = [w for w in json.loads(
        (EDIT / "transcripts" / f"{src}.json").read_text(encoding="utf-8"))["words"]
        if w["type"] == "word" and w.get("end") is not None]
    if not words:
        return ivs
    out = []
    for a, b in ivs:
        # a: extend forward through the chain starting at the word containing a
        w0 = next((w for w in words if w["start"] < a < w["end"]), None)
        if w0 is not None and (w0["end"] - w0["start"]) <= 0.5:
            cur = w0
            for w in words:
                if w["start"] > cur["end"] + 0.05:
                    break
                if w["start"] <= cur["end"] + 0.05 and (w["end"] - w["start"]) <= 0.5:
                    cur = w if w["end"] > cur["end"] else cur
            a = cur["end"]
        # b: extend backward through the chain ending at the word containing b
        w0 = next((w for w in words if w["start"] < b < w["end"]), None)
        if w0 is not None and (w0["end"] - w0["start"]) <= 0.5:
            cur = w0
            for w in reversed(words):
                if w["end"] < cur["start"] - 0.05:
                    break
                if w["end"] >= cur["start"] - 0.05 and (w["end"] - w["start"]) <= 0.5:
                    cur = w if w["start"] < cur["start"] else cur
            b = cur["start"]
        if b > a:
            out.append((a, b))
    return out


intervals = {}
for src, entries in by_src.items():
    word_ivs = [(a, b) for a, b, kind in entries if kind == "word"]
    pause_ivs = [(a, b) for a, b, kind in entries if kind == "pause"]
    # Word edges must NEVER go through `align_gap_edges`: on a character-level
    # transcript every token is contiguous, so the "extend through the chain"
    # loop walks to the end of the sentence and the cut swallows everything.
    ivs = snap_word_edges(src, word_ivs)
    if pause_ivs:
        ivs += align_gap_edges(src, pause_ivs)
    ivs.sort()
    if not ivs:
        continue
    merged = []
    cur = list(ivs[0])
    for a, b in ivs[1:]:
        if a <= cur[1] + MERGE_TOL:
            cur[1] = max(cur[1], b)
        else:
            merged.append(tuple(cur))
            cur = [a, b]
    merged.append(tuple(cur))
    intervals[src] = merged

deleted_s = sum(e - s for ivs in intervals.values() for s, e in ivs)

new_ranges = []
for r in ranges:
    s, e = r["start"], r["end"]
    cuts = [(a, b) for a, b in intervals.get(r["source"], []) if b > s and a < e]
    if not cuts:
        new_ranges.append(r)
        continue
    cursor = s
    word_cut_set = {(round(a, 3), round(b, 3)) for a, b in snap_word_edges(r["source"], [
        (float(x["start"]), float(x["end"])) for x in valid_words if x.get("src") == r["source"]
    ])}
    for a, b in cuts:
        is_word_cut = (round(a, 3), round(b, 3)) in word_cut_set
        if a > cursor + 0.05:
            sub = dict(r, start=cursor, end=min(a, e))
            if is_word_cut:
                sub["edgeKindEnd"] = "word-splice"
            if sub["end"] - sub["start"] >= MIN_SUBSEG:
                sub["reason"] = (sub.get("reason", "") + " | 用户选择修剪").strip(" |")
                new_ranges.append(sub)
        if is_word_cut and b > cursor:
            next_edge_kind = "word-splice"
        else:
            next_edge_kind = None
        cursor = max(cursor, b)
        if cursor >= e:
            break
    if cursor < e - 0.05:
        sub = dict(r, start=cursor, end=e)
        if any(abs(cursor - b) <= 0.02 and (round(a, 3), round(b, 3)) in word_cut_set for a, b in cuts):
            sub["edgeKindStart"] = "word-splice"
        if sub["end"] - sub["start"] >= MIN_SUBSEG:
            sub["reason"] = (sub.get("reason", "") + " | 用户选择修剪").strip(" |")
            new_ranges.append(sub)

old_dur = sum(r["end"] - r["start"] for r in ranges)

# restore: un-delete selected spans — merge in-place or insert without reordering narrative hook ranges
restore_spans = selections.get("restore", [])
if restore_spans:
    for rec in restore_spans:
        src = rec["src"]
        rs = max(0.0, round(float(rec["start"]) - 0.05, 2))
        re_ = round(float(rec["end"]) + 0.05, 2)
        if re_ <= rs:
            continue
        # Find any existing same-source ranges touching/within MERGE_TOL (0.02s)
        touching = [
            idx for idx, existing in enumerate(new_ranges)
            if existing.get("source") == src
            and float(existing["start"]) <= re_ + MERGE_TOL
            and rs <= float(existing["end"]) + MERGE_TOL
        ]
        if touching:
            first_i = touching[0]
            merged_start = min([rs] + [float(new_ranges[i]["start"]) for i in touching])
            merged_end = max([re_] + [float(new_ranges[i]["end"]) for i in touching])
            merged_item = dict(new_ranges[first_i], start=merged_start, end=merged_end)
            for idx in reversed(touching[1:]):
                new_ranges.pop(idx)
            new_ranges[first_i] = merged_item
        else:
            insert_at = len(new_ranges)
            for idx, existing in enumerate(new_ranges):
                if existing.get("source") == src and float(existing["start"]) > rs:
                    insert_at = idx
                    break
            new_ranges.insert(insert_at, {"source": src, "start": rs, "end": re_, "reason": "用户恢复"})

# Drop sub-ranges that contain no complete content word: cutting between two adjacent
# deleted words leaves pure-silence or punctuation-only slivers (0.36-0.84s in practice).
# Speechless visual-only slots or sources without transcripts are preserved intact.
fragments = []
kept_ranges = []
_words_cache = {}
for r in new_ranges:
    if r.get("speechless"):
        kept_ranges.append(r)
        continue
    src = r["source"]
    if src not in _words_cache:
        t_path = EDIT / "transcripts" / f"{src}.json"
        _words_cache[src] = load_words(EDIT, src) if t_path.is_file() else None
    src_words = _words_cache[src]
    if src_words is None:
        kept_ranges.append(r)
        continue
    inside = words_inside(src_words, float(r["start"]), float(r["end"]))
    if any(normalize(w["text"]) for w in inside):
        kept_ranges.append(r)
    else:
        fragments.append(r)
if fragments:
    new_ranges = kept_ranges
    for r in fragments:
        print(f"  丢弃无完整词的碎片段 {r['start']:.2f}-{r['end']:.2f} "
              f"({float(r['end']) - float(r['start']):.2f}s)")

new_dur = sum(r["end"] - r["start"] for r in new_ranges)
print(f"selection: {len(valid_words)} words, {len(selections.get('pauses', []))} pauses, "
      f"{len(restore_spans)} restores → {sum(len(v) for v in intervals.values())} merged intervals, {deleted_s:.1f}s requested")
print(f"EDL: {len(ranges)} → {len(new_ranges)} ranges, "
      f"{old_dur/60:.1f} → {new_dur/60:.1f} min (removed {old_dur-new_dur:.1f}s)")

shutil.copy(edl_path, EDIT / "edl.previous.json")
edl["ranges"] = new_ranges
edl["total_duration_s"] = round(new_dur, 2)
edl_path.write_text(json.dumps(edl, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"wrote {edl_path.name} (backup: edl.previous.json)")
