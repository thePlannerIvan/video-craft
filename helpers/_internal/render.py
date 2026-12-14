"""Render a video from an EDL.

Implements the HEURISTICS render pipeline in the correct order:

  1. Per-segment extract with color grade + 10ms audio fades baked in.
     Audio is encoded as PCM per segment and padded to the MEASURED video
     track duration (apad=whole_dur) — per-segment AAC re-encoding drifts:
     AAC frames (1024 samples) don't align with the frame grid, so each
     segment's video track rounds up 0-33ms while the audio doesn't, and the
     drift accumulates ~0.8s over 47 segments. PCM + pad keeps both tracks
     ending together; the final AAC encode happens once after the concat.
  2. Lossless -c copy concat into base.mp4, guarded by an expected-duration
     check (a torn segment file makes concat silently skip it and exit 0).
  3. If overlays or subtitles: single filter graph that overlays animations
     (with PTS shift so frame 0 lands at the overlay window start)
     and applies `subtitles` filter LAST → final.mp4

Optionally builds a master SRT from the per-source transcripts + EDL
output-timeline offsets, applies the proven force_style (2-word
UPPERCASE chunks, Helvetica 18 Bold, MarginV=90 — a platform safe-zone value,
see SUB_FORCE_STYLE below).

Timeline contract: this renderer reports each segment's MEASURED duration into
`segment_durations.json` together with the sha256 of the EDL it rendered. That
file is the authoritative source for caption offsets — never assume the
rendered timeline equals the EDL's nominal total.

Usage:
    python helpers/_internal/render.py <edl.json> -o final.mp4
    python helpers/_internal/render.py <edl.json> -o preview.mp4 --preview
    python helpers/_internal/render.py <edl.json> -o final.mp4 --no-subtitles
    python helpers/_internal/render.py <edl.json> -o final.mp4 --no-cache
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import time
from fractions import Fraction
import sys
from pathlib import Path

_INTERNAL_DIR = Path(__file__).resolve().parent
_HELPERS_DIR = _INTERNAL_DIR.parent
for _p in (str(_HELPERS_DIR), str(_INTERNAL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from grade import get_preset, auto_grade_for_clip  # same directory
except Exception:
    def get_preset(name: str) -> str:
        return ""

    def auto_grade_for_clip(video, start=0.0, duration=None, verbose=False):  # type: ignore
        return "eq=contrast=1.03:saturation=0.98", {}

from screen_detect import is_screen_content  # same directory
from _probe import probe_video  # same directory
from _edl import _file_digests, prune_stale_duration_records  # same directory
import _media_engine  # same directory


# -------- Subtitle style (bold-overlay, proven at 1920×1080 and 1080×1920) --
#
# MarginV is NOT taste — it is a platform safe-zone rule.
# TikTok / IG Reels / Shorts UI (caption, username, music, right-rail actions)
# covers roughly the bottom ~25–30% of a 1080×1920 frame. Captions placed near
# the bottom edge get clipped or obscured by the UI. libass auto-scales the
# render canvas relative to PlayResY=288, so MarginV=90 lands the caption
# baseline roughly 30% up from the bottom on any aspect — clear of the UI on
# every major vertical-video platform. Do not drop this below ~75 without a
# specific reason.
SUB_FORCE_STYLE = (
    "FontName=Helvetica,FontSize=18,Bold=1,"
    "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H00000000,"
    "BorderStyle=1,Outline=2,Shadow=0,"
    "Alignment=2,MarginV=90"
)

# -------- Helpers ------------------------------------------------------------


def run(cmd: list[str], quiet: bool = False) -> None:
    if not quiet:
        print(f"  $ {' '.join(str(c) for c in cmd[:6])}{' …' if len(cmd) > 6 else ''}")
    subprocess.run(cmd, check=True)


def resolve_grade_filter(grade_field: str | None) -> str:
    """The EDL's 'grade' field can be a preset name, a raw ffmpeg filter, or 'auto'.

    Returns the filter string to embed into the per-segment -vf chain.
    For 'auto', returns the sentinel "__AUTO__" which is resolved per-segment.
    """
    if not grade_field:
        return ""
    if grade_field == "auto":
        return "__AUTO__"
    # Preset names are short identifiers, filter strings contain '=' or ','.
    if re.fullmatch(r"[a-zA-Z0-9_\-]+", grade_field):
        try:
            return get_preset(grade_field)
        except KeyError:
            print(f"warning: unknown preset '{grade_field}', using as raw filter")
            return grade_field
    return grade_field


def resolve_path(maybe_path: str, base: Path) -> Path:
    """Resolve a path that may be absolute or relative to `base`."""
    p = Path(maybe_path)
    if p.is_absolute():
        return p
    return (base / p).resolve()


# -------- HDR → SDR tone mapping (HLG / PQ sources) --------------------------
#
# iPhone defaults to HLG HDR in Rec.2020 (and many mirrorless cameras ship PQ).
# If the source is HDR and we only downconvert bit depth (yuv420p10le → yuv420p)
# without tone-mapping, the output is 8-bit but still carries HLG/PQ transfer
# metadata. Players that honor the metadata (screen recorders, most social
# upload re-encodes) interpret 8-bit values in an HDR container and the result
# looks oversaturated / blown out. QuickTime on macOS can hide this locally —
# screen recording and uploaded renders cannot.
#
# Fix: detect HDR via color_transfer and prepend a zscale+tonemap chain to the
# vf graph so the output is clean Rec.709 SDR.

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # PQ (HDR10) and HLG

TONEMAP_CHAIN = (
    "zscale=t=linear:npl=100,"
    "format=gbrpf32le,"
    "zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv,"
    "format=yuv420p"
)


def is_hdr_source(video: Path) -> bool:
    """Return True if the source uses a PQ or HLG transfer function."""
    def _fetch() -> bool:
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=color_transfer",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
                capture_output=True, text=True, check=True,
            )
            return out.stdout.strip() in HDR_TRANSFERS
        except subprocess.CalledProcessError:
            return False

    return bool(_media_engine.probe_cached(video, "render:hdr", _fetch))


def is_portrait_source(video: Path) -> bool:
    """Return True if the displayed video is portrait, including rotation."""
    def _fetch() -> bool:
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries",
                 "stream=width,height:stream_side_data=rotation",
                 "-of", "json", str(video)],
                capture_output=True, text=True, check=True,
            )
            streams = json.loads(out.stdout).get("streams") or []
            if not streams:
                return False
            stream = streams[0]
            w, h = int(stream["width"]), int(stream["height"])

            # ffmpeg autorotates display-matrix side data before applying filters.
            # Swap coded dimensions for quarter-turns so the scale axis is selected
            # from the dimensions the filter actually sees. A plain metadata tag is
            # intentionally ignored because it does not guarantee autorotation.
            rotation = 0
            for side_data in stream.get("side_data_list") or []:
                if side_data.get("rotation") is not None:
                    rotation = side_data["rotation"]
                    break
            if int(round(float(rotation))) % 360 in (90, 270):
                w, h = h, w
            return h > w
        except (
            subprocess.CalledProcessError,
            json.JSONDecodeError,
            OSError,
            OverflowError,
            KeyError,
            TypeError,
            ValueError,
        ):
            return False

    return bool(_media_engine.probe_cached(video, "render:portrait", _fetch))


def parse_fps(value: str) -> str:
    """Validate and canonicalize an ffmpeg frame rate."""
    text = value.strip()
    if len(text) > 32 or not re.fullmatch(
        r"(?:[0-9]+(?:\.[0-9]+)?|[0-9]+/[0-9]+)", text
    ):
        raise argparse.ArgumentTypeError(
            "FPS must be a positive number or rational, e.g. 30 or 30000/1001"
        )
    try:
        rate = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise argparse.ArgumentTypeError(
            "FPS must be a positive number or rational, e.g. 30 or 30000/1001"
        ) from exc
    if rate <= 0:
        raise argparse.ArgumentTypeError("FPS must be greater than zero")
    # FFmpeg stores video rates as AVRational (signed 32-bit components).
    # Bounding the reduced fraction keeps every accepted canonical value safe
    # for ffmpeg and makes parse_fps(parse_fps(value)) idempotent.
    max_component = 2_147_483_647
    if rate.numerator > max_component or rate.denominator > max_component:
        raise argparse.ArgumentTypeError("FPS precision or magnitude is too large")
    return f"{rate.numerator}/{rate.denominator}"


def fps_float(rate: str) -> float:
    """The decimal value of a canonical rate, for frame-grid arithmetic."""
    return float(Fraction(rate))


def probe_source_fps(video: Path) -> str | None:
    """Return an ffmpeg-ready source rate, preferring the average frame rate.

    ``avg_frame_rate`` represents the observed average and is the better default
    for variable-frame-rate inputs. ``r_frame_rate`` remains a fallback for
    streams where the average is unavailable. Values are normalized to an exact
    rational so rates such as ``30000/1001`` survive without rounding.
    """
    def _fetch() -> str | None:
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=avg_frame_rate,r_frame_rate",
                 "-of", "json", str(video)],
                capture_output=True, text=True, check=True,
            )
            streams = json.loads(out.stdout).get("streams") or []
            if not streams:
                return None
            for field in ("avg_frame_rate", "r_frame_rate"):
                value = streams[0].get(field)
                if value and value != "0/0":
                    try:
                        return parse_fps(value)
                    except argparse.ArgumentTypeError:
                        continue
        except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
            return None
        return None

    return _media_engine.probe_cached(video, "render:fps", _fetch)


def detect_fps(video: Path) -> str:
    """Preserve the source's frame rate as a canonical rational.

    Kept under its old name because callers cache on the returned value; it now
    returns a rational string ("30000/1001"), not a rounded float, so an exact
    broadcast rate survives into the encode and the segment cache key.
    """
    return normalize_output_rate(probe_source_fps(video) or "24")


# Rates that are standards in their own right. A source reporting one of these is
# telling the truth and must not be "corrected" to a nearby integer.
# GOTCHA #5: a cloud-synced edit dir stalls the ffmpeg muxer intermittently
# ("Operation timed out", exit 196). One flaky segment must not kill a render, so
# each gets this many tries with a linear backoff before SegmentError.
SEGMENT_ATTEMPTS = 4
SEGMENT_RETRY_DELAY_S = 1.5

STANDARD_RATES = {
    "24/1", "25/1", "30/1", "50/1", "60/1",
    "24000/1001", "30000/1001", "60000/1001",
}
# ffmpeg accepts a bare integer too. Upstream's failed-probe fallback emits the
# string "24", and rewriting that to "24/1" would be a diff with no behaviour
# behind it — so an already-standard spelling passes through unchanged.
RATE_ALIASES = {"24", "25", "30", "50", "60"}
SNAP_TOLERANCE = 0.0005      # 0.05%


def normalize_output_rate(rate: str) -> str:
    """Snap an observed-but-nonstandard rate to the standard one it jitters around.

    A camera's clock is rarely exact. This fork's own phone footage declares
    r_frame_rate 30/1 but measures avg_frame_rate 212265000/7073729 (30.0075).
    Preserving that rational verbatim — upstream's rule, and correct for a genuine
    30000/1001 — makes the delivered file advertise a frame rate no platform
    expects, so it gets re-encoded on upload.

    Only a rate that is NOT itself a standard broadcast rational, and that sits
    within 0.05% of a standard integer rate, is snapped. A real 30000/1001 is in
    STANDARD_RATES and passes through untouched; so does anything genuinely odd.
    """
    if rate in STANDARD_RATES or rate in RATE_ALIASES:
        return rate
    try:
        observed = Fraction(rate)
    except (ValueError, ZeroDivisionError):
        return rate
    for standard in STANDARD_RATES:
        target = Fraction(standard)
        if abs(observed - target) / target <= SNAP_TOLERANCE:
            return standard
    return rate


# -------- Per-segment extraction (Rule 2 + Rule 3) --------------------------


def source_has_video(path: Path) -> bool:
    """False for an audio-only source (a narration bed with no footage)."""
    from _probe import probe_video  # same directory
    return bool(probe_video(path).get("has_video"))


def probe_stream_duration(path: Path, stream: str) -> float:
    """ffprobe a stream's duration in seconds (raises on failure)."""
    def _fetch() -> float:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", stream,
             "-show_entries", "stream=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=True).stdout.strip()
        return float(out)

    return float(_media_engine.probe_cached(path, f"render:stream_dur:{stream}", _fetch))


