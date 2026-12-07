#!/usr/bin/env python3
"""Canonical EDL identity — one definition shared by every contract.

`edl_digest()` computes a path-independent sha256 over the canonical EDL
structure (source basenames + normalized ranges), while `edl_raw_digest()`
preserves the legacy byte-level sha256 for backward-compatible matching. The
render pipeline writes `edl_digest()` next to the measured segment durations,
and both the caption builder and the EDL health check compare against it.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def edl_raw_digest(edl_path: Path) -> str:
    """Return raw-byte sha256 for legacy compatibility and malformed EDL fallback."""
    return hashlib.sha256(Path(edl_path).read_bytes()).hexdigest()


def _canonical_digest_with_mode(edl_path: Path, *, include_beat: bool) -> str:
    path = Path(edl_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return edl_raw_digest(path)
    if not isinstance(data, dict):
        return edl_raw_digest(path)
    raw_sources = data.get("sources")
    if raw_sources is None:
        raw_sources = {}
    if not isinstance(raw_sources, dict):
        return edl_raw_digest(path)
    raw_ranges = data.get("ranges")
    if raw_ranges is None:
        raw_ranges = []
    if not isinstance(raw_ranges, list):
        return edl_raw_digest(path)

    sources = {
        str(k): ("" if v is None else Path(str(v)).name)
        for k, v in sorted(raw_sources.items(), key=lambda kv: str(kv[0]))
    }
    ranges: list[dict] = []
    try:
        for item in raw_ranges:
            if not isinstance(item, dict) or "start" not in item or "end" not in item:
                return edl_raw_digest(path)
            start = round(float(item["start"]), 4)
            end = round(float(item["end"]), 4)
            if not (math.isfinite(start) and math.isfinite(end)):
                return edl_raw_digest(path)
            norm: dict = {
                "source": item.get("source"),
                "start": start,
                "end": end,
            }
            if include_beat:
                norm["beat"] = item.get("beat")
            else:
                for key in ("mute", "speechless"):
                    if item.get(key):
                        norm[key] = True
                for key in ("edgeKind", "edgeKindStart", "edgeKindEnd"):
                    if item.get(key):
                        norm[key] = str(item[key])
            if "speed" in item and item["speed"] is not None:
                speed = round(float(item["speed"]), 4)
                if not math.isfinite(speed):
                    return edl_raw_digest(path)
                norm["speed"] = speed
            ranges.append(norm)
    except (TypeError, ValueError):
        return edl_raw_digest(path)

    canonical = {"sources": sources, "ranges": ranges}
    encoded = json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def edl_canonical_digest(edl_path: Path) -> str:
    """Return path-independent semantic canonical structural sha256 for an EDL JSON file."""
    return _canonical_digest_with_mode(edl_path, include_beat=False)


def _edl_legacy_v1_canonical_digest(edl_path: Path) -> str:
    """Previous canonical digest (included cosmetic `beat` labels) for backward compatibility."""
    return _canonical_digest_with_mode(edl_path, include_beat=True)


def edl_digest(edl_path: Path) -> str:
    """Return the canonical EDL identity digest."""
    return edl_canonical_digest(edl_path)


def load_edl(edit_dir: Path) -> dict:
    path = Path(edit_dir) / "edl.json"
    if not path.exists():
        raise SystemExit(f"no edl.json in {edit_dir}")
    return json.loads(path.read_text(encoding="utf-8"))


def _file_digests(edl_path: Path) -> tuple[str | None, str | None, str | None]:
    """Return `(canonical_digest, legacy_v1_digest, raw_digest)` when `edl_path` exists."""
    if not edl_path.exists():
        return None, None, None
    return edl_digest(edl_path), _edl_legacy_v1_canonical_digest(edl_path), edl_raw_digest(edl_path)


def _match_by_digest(
    records: list[tuple[str, dict]],
    digest: str | None,
    legacy_digest: str | None,
    legacy_v1_digest: str | None = None,
) -> list[tuple[str, dict]]:
    """Prefer semantic canonical digest; fall back to v1 canonical and legacy raw-byte digest."""
    for candidate in (digest, legacy_v1_digest, legacy_digest):
        if candidate:
            matched = [
                (tag, entry) for tag, entry in records if entry.get("edl_sha256") == candidate
            ]
            if matched:
                return matched
    return []


def select_render_record(blob: dict, digest: str | None, *,
                         legacy_digest: str | None = None,
                         legacy_v1_digest: str | None = None,
                         allow_projected: bool = False) -> tuple:
    """Pick the render record that belongs to THIS EDL.

    `segment_durations.json` accumulates one key per output name — `poc`,
    `draft`, `draft2`, `mix-base`, `final`. Picking a key by iteration order made
    both delivery gates read the `poc` run's 12 seconds and call a correct
    84-second film "possibly truncated or replaced". The EDL's digest identifies
    the record; earlier keys stay for humans and do not vote.

    Returns `(tag, entry, how)`:

    - `"digest"`  — the record whose `edl_sha256` matches this EDL's canonical
                    (or legacy raw-byte) digest
    - `"mismatch"`— records carry digests and none matches: the render is stale
    - `"no-digest"` — older records without a digest; the newest is the best guess
    - `"none"`    — nothing usable in the file
    """
    # Records written by duration_plan.py are analytic projections, not render
    # evidence. They are skipped by default so verify_delivery can never compare a
    # real file against a projection and call it verified; `allow_projected` is for
    # callers that only want to *report* that a projection exists.
    records = [(tag, entry) for tag, entry in blob.items()
               if isinstance(entry, dict) and isinstance(entry.get("durations"), list)
               and (allow_projected or not entry.get("projected"))]
    if not records:
        return None, None, "none"
    if digest or legacy_digest or legacy_v1_digest:
        matching = _match_by_digest(records, digest, legacy_digest, legacy_v1_digest)
        if matching:
            measured = [(t, e) for t, e in matching if not e.get("projected")]
            tag, entry = measured[-1] if measured else matching[-1]
            return tag, entry, "projected" if entry.get("projected") else "digest"
        hashed = [(tag, entry) for tag, entry in records if entry.get("edl_sha256")]
        if hashed:
            measured_h = [(t, e) for t, e in hashed if not e.get("projected")]
            tag, entry = measured_h[-1] if measured_h else hashed[-1]
            return tag, entry, "mismatch"
    measured_all = [(t, e) for t, e in records if not e.get("projected")]
    tag, entry = measured_all[-1] if measured_all else records[-1]
    return tag, entry, "no-digest"


def render_record(edit_dir: Path, *, allow_projected: bool = False) -> tuple:
    """`select_render_record` over `<edit_dir>/segment_durations.json`."""
    path = Path(edit_dir) / "segment_durations.json"
    if not path.exists():
        return None, None, "none"
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None, None, "unparsable"
    if not isinstance(blob, dict):
        return None, None, "none"
    digest, legacy_v1_digest, legacy_digest = _file_digests(Path(edit_dir) / "edl.json")
    return select_render_record(
        blob, digest, legacy_digest=legacy_digest, legacy_v1_digest=legacy_v1_digest,
        allow_projected=allow_projected
    )

def measured_total_ms(edit_dir: Path, edl_path: Path | None = None
                      ) -> tuple[int | None, str, str | None]:
    """This EDL's measured total, or why there is none.

    Returns `(total_ms, how, tag)`. `how`:

    - `"digest"`    — a render record whose `edl_sha256` matches this EDL
    - `"no-digest"` — no record carries a digest; the newest is a best guess (推定)
    - `"mismatch"`  — records carry digests but none matches: the render is stale
    - `"none"` / `"unparsable"` — nothing usable

    Identity comes from the digest, never from the render's file name: projects
    write records as `final`, `preview`, `cut`, `person_master`, … and hard-coding
    one name silently skipped the measured stretch in most real projects.
    """
    edit_dir = Path(edit_dir)
    edl_file = Path(edl_path) if edl_path is not None else edit_dir / "edl.json"
    digest, legacy_v1_digest, legacy_digest = _file_digests(edl_file)
    blob = _load_duration_blob(edit_dir)
    if blob is None:
        return None, "none", None
    tag, entry, how = select_render_record(
        blob, digest, legacy_digest=legacy_digest, legacy_v1_digest=legacy_v1_digest,
        allow_projected=False
    )
    if entry is None and how == "none":
        # 更老的项目把记录写成 `{输出名: [每段秒数]}`，没有 total_s 也没有指纹。
        # 按同一策略当"推定"用：取最新一条，总长 = 各段之和。
        legacy = [(t, e) for t, e in blob.items()
                  if t != "projected" and isinstance(e, list) and e]
        if legacy:
            tag, durations = legacy[-1]
            total = sum(float(x) for x in durations)
            if total > 0:
                return int(round(total * 1000)), "no-digest", tag
    if entry is None or how in ("mismatch", "none", "unparsable"):
        return None, how, tag
    total = entry.get("total_s")
    if not isinstance(total, (int, float)) or total <= 0:
        return None, how, tag
    return int(round(float(total) * 1000)), how, tag


def duration_record(edit_dir: Path, count: int, edl_path: Path | None = None,
                    *, require_projected: bool = False, time_source: str = "auto"
                    ) -> tuple[list[float] | None, str | None, str | None, str | None]:
    """One answer for "which durations should captions use?".

    Returns `(durations, source, tag, problem)`; `source` is `"measured"` or
    `"projected"`. Policy: the **latest** matching record whose segment count
    matches wins — the same record the delivery gates read. A record with the
    right digest but the wrong count is skipped (reported when nothing else
    fits), so one bad record cannot refuse a project that has a good one.

    `edl_path` matters: `srt_export --edl` may point at a different file than
    `edit_dir/edl.json`; the digest must be taken from the EDL actually in use.
    """
    if time_source not in ("auto", "measured", "projected"):
        raise ValueError(f"invalid duration source: {time_source}")
    if require_projected:
        if time_source == "measured":
            raise ValueError("require_projected conflicts with measured")
        time_source = "projected"
    edit_dir = Path(edit_dir)
    edl_file = Path(edl_path) if edl_path is not None else edit_dir / "edl.json"
    digest, legacy_v1_digest, legacy_digest = _file_digests(edl_file)
    accepted = {d for d in (digest, legacy_v1_digest, legacy_digest) if d}
    blob = _load_duration_blob(edit_dir)
    if blob is None:
        return None, None, None, "缺少有效 segment_durations.json" if time_source != "auto" else None

    def _candidates(allow_projected: bool):
        return [(tag, entry) for tag, entry in blob.items()
                if isinstance(entry, dict) and isinstance(entry.get("durations"), list)
                and (allow_projected or not entry.get("projected"))]

    hashed = [(t, e) for t, e in _candidates(True) if e.get("edl_sha256")]
    # Same policy as select_render_record: digest match wins; if no record carries a
    # digest at all (pre-digest projects), the newest record is the best guess; if
    # records carry digests but none matches, the render is stale — do not silently
    # fall back to a no-digest record.
    use_no_digest = not hashed and bool(accepted) and time_source == "auto"

    def _matching(allow_projected: bool):
        records = _candidates(allow_projected)
        if accepted and not use_no_digest:
            return _match_by_digest(records, digest, legacy_digest, legacy_v1_digest)
        if use_no_digest:
            return [(t, e) for t, e in records if not e.get("edl_sha256")]
        return records

    passes = ((True, "projected"),) if time_source == "projected" else (
        ((False, "measured"),) if time_source == "measured" else
        ((False, "measured"), (True, "projected")))
    count_problem = None
    for allow_projected, source in passes:
        records = _matching(allow_projected)
        if allow_projected:
            records = [(t, e) for t, e in records if e.get("projected")]
        for tag, entry in reversed(records):
            try:
                durations = [float(x) for x in entry["durations"]]
            except (ValueError, TypeError):
                count_problem = f"{tag}: 段时长不是数值"
                continue
            if not durations or not all(math.isfinite(x) and x > 0 for x in durations):
                count_problem = f"{tag}: 段时长必须是有限正数"
                continue
            if len(durations) == count:
                if time_source != "auto" and (not accepted or entry.get("edl_sha256") not in accepted):
                    continue
                return durations, "measured-guessed" if use_no_digest and source == "measured" else source, tag, None
            count_problem = f"{tag}: {len(durations)} 段，EDL 有 {count} 段"
    if count_problem:
        return None, None, None, count_problem
    if time_source != "auto":
        return None, None, None, f"没有与当前 EDL 指纹/段数匹配的 {time_source} 记录（不降级）"

    hashed = [tag for tag, entry in blob.items()
              if isinstance(entry, dict) and entry.get("edl_sha256")]
    if hashed:
        return None, None, None, "segment_durations.json 是另一次 EDL 的渲染结果（哈希不符）"
    return None, None, None, None


def _load_duration_blob(edit_dir: Path):
    path = Path(edit_dir) / "segment_durations.json"
    if not path.exists():
        return None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return blob if isinstance(blob, dict) else None


def prune_stale_duration_records(
    blob: dict,
    current_digest: str | None,
    *,
    accepted_digests: set[str] | tuple[str | None, ...] | list[str | None] | None = None,
) -> list[str]:
    """Remove duration entries whose `edl_sha256` belongs to an older EDL."""
    if not isinstance(blob, dict):
        return []
    keep = {d for d in (accepted_digests or ()) if d}
    if current_digest:
        keep.add(current_digest)
    if not keep:
        return []
    stale = [
        k for k, v in blob.items()
        if isinstance(v, dict) and v.get("edl_sha256") and v["edl_sha256"] not in keep
    ]
    for k in stale:
        blob.pop(k, None)
    return sorted(stale)
