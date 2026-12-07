#!/usr/bin/env python3
"""Unified media execution kernel for Video Craft.

Provides:
  - Thread-safe in-memory LRU + isolated disk ffprobe cache keyed by
    (resolved path, mtime_ns, size, query) under `<edit_dir>/_engineering/.cache/probe/`.
  - Apple Silicon `h264_videotoolbox` encoding for engineering/preview/proxy ONLY
    (`-q:v 65 -pix_fmt yuv420p`, never `-crf`), with automatic retry/fallback to `libx264`;
    final delivery keeps `libx264` by default unless explicitly requested.
  - Cached 1s-GOP solid/black template generation + `-c:v copy` splice/trim for
    `talk-only` and narration-bed segments.
  - Bounded `ThreadPoolExecutor(max_workers=4)` concurrent segment runner and
    content-addressed segment cache under `<edit_dir>/_engineering/.cache/segments/<sha>/`
    with atomic temp-file + `os.replace` writes.
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")
R = TypeVar("R")

DEFAULT_MAX_WORKERS = 4
DEFAULT_VT_QUALITY = 65
_PROBE_CACHE_MAX = 512

_VT_LOCK = threading.Lock()
_VT_AVAILABLE: bool | None = None

_TEMPLATE_LOCK = threading.Lock()
_TEMPLATE_KEY_LOCKS: dict[str, threading.Lock] = {}


class ThreadSafeLRU:
    """Thread-safe bounded LRU cache keyed by arbitrary hashable keys."""

    def __init__(self, max_items: int) -> None:
        self._max = max(1, int(max_items))
        self._lock = threading.Lock()
        self._data: OrderedDict[Any, Any] = OrderedDict()

    def get(self, key: Any) -> Any | None:
        with self._lock:
            val = self._data.get(key)
            if val is not None:
                self._data.move_to_end(key)
            return val

    def put(self, key: Any, val: Any) -> None:
        with self._lock:
            self._data[key] = val
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


_PROBE_MEM_CACHE = ThreadSafeLRU(_PROBE_CACHE_MAX)


def probe_cache_clear() -> None:
    """Clear the process-level in-memory ffprobe LRU cache."""
    _PROBE_MEM_CACHE.clear()


def infer_cache_root(path: Path) -> Path | None:
    """Return an existing `<project>/edit/_engineering/.cache` root if `path` lives inside one.

    Never creates `_engineering` in arbitrary unrelated directories (such as `/tmp`).
    """
    try:
        cur = Path(path).resolve()
    except OSError:
        return None
    start = cur if cur.is_dir() else cur.parent
    for idx, parent in enumerate((start, *start.parents)):
        if idx > 4:
            break
        eng = parent / "_engineering"
        if eng.is_dir():
            return eng / ".cache"
        edit_eng = parent / "edit" / "_engineering"
        if edit_eng.is_dir():
            return edit_eng / ".cache"
    return None


def file_signature(path: Path) -> tuple[str, int, int]:
    """Return `(resolved_path, mtime_ns, size)` (with `(resolved, 0, 0)` fallback if missing)."""
    resolved = Path(path).expanduser().resolve()
    try:
        st = resolved.stat()
        return str(resolved), int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return str(resolved), 0, 0


def _stat_sig(path: Path) -> tuple[str, int, int] | None:
    try:
        resolved = Path(path).resolve()
        st = resolved.stat()
        if not resolved.is_file():
            return None
        return str(resolved), int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return None


def atomic_write_bytes(dest: Path, data: bytes) -> Path:
    """Atomically write `data` to `dest` via a sibling temp file and `os.replace`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}_", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(str(tmp_path), str(dest))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def atomic_store_file(src: Path, dest: Path) -> Path:
    """Atomically copy `src` into `dest` via a sibling temp file and `os.replace`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}_", suffix=dest.suffix or ".tmp", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(str(src), str(tmp_path))
        os.replace(str(tmp_path), str(dest))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def _disk_probe_path(cache_root: Path, resolved_str: str, query_key: str) -> Path:
    digest = hashlib.sha256(f"{resolved_str}|{query_key}".encode("utf-8")).hexdigest()[:24]
    return cache_root / "probe" / f"{digest}.json"


def probe_cached(
    path: Path,
    query_key: str,
    fetch_fn: Callable[[], T],
    *,
    cache_root: Path | None = None,
) -> T:
    """Return cached probe result keyed by `(resolved_path, mtime_ns, size, query_key)`."""
    sig = _stat_sig(path)
    if sig is None:
        return fetch_fn()

    resolved_str, mtime_ns, size = sig
    mem_key = (resolved_str, mtime_ns, size, query_key)
    cached_val = _PROBE_MEM_CACHE.get(mem_key)
    if cached_val is not None:
        return cached_val

    eff_root = cache_root if cache_root is not None else infer_cache_root(path)
    disk_file = _disk_probe_path(eff_root, resolved_str, query_key) if eff_root is not None else None
    if disk_file is not None and disk_file.is_file():
        try:
            blob = json.loads(disk_file.read_text(encoding="utf-8"))
            if (
                isinstance(blob, dict)
                and blob.get("path") == resolved_str
                and blob.get("mtime_ns") == mtime_ns
                and blob.get("size") == size
                and blob.get("query") == query_key
                and "data" in blob
            ):
                val = blob["data"]
                _PROBE_MEM_CACHE.put(mem_key, val)
                return val
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    val = fetch_fn()
    _PROBE_MEM_CACHE.put(mem_key, val)

    if disk_file is not None:
        try:
            payload = json.dumps(
                {
                    "path": resolved_str,
                    "mtime_ns": mtime_ns,
                    "size": size,
                    "query": query_key,
                    "data": val,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            atomic_write_bytes(disk_file, payload)
        except OSError:
            pass
    return val


def run_ffprobe_json(
    path: Path,
    entries: str,
    stream: str | None = "v:0",
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict[str, Any]:
    """Run `ffprobe` returning parsed JSON output."""
    cmd = ["ffprobe", "-v", "error"]
    if stream is not None:
        cmd += ["-select_streams", stream]
    cmd += ["-show_entries", entries, "-of", "json", str(path)]
    out = runner(cmd, capture_output=True, text=True, check=True)
    return json.loads(out.stdout or "{}")


def probe_json(
    path: Path,
    entries: str,
    stream: str | None = "v:0",
    *,
    cache_root: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict[str, Any]:
    """Cached `ffprobe -of json` query keyed by file identity, stream, and entries."""
    qkey = f"ffprobe:{stream or 'all'}:{entries}"
    return probe_cached(
        path,
        qkey,
        lambda: run_ffprobe_json(path, entries, stream=stream, runner=runner),
        cache_root=cache_root,
    )


def has_videotoolbox_h264() -> bool:
    """True when `h264_videotoolbox` is available and not disabled via env."""
    if os.environ.get("VIDEO_CRAFT_DISABLE_HW", "").strip().lower() in ("1", "true", "yes"):
        return False
    global _VT_AVAILABLE
    with _VT_LOCK:
        if _VT_AVAILABLE is not None:
            return _VT_AVAILABLE
        try:
            proc = subprocess.run(
                ["ffmpeg", "-hide_banner", "-encoders"],
                capture_output=True, text=True, check=False,
            )
            _VT_AVAILABLE = proc.returncode == 0 and "h264_videotoolbox" in (proc.stdout or "")
        except OSError:
            _VT_AVAILABLE = False
        return _VT_AVAILABLE


@dataclass(frozen=True)
class EncodeProfile:
    """Unified H.264 encode configuration across software and hardware runners."""

    mode: str = "final"
    allow_hw: bool | None = None
    crf: str | int = "20"
    preset: str = "fast"
    tune: str | None = None
    q_v: int = DEFAULT_VT_QUALITY
    gop: int | None = None
    pix_fmt: str = "yuv420p"
    extra_x264_params: str | None = None

    @property
    def hw_eligible(self) -> bool:
        if self.allow_hw is None:
            return self.mode in ("engineering", "preview", "draft", "proxy")
        return bool(self.allow_hw)


def _resolve_encode_profile(
    profile: EncodeProfile | None,
    *,
    mode: str = "final",
    allow_hw: bool | None = None,
    crf: str | int = "20",
    preset: str = "fast",
    tune: str | None = None,
    q_v: int = DEFAULT_VT_QUALITY,
    gop: int | None = None,
    pix_fmt: str = "yuv420p",
    extra_x264_params: str | None = None,
) -> EncodeProfile:
    if profile is not None:
        return profile
    return EncodeProfile(
        mode=mode,
        allow_hw=allow_hw,
        crf=crf,
        preset=preset,
        tune=tune,
        q_v=q_v,
        gop=gop,
        pix_fmt=pix_fmt,
        extra_x264_params=extra_x264_params,
    )


def build_video_encode_args(
    mode: str = "final",
    *,
    use_hw: bool = False,
    profile: EncodeProfile | None = None,
    crf: str | int = "20",
    preset: str = "fast",
    tune: str | None = None,
    q_v: int = DEFAULT_VT_QUALITY,
    gop: int | None = None,
    pix_fmt: str = "yuv420p",
    extra_x264_params: str | None = None,
) -> list[str]:
    """Build video encoder flags. Never passes `-crf` to `h264_videotoolbox`."""
    prof = _resolve_encode_profile(
        profile, mode=mode, crf=crf, preset=preset, tune=tune,
        q_v=q_v, gop=gop, pix_fmt=pix_fmt, extra_x264_params=extra_x264_params,
    )
    if use_hw:
        args = ["-c:v", "h264_videotoolbox", "-q:v", str(prof.q_v), "-pix_fmt", prof.pix_fmt]
        if prof.gop:
            args += ["-g", str(prof.gop)]
        return args

    args = ["-c:v", "libx264", "-preset", str(prof.preset), "-crf", str(prof.crf)]
    if prof.tune:
        args += ["-tune", str(prof.tune)]
    if prof.extra_x264_params:
        args += ["-x264-params", str(prof.extra_x264_params)]
    if prof.gop:
        args += ["-g", str(prof.gop), "-keyint_min", str(prof.gop), "-sc_threshold", "0"]
    args += ["-pix_fmt", prof.pix_fmt]
    return args


def run_ffmpeg_encode(
    build_cmd: Callable[[list[str]], list[str]],
    out_path: Path,
    *,
    profile: EncodeProfile | None = None,
    mode: str = "final",
    allow_hw: bool | None = None,
    q_v: int = DEFAULT_VT_QUALITY,
    crf: str | int = "20",
    preset: str = "fast",
    tune: str | None = None,
    gop: int | None = None,
    pix_fmt: str = "yuv420p",
    extra_x264_params: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    check: bool = True,
) -> tuple[subprocess.CompletedProcess, str]:
    """Run an ffmpeg encode command, preferring `h264_videotoolbox` ONLY for
    engineering/preview/draft/proxy modes (unless explicitly requested) with automatic
    fallback to `libx264` on failure.
    """
    prof = _resolve_encode_profile(
        profile, mode=mode, allow_hw=allow_hw, q_v=q_v, crf=crf, preset=preset,
        tune=tune, gop=gop, pix_fmt=pix_fmt, extra_x264_params=extra_x264_params,
    )
    if prof.hw_eligible and has_videotoolbox_h264():
        hw_args = build_video_encode_args(profile=prof, use_hw=True)
        hw_cmd = build_cmd(hw_args)
        proc = runner(hw_cmd, capture_output=True)
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
            return proc, "h264_videotoolbox"
        out_path.unlink(missing_ok=True)

    sw_args = build_video_encode_args(profile=prof, use_hw=False)
    sw_cmd = build_cmd(sw_args)
    proc = runner(sw_cmd, capture_output=True)
    if check and proc.returncode != 0:
        out_path.unlink(missing_ok=True)
        raise subprocess.CalledProcessError(
            proc.returncode, sw_cmd, output=proc.stdout, stderr=proc.stderr,
        )
    return proc, "libx264"


def _template_lock(key: str) -> threading.Lock:
    with _TEMPLATE_LOCK:
        lk = _TEMPLATE_KEY_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _TEMPLATE_KEY_LOCKS[key] = lk
        return lk


def ensure_solid_template(
    cache_root: Path,
    width: int,
    height: int,
    rate: str,
    *,
    color: str = "black",
    pix_fmt: str = "yuv420p",
    seconds: int = 5,
    profile: EncodeProfile | None = None,
    mode: str = "final",
    allow_hw: bool | None = None,
    crf: str | int = "20",
    preset: str = "ultrafast",
) -> Path:
    """Return a cached 1s-GOP solid-color H.264 template MP4 for stream-copy splicing."""
    rate_str = str(rate).strip()
    fps_val = float(Fraction(rate_str)) if "/" in rate_str else float(rate_str)
    gop = max(1, int(round(fps_val)))
    total_frames = gop * max(1, int(seconds))
    base_prof = _resolve_encode_profile(
        profile, mode=mode, allow_hw=allow_hw, crf=crf, preset=preset, gop=gop, pix_fmt=pix_fmt,
    )
    tpl_prof = EncodeProfile(
        mode=base_prof.mode,
        allow_hw=base_prof.allow_hw,
        crf=base_prof.crf,
        preset=base_prof.preset,
        tune=base_prof.tune,
        q_v=base_prof.q_v,
        gop=gop,
        pix_fmt=pix_fmt,
        extra_x264_params=base_prof.extra_x264_params,
    )
    hw_tag = "hw" if (tpl_prof.hw_eligible and has_videotoolbox_h264()) else "sw"
    payload = f"{color}|{width}x{height}|{rate_str}|{pix_fmt}|{gop}|{total_frames}|{hw_tag}"
    key = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    tpl_path = cache_root / "templates" / f"solid_{key}.mp4"

    with _template_lock(key):
        if tpl_path.is_file() and tpl_path.stat().st_size > 0:
            return tpl_path
        tpl_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".solid_{key}_", suffix=".mp4", dir=str(tpl_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            run_ffmpeg_encode(
                lambda enc_args: [
                    "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"color=c={color}:s={width}x{height}:r={rate_str}",
                    "-frames:v", str(total_frames),
                    *enc_args,
                    "-bf", "0",
                    "-r", rate_str,
                    "-video_track_timescale", "90000",
                    "-an", "-bitexact", str(tmp_path),
                ],
                tmp_path,
                profile=tpl_prof,
            )
            os.replace(str(tmp_path), str(tpl_path))
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return tpl_path


def segment_cache_path(cache_root: Path, key: str, filename: str = "segment.mp4") -> Path:
    """Return isolated content-addressed segment cache path under `cache_root/segments/<sha>/`."""
    return cache_root / "segments" / key / filename


def render_tasks_concurrent(
    tasks: Iterable[T],
    worker_fn: Callable[[T], R],
    *,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> list[R]:
    """Execute `worker_fn` across bounded `ThreadPoolExecutor`, preserving task order."""
    task_list = list(tasks)
    if not task_list:
        return []
    if len(task_list) == 1 or max_workers <= 1:
        return [worker_fn(t) for t in task_list]
    workers = min(max(1, max_workers), len(task_list))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(worker_fn, task_list))