class SegmentError(SystemExit):
    """A segment is not a readable file of the length we asked for."""


def check_segment(out_path: Path, expected: float, grid: float) -> float:
    """Read one segment back and refuse anything that is not what we asked for.

    ffmpeg can exit 0 having written a torn file (48 bytes, `moov atom not
    found`). The concat then skips it silently, the film comes out one segment
    short, and every downstream gate stays green because
    `segment_durations.json` recorded the short total as if it were measured.
    Read-back is the only place that can tell; it returns the MEASURED video
    duration and raises `SegmentError` naming the file otherwise.
    """
    tolerance = 1.0 / grid + 1e-6
    try:
        pv = probe_stream_duration(out_path, "v:0")
        pa = probe_stream_duration(out_path, "a:0")
    except (subprocess.CalledProcessError, ValueError, OSError) as exc:
        raise SegmentError(f"{out_path} is not a readable segment: {exc}") from None
    if abs(pa - pv) > tolerance:
        raise SegmentError(
            f"{out_path} has audio {pa:.3f}s and video {pv:.3f}s — more than one "
            f"frame ({1.0 / grid:.4f}s) apart")
    if abs(pv - expected) > tolerance:
        raise SegmentError(
            f"{out_path} measures {pv:.3f}s but {expected:.3f}s was requested — off by "
            f"more than one frame ({1.0 / grid:.4f}s)")
    return pv


def check_total_duration(durations: list[float], ranges: list, grid: float) -> float:
    """The timeline about to be written must match the EDL's nominal total.

    One frame of slack per segment: each segment is allowed to land a frame off
    the grid, so N segments may drift N frames. Anything past that is not drift,
    it is a segment that never made it into the film.
    """
    nominal = sum(float(r["end"]) - float(r["start"]) for r in ranges)
    total = sum(durations)
    budget = (1.0 / grid) * max(1, len(ranges))
    if abs(total - nominal) > budget:
        raise SegmentError(
            f"the extracted timeline is {total:.3f}s but the EDL is nominal "
            f"{nominal:.3f}s — off by {abs(total - nominal):.3f}s, past the "
            f"{budget:.3f}s budget ({len(ranges)} segment(s) x 1 frame). A segment is "
            "missing or short; refusing to write segment_durations.json.")
    return total


def extract_segment(
    source: Path,
    seg_start: float,
    duration: float,
    grade_filter: str,
    out_path: Path,
    preview: bool = False,
    draft: bool = False,
    rate: str | None = None,
    fps: str | None = None,
    canvas: tuple[int, int] | None = None,
) -> float:
    """Extract a cut range as its own MP4 with grade + 30ms audio fades baked in.

    `-ss` before `-i` for fast accurate seeking. Scale to 1080p from 4K.
    Portrait sources (height > width) are scaled by height to preserve orientation.

    Quality ladder:
      - final (default): 1080p libx264 fast CRF 20
                         → screen/UI footage auto-detected: fast CRF 16
                           + `-tune stillimage` (keeps small text crisp)
      - preview:         1080p libx264 medium CRF 22 (evaluable for QC)
      - draft:           720p libx264 ultrafast CRF 28 (cut-point check only)

    Returns the MEASURED video track duration (vt) — audio is padded to it so
    both tracks always end together (see module docstring).
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Frame rate: use the rate the caller resolved once for the whole render.
    # Every segment must share it — the lossless concat (Rule 2, `-c copy`)
    # requires a uniform rate. When called standalone with no rate, preserve this
    # source's own rate; fall back to 24 only if it cannot be probed. The SAME
    # value drives the -t grid and the -r flag: computing the grid at 24 while
    # the encoder runs at, say, 30000/1001 makes the written -t land between
    # frames and the timeline drifts by a frame per segment.
    out_rate = rate or fps or normalize_output_rate(probe_source_fps(source) or "24")
    from _timecode import parse_rate_fraction, quantize_frames
    rate_frac = parse_rate_fraction(out_rate)
    grid = float(rate_frac)
    frames = quantize_frames(duration, rate_frac)
    tv = math.floor(float(frames / rate_frac) * 1000) / 1000

    # Two kinds of base. Footage is scaled and graded; a narration bed with no
    # picture gets a synthetic black canvas of the declared size instead, which is
    # what makes 「满屏画面 + 口播，没有素材」 expressible in one EDL. Until this
    # existed that mode had no path here at all and had to go through the visual
    # skill's own renderer, carrying its own audio handling.
    has_video = source_has_video(source)
    if has_video:
        portrait = is_portrait_source(source)
        if draft:
            scale = "scale=-2:1280" if portrait else "scale=1280:-2"
        else:
            scale = "scale=-2:1920" if portrait else "scale=1920:-2"
        vf_parts: list[str] = []
        if is_hdr_source(source):
            vf_parts.append(TONEMAP_CHAIN)
        vf_parts.append(scale)
        if grade_filter:
            vf_parts.append(grade_filter)
        vf = ",".join(vf_parts)
        inputs = ["-ss", f"{seg_start:.3f}", "-i", str(source)]
        map_args: list[str] = []
    else:
        bed_w, bed_h = canvas or (1920, 1080)
        if draft:
            ratio = 1280 / max(bed_w, bed_h)
            bed_w = (int(round(bed_w * ratio)) // 2) * 2
            bed_h = (int(round(bed_h * ratio)) // 2) * 2
        print(f"  narration bed: no video in {source.name}, "
              f"synthesising {bed_w}x{bed_h} black")

    # 10ms audio fades at both edges (Rule 3) — prevent pops. 10ms is the
    # user-tuned value: 30ms measurably swallowed the last word of a cut.
    fade_out_start = max(0.0, duration - 0.01)
    af = f"afade=t=in:st=0:d=0.01,afade=t=out:st={fade_out_start:.3f}:d=0.01"

    if draft:
        preset, crf, tune = "ultrafast", "28", None
    elif preview:
        preset, crf, tune = "medium", "22", None
    elif has_video and is_screen_content(source):
        # Screen recordings (fine text/UI) need stillimage tuning — generic
        # x264 rate control blurs small text even at moderate CRF.
        preset, crf, tune = "fast", "16", "stillimage"
        print(f"  screen content detected: stillimage, CRF 16 → {out_path.name}")
    else:
        preset, crf, tune = "fast", "20", None

    enc_mode = "draft" if draft else ("preview" if preview else "final")
    fps_args = ["-r", out_rate]

    if has_video:
        _media_engine.run_ffmpeg_encode(
            lambda enc_args: [
                "ffmpeg", "-y",
                *inputs,
                "-t", f"{tv:.3f}",
                *(["-vf", vf] if vf else []),
                *map_args,
                "-af", af,
                *enc_args,
                *fps_args,
                "-c:a", "pcm_s16le",
                "-bitexact",
                str(out_path),
            ],
            out_path,
            mode=enc_mode,
            crf=crf,
            preset=preset,
            tune=tune,
            pix_fmt="yuv420p",
        )
    else:
        cache_root = _media_engine.infer_cache_root(out_path) or (out_path.parent.parent / "_engineering" / ".cache")
        tpl_path = _media_engine.ensure_solid_template(
            cache_root, bed_w, bed_h, out_rate,
            color="black", mode=enc_mode, crf=crf, preset=preset,
        )
        cmd = [
            "ffmpeg", "-y",
            "-stream_loop", "-1", "-i", str(tpl_path),
            "-ss", f"{seg_start:.3f}", "-i", str(source),
            "-t", f"{tv:.3f}",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "copy",
            "-frames:v", str(frames),
            "-af", af,
            "-c:a", "pcm_s16le",
            "-bitexact",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    vt = probe_stream_duration(out_path, "v:0")
    if abs(vt - tv) > 0.001:
        # Video ended on a frame boundary past tv (tv + 1/fps); pad the PCM
        # audio to exactly the measured video track so tracks end together.
        fixed = out_path.with_name(out_path.stem + "_pad.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(out_path),
             "-c:v", "copy", "-af", f"apad=whole_dur={vt:.6f}",
             "-c:a", "pcm_s16le", "-bitexact", str(fixed)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        fixed.replace(out_path)
    return vt


def segment_cache_key(source: Path, start: float, duration: float,
                      grade_filter: str, preview: bool, draft: bool,
                      fps: str | None, canvas: tuple[int, int] | None = None) -> str:
    """Content key for one cached segment.

    The cache used to be validated by duration alone, so an EDL, grade, style or
    source change could silently reuse a segment holding different content.
    Everything that changes the pixels or the samples is part of the key,
    including the source file's size and mtime (a re-recorded source keeps the
    same path).
    """
    try:
        st = source.stat()
        src_sig = f"{source.resolve()}:{st.st_size}:{int(st.st_mtime_ns)}"
    except OSError:
        src_sig = str(source)
    payload = f"{src_sig}|{start:.3f}|{duration:.3f}|{grade_filter}|{preview}|{draft}|{fps}|{canvas}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def extract_all_segments(
    edl: dict,
    edit_dir: Path,
    preview: bool,
    draft: bool = False,
    fps: str | None = None,
    clips_tag: str = "base",
    use_cache: bool = True,
    edl_path: Path | None = None,
    allow_range_flags: bool = False,
) -> tuple[list[Path], list[float]]:
    """Extract every EDL range into edit_dir/clips_<tag>/seg_NN.mp4.

    Returns (ordered segment paths, MEASURED per-segment video durations) —
    the durations drive the concat guard and, through
    segment_durations.json, the caption timeline.

    A cached segment is reused only when its CONTENT KEY matches
    (source identity + range + grade + quality mode + fps); the key lives in
    clips_<tag>/manifest.json. Duration-only reuse is what let a stale segment
    render wrong content after an EDL change, so it is no longer the check.
    """
    resolved = resolve_grade_filter(edl.get("grade"))
    is_auto = resolved == "__AUTO__"
    clips_dir = edit_dir / f"clips_{clips_tag}"
    clips_dir.mkdir(parents=True, exist_ok=True)

    ranges = edl["ranges"]
    sources = edl["sources"]
    # Optional `canvas: [w, h]` — the frame size for a project whose base has no
    # picture at all (narration + a full-frame visual layer). Parsed once so every
    # segment shares it, exactly like the frame rate.
    raw_canvas = edl.get("canvas")
    canvas: tuple[int, int] | None = None
    if isinstance(raw_canvas, (list, tuple)) and len(raw_canvas) == 2:
        canvas = (int(raw_canvas[0]), int(raw_canvas[1]))

    manifest_path = clips_dir / "manifest.json"
    cache_manifest: dict[str, str] = {}
    if manifest_path.exists():
        try:
            cache_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache_manifest = {}

    # Resolve ONE output frame rate for the entire render and apply it to every
    # segment. The lossless concat (Rule 2, `-c copy`) requires all segments to
    # share a frame rate; probing per-segment diverges for multi-source EDLs that
    # mix rates (e.g. a 30fps and a 60fps source) and breaks the concat.
    # Explicit --fps wins; otherwise preserve the first source's rate.
    explicit_fps = fps is not None
    if explicit_fps:
        out_rate = parse_fps(str(fps))
    elif edl.get("fps"):
        out_rate = parse_fps(str(edl["fps"]))
    elif ranges:
        out_rate = normalize_output_rate(
            probe_source_fps(resolve_path(sources[ranges[0]["source"]], edit_dir)) or "24")
    else:
        out_rate = "24"

    seg_paths: list[Path] = []
    vts: list[float] = []
    if explicit_fps:
        origin = "forced"
    elif edl.get("fps"):
        origin = "from the EDL"
    elif ranges and not source_has_video(resolve_path(sources[ranges[0]["source"]], edit_dir)):
        origin = "default (the base has no picture)"
    else:
        origin = "from source"
    print(f"extracting {len(ranges)} segment(s) → {clips_dir.name}/  @ {out_rate} fps ({origin})")
    if is_auto:
        print("  (auto-grade per segment: analyzing each range)")
    grid = fps_float(out_rate)
    cache_root = edit_dir / "_engineering" / ".cache"

    # Prepare segment descriptors and check local + isolated content-addressed caches first.
    items: list[dict] = []
    for i, r in enumerate(ranges):
        src_name = r["source"]
        src_path = resolve_path(sources[src_name], edit_dir)
        start = float(r["start"])
        end = float(r["end"])
        duration = end - start
        speed = float(r.get("speed", 1.0) or 1.0)
        if speed != 1.0 or r.get("mute"):
            detail = []
            if speed != 1.0:
                detail.append(f"speed={speed}（duration_plan 按 speed 算、这里按原速）")
            if r.get("mute"):
                detail.append("mute=true（声音会原样进入成片）")
            msg = (f"range {i} 声明了 render.py 不消费的字段：" + "；".join(detail) +
                   "——音画/字幕会静默不同步。请移除这些字段（或改在执行分镜中处理），或显式加 --allow-range-flags")
            if not allow_range_flags:
                raise SystemExit(msg)
            print(f"  ! {msg}（--allow-range-flags 已放行）")
        tv = math.floor(math.ceil(duration * grid) / grid * 1000) / 1000
        out_path = clips_dir / f"seg_{i:02d}_{src_name}.mp4"
        seg_filter = (
            auto_grade_for_clip(src_path, start=start, duration=duration, verbose=False)[0]
            if is_auto else resolved
        )
        key = segment_cache_key(src_path, start, duration, seg_filter or "", preview, draft, out_rate, canvas=canvas)
        items.append({
            "index": i,
            "src_name": src_name,
            "src_path": src_path,
            "start": start,
            "end": end,
            "duration": duration,
            "tv": tv,
            "out_path": out_path,
            "seg_filter": seg_filter,
            "key": key,
            "note": r.get("beat") or r.get("note") or "",
            "vt": None,
        })

    pending: list[dict] = []
    for item in items:
        out_path = item["out_path"]
        tv = item["tv"]
        key = item["key"]
        i = item["index"]
        if use_cache and out_path.exists() and cache_manifest.get(out_path.name) == key:
            try:
                item["vt"] = check_segment(out_path, tv, grid)
                continue
            except SegmentError as exc:
                print(f"  [{i:02d}] cached segment unusable — re-extracting ({exc})")

        isolated_seg = _media_engine.segment_cache_path(cache_root, key)
        if use_cache and isolated_seg.is_file():
            try:
                pv = check_segment(isolated_seg, tv, grid)
                _media_engine.atomic_store_file(isolated_seg, out_path)
                item["vt"] = pv
                cache_manifest[out_path.name] = key
                continue
            except (SegmentError, OSError):
                isolated_seg.unlink(missing_ok=True)
        pending.append(item)

    def _run_one(item: dict) -> tuple[int, float]:
        i = item["index"]
        src_name = item["src_name"]
        src_path = item["src_path"]
        start = item["start"]
        end = item["end"]
        duration = item["duration"]
        tv = item["tv"]
        out_path = item["out_path"]
        seg_filter = item["seg_filter"]
        key = item["key"]
        note = item["note"]

        print(f"  [{i:02d}] {src_name}  {start:7.2f}-{end:7.2f}  ({duration:5.2f}s)  {note}")
        if is_auto:
            print(f"        grade: {seg_filter or '(none)'}")
        vt = None
        attempts = SEGMENT_ATTEMPTS
        for attempt in range(1, attempts + 1):
            try:
                extract_segment(src_path, start, duration, seg_filter, out_path,
                                preview=preview, draft=draft, rate=out_rate, canvas=canvas)
                vt = check_segment(out_path, tv, grid)
                break
            except (SegmentError, subprocess.CalledProcessError) as exc:
                out_path.unlink(missing_ok=True)
                if attempt == attempts:
                    raise SegmentError(
                        f"segment [{i:02d}] {src_name} {start:.2f}-{end:.2f} could not be "
                        f"extracted after {attempts} attempts.\n"
                        f"  file:  {out_path}\n"
                        f"  asked: {tv:.3f}s\n"
                        f"  {exc}") from None
                delay = SEGMENT_RETRY_DELAY_S * attempt
                print(f"  [{i:02d}] retry {attempt}/{attempts - 1} in {delay:.1f}s "
                      f"— {exc}")
                time.sleep(delay)
        assert vt is not None
        if out_path.is_file() and out_path.stat().st_size > 0:
            try:
                _media_engine.atomic_store_file(out_path, _media_engine.segment_cache_path(cache_root, key))
            except OSError:
                pass
        return i, vt

    for idx, vt in _media_engine.render_tasks_concurrent(pending, _run_one, max_workers=_media_engine.DEFAULT_MAX_WORKERS):
        items[idx]["vt"] = vt
        cache_manifest[items[idx]["out_path"].name] = items[idx]["key"]

    seg_paths = [item["out_path"] for item in items]
    vts = [float(item["vt"]) for item in items]

    (clips_dir / "manifest.json").write_text(
        json.dumps(cache_manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    # Measured per-segment durations, bound to the EDL that produced them.
    # Caption offsets must come from here — the nominal Σ(end-start) is not what
    # the encoder emitted (frame-grid rounding is only known post-hoc), and
    # building an SRT on the nominal total desynchronises it by up to a second.
    # The total is asserted against the EDL BEFORE anything is written: a short
    # total used to be recorded as if it were measured, which made every
    # downstream gate agree with a film that was missing a segment.
    check_total_duration(vts, ranges, grid)
    dur_file = edit_dir / "segment_durations.json"
    blob = {}
    if dur_file.exists():
        try:
            blob = json.loads(dur_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            blob = {}
    if not isinstance(blob, dict):
        blob = {}
    resolved_edl = edl_path or ((edit_dir / "edl.json") if (edit_dir / "edl.json").is_file() else None)
    current_digest, legacy_v1_digest, legacy_digest = _file_digests(resolved_edl) if resolved_edl else (None, None, None)
    blob[clips_tag] = {
        "durations": [round(v, 6) for v in vts],
        "total_s": round(sum(vts), 6),
        "edl_sha256": current_digest,
        "fps": grid,
    }
    pruned = prune_stale_duration_records(
        blob, current_digest, accepted_digests=(current_digest, legacy_v1_digest, legacy_digest)
    )
    if pruned:
        print(f"  · 已清理过期 EDL 时长记录：{', '.join(pruned)}")
    dur_file.write_text(json.dumps(blob, ensure_ascii=False, indent=1), encoding="utf-8")

    return seg_paths, vts


# -------- Lossless concat ----------------------------------------------------


def concat_segments(segment_paths: list[Path], out_path: Path, edit_dir: Path,
                    expected_duration: float) -> None:
    """Lossless concat via the concat demuxer, then a single final AAC encode.

    The expected-duration guard catches silent concat corruption: a torn
    segment file (e.g. from a concurrent render writing the same clips dir)
    makes ffmpeg skip it and exit 0 — the duration check catches the loss.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    concat_list = edit_dir / f"_concat_{out_path.stem}.txt"
    concat_list.write_text("".join(f"file '{p.resolve()}'\n" for p in segment_paths))

    raw = out_path.with_name(out_path.stem + "_raw.mp4")
    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_list),
        "-c", "copy",
        "-bitexact",
        str(raw),
    ]
    print(f"concat → {out_path.name}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    got = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(raw)],
        capture_output=True, text=True, check=True).stdout.strip())
    if abs(got - expected_duration) > 0.5:
        raise SystemExit(
            f"concat duration mismatch: expected {expected_duration:.2f}s, got {got:.2f}s — "
            "a segment file was likely corrupted (concurrent renders sharing the clips dir?); "
            "delete the clips dir and re-render without concurrent runs")

    # Single AAC encode for the whole timeline (per-segment AAC would re-encode
    # and drift; the segments are PCM and already padded to the video grid)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
         "-movflags", "+faststart", "-bitexact", str(out_path)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    raw.unlink(missing_ok=True)
    concat_list.unlink(missing_ok=True)


# -------- Loudness normalization (social-ready audio) -----------------------


# Social-media standard: -14 LUFS integrated, -1 dBTP peak, LRA 11 LU.
# Matches YouTube / Instagram / TikTok / X / LinkedIn normalization targets.
LOUDNORM_I = -14.0
LOUDNORM_TP = -1.0
LOUDNORM_LRA = 11.0


def measure_loudness(video_path: Path) -> dict[str, str] | None:
    """Run ffmpeg loudnorm first pass and parse the JSON measurement.

    Returns a dict with measured_i, measured_tp, measured_lra, measured_thresh,
    target_offset, or None if measurement failed.
    """
    filter_str = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}:print_format=json"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostats",
        "-i", str(video_path),
        "-af", filter_str,
        "-vn", "-f", "null", "-bitexact", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    # loudnorm prints the JSON to stderr at the end of the run
    stderr = proc.stderr

    # Find the JSON block — loudnorm output contains a `{ ... }` block
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(stderr[start : end + 1])
    except json.JSONDecodeError:
        return None
    needed = {"input_i", "input_tp", "input_lra", "input_thresh", "target_offset"}
    if not needed.issubset(data.keys()):
        return None
    return data


def apply_loudnorm_two_pass(
    input_path: Path,
    output_path: Path,
    preview: bool = False,
) -> bool:
    """Run two-pass loudnorm on input_path, write normalized copy to output_path.

    Returns True on success, False if measurement failed (caller should fall
    back to copying the input unchanged).

    In preview mode, skips the measurement pass and uses a one-pass approximation
    for speed. Final mode always does the proper two-pass.
    """
    if preview:
        # One-pass approximation — faster, slightly less accurate.
        filter_str = f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-nostats",
            "-i", str(input_path),
            "-c:v", "copy",
            "-af", filter_str,
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            "-bitexact",
            str(output_path),
        ]
        print(f"  loudnorm (1-pass preview) → {output_path.name}")
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return True

    # Full two-pass
    print(f"  loudnorm pass 1: measuring {input_path.name}")
    measurement = measure_loudness(input_path)
    if measurement is None:
        print("  loudnorm measurement failed — falling back to 1-pass")
        return apply_loudnorm_two_pass(input_path, output_path, preview=True)

    print(f"    measured: I={measurement['input_i']} LUFS  "
          f"TP={measurement['input_tp']}  LRA={measurement['input_lra']}")

    filter_str = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
        f":measured_I={measurement['input_i']}"
        f":measured_TP={measurement['input_tp']}"
        f":measured_LRA={measurement['input_lra']}"
        f":measured_thresh={measurement['input_thresh']}"
        f":offset={measurement['target_offset']}"
        f":linear=true"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostats",
        "-i", str(input_path),
        "-c:v", "copy",
        "-af", filter_str,
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        "-bitexact",
        str(output_path),
    ]
    print(f"  loudnorm pass 2: normalizing → {output_path.name}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return True


# -------- Final compositing (Rule 1 + Rule 4) -------------------------------


def _rate_value(raw: str | None) -> float | None:
    if not raw or raw == "0/0":
        return None
    try:
        return float(Fraction(str(raw)))
    except (ValueError, ZeroDivisionError):
        return None


def _verify_overlay_layer(
    path: Path,
    *,
    kind: str = "alpha",
    declared_duration: float | None = None,
    expected_fps: float | None = None,
    expected_size: tuple[int, int] | None = None,
    duration_tolerance: float = 0.05,
) -> list[str]:
    from _probe import alpha_range, pix_fmt_has_alpha
    info = probe_video(path)
    name = path.name
    if not info["exists"]:
        return [f"{name}: 文件不存在（{path}）"]
    if not info["has_video"]:
        return [f"{name}: 没有视频流"]
    hard: list[str] = []
    if kind == "alpha":
        if not pix_fmt_has_alpha(info["pix_fmt"]):
            hard.append(f"{name}: 声明为 alpha 层，但像素格式是 {info['pix_fmt']}，没有 alpha 通道")
        else:
            rng = alpha_range(path)
            if rng is not None and rng[0] >= 250:
                hard.append(f"{name}: alpha 通道全不透明（{rng}）")
    elif kind != "opaque":
        hard.append(f"{name}: 未知的 kind={kind!r}（应为 alpha 或 opaque）")
    if declared_duration is not None and info["duration"] is not None:
        drift = abs(info["duration"] - declared_duration)
        if drift > duration_tolerance:
            hard.append(f"{name}: 实际时长 {info['duration']:.3f}s 与声明 {declared_duration:.3f}s 相差 {drift:.3f}s")
    if expected_fps is not None:
        observed = _rate_value(info["avg_frame_rate"]) or _rate_value(info["r_frame_rate"])
        if observed is not None and abs(observed - expected_fps) > 0.01:
            hard.append(f"{name}: 帧率 {observed:g} 与底片 {expected_fps:g} 不一致")
    if expected_size is not None and info["width"] and info["height"]:
        if (info["width"], info["height"]) != tuple(expected_size):
            hard.append(f"{name}: 尺寸 {info['width']}x{info['height']} 与画布 {expected_size[0]}x{expected_size[1]} 不一致")
    return hard


def build_final_composite(
    base_path: Path,
    overlays: list[dict],
    subtitles_path: Path | None,
    out_path: Path,
    edit_dir: Path,
    subtitle_style: str = SUB_FORCE_STYLE,
) -> None:
    """Final pass: base → overlays (PTS-shifted) → subtitles LAST → out.

    If there are no overlays and no subtitles, just copy base to out.
    `subtitle_style` comes from the EDL's optional `subtitle_style` field;
    defaults to the shipped bold-overlay style.

    Overlays are verified BEFORE the filtergraph runs. An overlay that cannot be
    composited (no alpha plane, alpha baked opaque, wrong rate, wrong duration)
    does not fail loudly on its own — it produces a plausible wrong video, and a
    render is where noticing that gets expensive. 2026-09-15: a WebM 花字 layer
    rendered on an ffmpeg built without libvpx alpha support decoded as fully
    opaque, covered the base, and the problem surfaced only after a six-minute
    render. The check costs about a second.
    """
    has_overlays = bool(overlays)
    has_subs = subtitles_path is not None and subtitles_path.exists()

    if has_overlays:
        base_info = probe_video(base_path)
        base_fps = None
        for field in ("avg_frame_rate", "r_frame_rate"):
            value = base_info.get(field)
            if value and value != "0/0":
                try:
                    base_fps = float(Fraction(value))
                except (ValueError, ZeroDivisionError):
                    base_fps = None
                break
        expected_size = (base_info["width"], base_info["height"]) \
            if base_info["width"] and base_info["height"] else None
        problems: list[str] = []
        for ov in overlays:
            problems.extend(_verify_overlay_layer(
                resolve_path(ov["file"], edit_dir),
                kind=str(ov.get("kind", "alpha")),
                declared_duration=ov.get("duration"),
                expected_fps=base_fps,
                expected_size=expected_size,
            ))
        if problems:
            raise SystemExit(
                "拒绝合成——覆盖层不满足接口约定：\n  " + "\n  ".join(problems))

    if not has_overlays and not has_subs:
        # Nothing to do — just rename/copy base to final name
        run(["ffmpeg", "-y", "-i", str(base_path), "-c", "copy", "-bitexact",
             str(out_path)], quiet=True)
        return

    # Fast path: a single OPAQUE overlay that covers the whole base IS the frame,
    # so the base contributes only its audio. Muxing with `-c:v copy` beats
    # compositing here because compositing would re-encode the entire visual layer
    # a second time (HyperFrames already encoded it once), costing a generation of
    # quality and a full-length encode for no visual change. This is also the
    # 「满屏画面 + 口播」 path: the base is a synthetic black bed carrying the cut
    # narration, and its picture is meant to be discarded.
    if len(overlays) == 1 and not has_subs:
        ov = overlays[0]
        if str(ov.get("kind", "alpha")) == "opaque":
            base_dur = probe_video(base_path).get("duration") or 0.0
            start = float(ov["start_in_output"])
            end = start + float(ov["duration"])
            if start <= 0.05 and (base_dur == 0.0 or end >= base_dur - 0.05):
                print(f"compositing → {out_path.name}")
                print("  满屏不透明覆盖层：视频流直接 copy，只替换音轨（不重编码画面）")
                run(["ffmpeg", "-y",
                     "-i", str(resolve_path(ov["file"], edit_dir)),
                     "-i", str(base_path),
                     "-map", "0:v", "-map", "1:a",
                     "-c:v", "copy", "-c:a", "copy",
                     "-movflags", "+faststart", "-bitexact", str(out_path)], quiet=True)
                return

    inputs: list[str] = ["-i", str(base_path)]
    for ov in overlays:
        ov_path = resolve_path(ov["file"], edit_dir)
        inputs += ["-i", str(ov_path)]

    filter_parts: list[str] = []
    # PTS-shift every overlay so its frame 0 lands at start_in_output
    for idx, ov in enumerate(overlays, start=1):
        t = float(ov["start_in_output"])
        filter_parts.append(f"[{idx}:v]setpts=PTS-STARTPTS+{t}/TB[a{idx}]")

    # Chain overlays on top of base
    current = "[0:v]"
    for idx, ov in enumerate(overlays, start=1):
        t = float(ov["start_in_output"])
        dur = float(ov["duration"])
        end = t + dur
        next_label = f"[v{idx}]"
        # eof_action=pass:repeatlast=0 — when the overlay's own frames run out,
        # pass the base through and do NOT hold the overlay's last frame. Without
        # it the overlay freezes over the base for the rest of the timeline.
        filter_parts.append(
            f"{current}[a{idx}]overlay=enable='between(t,{t:.3f},{end:.3f})"
            f":eof_action=pass:repeatlast=0'{next_label}"
        )
        current = next_label

    # Subtitles LAST — Rule 1
    if has_subs:
        subs_abs = str(subtitles_path.resolve()).replace(":", r"\:").replace("'", r"\'")
        filter_parts.append(
            f"{current}subtitles='{subs_abs}':force_style='{subtitle_style}'[outv]"
        )
        out_label = "[outv]"
    else:
        # Rename the last overlay output to [outv] for consistency
        if has_overlays:
            filter_parts.append(f"{current}null[outv]")
            out_label = "[outv]"
        else:
            out_label = "[0:v]"

    filter_complex = ";".join(filter_parts)

    crf = "18"
    tune_args: list[str] = []
    if is_screen_content(base_path):
        # Base is screen footage — keep text crisp through the final re-encode
        crf = "16"
        tune_args = ["-tune", "stillimage"]
        print("  screen content detected: stillimage, CRF 16 (composite)")

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", out_label,
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "fast", "-crf", crf, *tune_args,
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        "-bitexact",
        str(out_path),
    ]
    print(f"compositing → {out_path.name}")
    print(f"  overlays: {len(overlays)}, subtitles: {'yes' if has_subs else 'no'}")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


# -------- Main ---------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description="Render a video from an EDL")
    ap.add_argument("edl", type=Path, help="Path to edl.json")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output video path")
    ap.add_argument(
        "--preview",
        action="store_true",
        help="Preview mode: 1080p, medium, CRF 22 — evaluable for QC, faster than final.",
    )
    ap.add_argument(
        "--draft",
        action="store_true",
        help="Draft mode: 720p, ultrafast, CRF 28 — cut-point verification only.",
    )
    ap.add_argument(
        "--no-subtitles",
        action="store_true",
        help="Skip subtitles even if the EDL references one",
    )
    ap.add_argument(
        "--allow-range-flags",
        action="store_true",
        help="Allow ranges with speed/mute, which render.py does not apply (audio/subtitle drift).",
    )
    ap.add_argument(
        "--no-loudnorm",
        action="store_true",
        help="Skip audio loudness normalization. Default is on (-14 LUFS, -1 dBTP, LRA 11).",
    )
    ap.add_argument(
        "--fps",
        type=parse_fps,
        default=None,
        help="Output frame rate. Default: preserve the source's frame rate "
             "(falls back to 24 if it can't be probed). Pass e.g. --fps 30 or "
             "--fps 30000/1001 to force.",
    )
    ap.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore cached segments (re-extract everything). Use after any EDL/grade change.",
    )
    args = ap.parse_args()

    edl_path = args.edl.resolve()
    if not edl_path.exists():
        sys.exit(f"edl not found: {edl_path}")

    edl = json.loads(edl_path.read_text())
    edit_dir = edl_path.parent
    out_path = args.output.resolve()

    # Fail in the first second, not after extract+concat. Only a probe that
    # positively reports "no libass" blocks; a probe that itself breaks must not.
    if edl.get("subtitles") and not args.no_subtitles:
        try:
            import probe_env
            caps = probe_env.ffmpeg_capabilities().get("filters", {})
        except Exception:  # noqa: BLE001 - a broken probe must never block a render
            caps = {}
        if caps and not caps.get("subtitles"):
            sys.exit(
                "ffmpeg 没有 libass（subtitles/ass 滤镜），无法把字幕烧进画面。"
                "改用 --no-subtitles 并外挂 SRT，或安装带 libass 的 ffmpeg；"
                "本条不能静默降级，因为成片合同里写的是烧录字幕。")

    # The output frame rate is resolved ONCE inside extract_all_segments, which
    # knows the precedence (explicit --fps → the EDL's `fps` → the first source's
    # stream rate → 24). Pre-filling args.fps here, as this used to, made the
    # resolution report "(forced)" for a rate nobody chose and made an audio-only
    # project impossible to declare, because a fallback is indistinguishable from
    # a decision.

    # 1. Extract per-segment (auto-grade per range if EDL grade is "auto").
    #    The clips dir is per-OUTPUT (clips_<out.stem>), so concurrent renders
    #    of different outputs never overwrite each other's segments.
    segment_paths, vts = extract_all_segments(
        edl, edit_dir, preview=args.preview, draft=args.draft, fps=args.fps,
        clips_tag=out_path.stem, use_cache=not args.no_cache, edl_path=edl_path,
    )

    # 2. Concat → base (guarded; includes the single final AAC encode)
    if args.draft:
        base_name = "base_draft.mp4"
    elif args.preview:
        base_name = "base_preview.mp4"
    else:
        base_name = "base.mp4"
    base_path = edit_dir / base_name
    concat_segments(segment_paths, base_path, edit_dir, sum(vts))

    # 3. Subtitles: build if requested, resolve final path
    subs_path: Path | None = None
    if not args.no_subtitles:
        if edl.get("subtitles"):
            subs_path = resolve_path(edl["subtitles"], edit_dir)
            if not subs_path.exists():
                print(f"warning: subtitles path in EDL does not exist: {subs_path}")
                subs_path = None

    # 4. Composite (overlays + subtitles LAST) → intermediate (pre-loudnorm) path
    overlays = edl.get("overlays") or []
    subtitle_style = edl.get("subtitle_style") or SUB_FORCE_STYLE
    if args.no_loudnorm:
        # Composite directly to final output
        build_final_composite(base_path, overlays, subs_path, out_path, edit_dir, subtitle_style)
    else:
        # Composite to a temp file, then run loudnorm → final output
        tmp_composite = out_path.with_suffix(".prenorm.mp4")
        build_final_composite(base_path, overlays, subs_path, tmp_composite, edit_dir, subtitle_style)
        # NOTE: loudnorm with linear=true (the two-pass path) TRIMS the audio
        # tail by ~0.5s — measured eating the final word of a real deliverable.
        # Use --no-loudnorm when the last word matters (or polish voice via
        # audio_mix.py), and verify the final deliverable with verify_delivery.py.
        print("loudness normalization → social-ready (-14 LUFS / -1 dBTP / LRA 11)")
        print("  warning: linear two-pass loudnorm can trim ~0.5s of the tail — prefer --no-loudnorm + audio_mix.py and verify with verify_delivery.py")
        apply_loudnorm_two_pass(tmp_composite, out_path, preview=args.draft)
        tmp_composite.unlink(missing_ok=True)

    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"\ndone: {out_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
