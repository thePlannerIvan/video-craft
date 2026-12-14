#!/usr/bin/env python3
"""Surgical inter-sentence / inter-word pause breath attenuation (0.000s drift).

Protects all speech syllables (including soft sentence-final vowels and unvoiced
consonants s/f/sh/x/q/ch/p/t/k) with p50-anchored dual-band speech detection
(<400Hz vocal fundamental + spectral-tilt & HF-ratio gating), wide morphological
dilation (110ms pre, 120ms post), optional word-interval hard protection, and
airflow-only valley filtering before attenuating genuine >=140ms pause breaths
toward a natural -58 dBFS room floor with 45ms Hann fades.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy import signal

DEFAULT_FLOOR_DB = -62.0
DEFAULT_MIN_GAIN = 0.015  # up to -36.5 dB attenuation so even -25 dBFS breaths reach -62 dBFS
DEFAULT_FADE_MS = 35.0
BREATH_DETECT_THRESHOLD_DB = -48.0
MIN_VALLEY_MS = 140.0
PRE_DILATE_MS = 110.0
POST_DILATE_MS = 110.0
MAX_PROTECTED_SPEECH_DELTA_DB = 0.1
DEFAULT_WORD_PRE_PAD_MS = 60.0
DEFAULT_WORD_POST_PAD_MS = 100.0


class DebreathInvariantError(RuntimeError):
    """Raised when sample-count or protected-speech energy invariants fail."""


def load_word_intervals(path: Path) -> list[tuple[float, float]]:
    """Load spoken (start_sec, end_sec) intervals from caption_words.json, captions.json, timeline.json, or transcript JSON."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        items = (
            data.get("words")
            or data.get("cues")
            or data.get("entries")
            or data.get("steps")
            or data.get("segments")
            or []
        )
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError(f"Unsupported word-interval JSON shape in {path}")

    intervals: list[tuple[float, float]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type is not None and item_type != "word":
            continue
        if item.get("visualOnly") is True or item.get("kind") == "visual-only":
            continue
        t0 = item.get("out_start")
        t1 = item.get("out_end")
        if t0 is None or t1 is None:
            t0 = item.get("output_start")
            t1 = item.get("output_end")
        if t0 is None or t1 is None:
            t0 = item.get("start")
            t1 = item.get("end")
        if t0 is None or t1 is None:
            ms0, ms1 = item.get("startMs"), item.get("endMs")
            if ms0 is not None and ms1 is not None:
                t0 = float(ms0) / 1000.0
                t1 = float(ms1) / 1000.0
        if t0 is None or t1 is None:
            continue
        s, e = float(t0), float(t1)
        if math.isfinite(s) and math.isfinite(e) and e > s:
            intervals.append((max(0.0, s), e))
    intervals.sort()
    return intervals


def _lowpass_400hz_zero_phase(mono_f64: np.ndarray, sr: int) -> np.ndarray:
    """Apply 2nd-order zero-phase Butterworth low-pass at 400 Hz (sosfiltfilt)."""
    n_samples = len(mono_f64)
    if n_samples < 4 or sr <= 0:
        return mono_f64
    cutoff = min(400.0, sr * 0.45)
    sos = signal.butter(2, cutoff, btype="low", fs=sr, output="sos")
    # sosfiltfilt default padlen is 3 * (2 * n_sections + 1) = 9; clamp for very short arrays
    padlen = min(9, n_samples - 1)
    return signal.sosfiltfilt(sos, mono_f64, padlen=padlen)


def _compute_frame_features(
    mono_norm: np.ndarray,
    sr: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, int]:
    """Compute 20ms/10ms frame RMS, <400Hz low-band RMS, and SR-normalized HF ratio."""
    n_samples = len(mono_norm)
    hop = max(1, int(round(sr * 0.010)))
    win = max(2, int(round(sr * 0.020)))
    n_frames = n_samples // hop
    if n_frames == 0:
        empty = np.zeros(0, dtype=np.float32)
        return empty, empty, empty, hop, win

    mono_f64 = np.asarray(mono_norm, dtype=np.float64)
    low_band = _lowpass_400hz_zero_phase(mono_f64, sr)

    rms_db = np.empty(n_frames, dtype=np.float32)
    low_db = np.empty(n_frames, dtype=np.float32)
    hf_ratio = np.empty(n_frames, dtype=np.float32)

    eps = 1e-9
    sr_scale = float(sr) / 48000.0
    n_full = ((n_samples - win) // hop + 1) if n_samples >= win else 0
    if n_full > 0:
        f_seg = sliding_window_view(mono_f64, win)[::hop][:n_full]
        f_low = sliding_window_view(low_band, win)[::hop][:n_full]
        ms = np.einsum("ij,ij->i", f_seg, f_seg) / win
        lms = np.einsum("ij,ij->i", f_low, f_low) / win
        rms = np.sqrt(ms)
        diff_sq = np.diff(mono_f64) ** 2
        f_diff = sliding_window_view(diff_sq, win - 1)[::hop][:n_full]
        dms = np.sum(f_diff, axis=1) / (win - 1)
        rms_db[:n_full] = 20.0 * np.log10(rms + eps)
        low_db[:n_full] = 20.0 * np.log10(np.sqrt(lms) + eps)
        hf_ratio[:n_full] = (np.sqrt(dms) / (rms + eps)) * sr_scale

    for fi in range(n_full, n_frames):
        s0 = fi * hop
        s1 = min(n_samples, s0 + win)
        seg = mono_f64[s0:s1]
        lseg = low_band[s0:s1]
        rms = math.sqrt(float(np.mean(seg * seg)))
        lms = float(np.mean(lseg * lseg))
        dms = float(np.mean(np.diff(seg) ** 2)) if len(seg) > 1 else 0.0
        rms_db[fi] = 20.0 * math.log10(rms + eps)
        low_db[fi] = 20.0 * math.log10(math.sqrt(lms) + eps)
        hf_ratio[fi] = (math.sqrt(dms) / (rms + eps)) * sr_scale

    return rms_db, low_db, hf_ratio, hop, win


def analyze_pause_breaths(
    mono_norm: np.ndarray,
    sr: int,
    *,
    breath_threshold_db: float = BREATH_DETECT_THRESHOLD_DB,
    adaptive: bool = True,
    protected_intervals: list[tuple[float, float]] | None = None,
    word_pre_pad_ms: float = DEFAULT_WORD_PRE_PAD_MS,
    word_post_pad_ms: float = DEFAULT_WORD_POST_PAD_MS,
    _precomputed_features: tuple[np.ndarray, np.ndarray, np.ndarray, int, int] | None = None,
) -> dict[str, Any]:
    """Detect protected speech, dilated speech mask, word protection, and genuine breathy >=140ms pause valleys."""
    if _precomputed_features is not None:
        rms_db, low_db, hf_ratio, hop, win = _precomputed_features
    else:
        rms_db, low_db, hf_ratio, hop, win = _compute_frame_features(mono_norm, sr)
    n_frames = len(rms_db)
    if n_frames == 0:
        empty_bool = np.zeros(0, dtype=bool)
        return {
            "hop": hop,
            "win": win,
            "rms_db": rms_db,
            "speech": empty_bool,
            "word_mask": empty_bool,
            "protected_eval_mask": empty_bool,
            "dilated": empty_bool,
            "valleys": [],
            "breath_valley_spans": [],
            "valley_stats": [],
            "pause_valleys": 0,
            "breath_valleys": 0,
            "pause_breath_max_db": None,
            "pause_breath_mean_db": None,
        }

    ref_shift = 0.0
    voiced_gate = -41.0
    low_gate = -39.0
    loud_gate = -22.0
    if adaptive:
        active_frames = rms_db[rms_db > -55.0]
        if len(active_frames) > 0:
            p50 = float(np.percentile(active_frames, 50))
            ref_shift = min(0.0, max(-20.0, p50 - (-20.0)))
            voiced_gate = max(-52.0, min(-36.0, p50 - 21.0))
            low_gate = max(-52.0, min(-36.0, p50 - 19.0))
            loud_gate = max(-38.0, min(-20.0, p50 - 2.0))

    eff_breath_thresh = breath_threshold_db + ref_shift
    tilt = low_db - rms_db
    voiced = (rms_db > voiced_gate) & (hf_ratio < 0.24) & (tilt > -10.0)
    speech = voiced | (low_db > low_gate) | (rms_db > loud_gate)

    pre_frames = max(1, int(round((PRE_DILATE_MS / 1000.0) * sr / hop)))
    post_frames = max(1, int(round((POST_DILATE_MS / 1000.0) * sr / hop)))
    # Asymmetric dilation: speech[j] spreads pre_frames left and post_frames right.
    padded_sp = np.pad(speech, (post_frames, pre_frames), mode="constant", constant_values=False)
    dilated = sliding_window_view(padded_sp, pre_frames + post_frames + 1).any(axis=1)

    word_mask = np.zeros(n_frames, dtype=bool)
    if protected_intervals:
        pre_pad_s = max(0.0, word_pre_pad_ms / 1000.0)
        post_pad_s = max(0.0, word_post_pad_ms / 1000.0)
        for t0, t1 in protected_intervals:
            w0 = max(0, int(math.floor(t0 * sr / hop)))
            w1 = min(n_frames, max(w0 + 1, int(math.ceil(t1 * sr / hop))))
            if w0 < n_frames and w1 > 0:
                word_mask[w0:w1] = True
            p0 = max(0, int(math.floor(max(0.0, t0 - pre_pad_s) * sr / hop)))
            p1 = min(n_frames, max(p0 + 1, int(math.ceil((t1 + post_pad_s) * sr / hop))))
            if p0 < n_frames and p1 > 0:
                dilated[p0:p1] = True

    min_gap_frames = max(1, int(round((MIN_VALLEY_MS / 1000.0) * sr / hop)))
    gap_mask = ~dilated
    padded = np.concatenate(([False], gap_mask, [False]))
    starts = np.flatnonzero(~padded[:-1] & padded[1:])
    ends = np.flatnonzero(padded[:-1] & ~padded[1:])

    valleys: list[tuple[int, int]] = []
    breath_valley_spans: list[tuple[int, int]] = []
    valley_stats: list[dict[str, Any]] = []
    for st, en in zip(starts, ends):
        st_i, en_i = int(st), int(en)
        if (en_i - st_i) < min_gap_frames:
            dilated[st_i:en_i] = True
            continue
        seg_r = rms_db[st_i:en_i]
        seg_t = tilt[st_i:en_i]
        seg_hf = hf_ratio[st_i:en_i]
        # Only attenuate valleys containing genuine unvoiced airflow (never room tone or soft voiced tails).
        has_breath = bool(np.any((seg_r > eff_breath_thresh) & (seg_hf >= 0.22) & (seg_t <= -10.0)))
        valleys.append((st_i, en_i))
        if has_breath:
            breath_valley_spans.append((st_i, en_i))
        valley_stats.append({
            "start_s": round(st_i * hop / sr, 3),
            "end_s": round(en_i * hop / sr, 3),
            "max_db": round(float(np.max(seg_r)), 2),
            "mean_db": round(float(np.mean(seg_r)), 2),
            "has_breath": has_breath,
        })

    breathy = [v for v in valley_stats if v["has_breath"]]
    max_db = max((v["max_db"] for v in valley_stats), default=None)
    mean_db = (
        round(sum(v["mean_db"] for v in breathy) / len(breathy), 2)
        if breathy
        else (round(sum(v["mean_db"] for v in valley_stats) / len(valley_stats), 2) if valley_stats else None)
    )

    return {
        "hop": hop,
        "win": win,
        "rms_db": rms_db,
        "speech": speech,
        "word_mask": word_mask,
        "protected_eval_mask": speech | word_mask,
        "dilated": dilated,
        "valleys": valleys,
        "breath_valley_spans": breath_valley_spans,
        "valley_stats": valley_stats,
        "pause_valleys": len(valleys),
        "breath_valleys": len(breathy),
        "pause_breath_max_db": max_db,
        "pause_breath_mean_db": mean_db,
    }


def _to_normalized_float(pcm: np.ndarray) -> tuple[np.ndarray, str, int]:
    """Convert int/float PCM array to float64 normalized to [-1.0, 1.0]."""
    arr = np.asarray(pcm)
    orig_ndim = arr.ndim
    if orig_ndim == 1:
        arr2 = arr[:, None]
    elif orig_ndim == 2:
        arr2 = arr
    else:
        raise ValueError(f"Unsupported PCM array shape: {arr.shape}")

    if np.issubdtype(arr.dtype, np.floating):
        return arr2.astype(np.float64), "float", orig_ndim
    if arr.dtype == np.int16:
        return arr2.astype(np.float64) / 32768.0, "int16", orig_ndim
    if arr.dtype == np.int32:
        return arr2.astype(np.float64) / 2147483648.0, "int32", orig_ndim
    if arr.dtype == np.uint8:
        return (arr2.astype(np.float64) - 128.0) / 128.0, "uint8", orig_ndim
    raise ValueError(f"Unsupported PCM dtype: {arr.dtype}")


def _from_normalized_float(norm: np.ndarray, kind: str, orig_dtype: np.dtype, orig_ndim: int) -> np.ndarray:
    if kind == "float":
        out = norm.astype(orig_dtype)
    elif kind == "int16":
        out = np.clip(np.rint(norm * 32768.0), -32768, 32767).astype(np.int16)
    elif kind == "int32":
        out = np.clip(np.rint(norm * 2147483648.0), -2147483648, 2147483647).astype(np.int32)
    elif kind == "uint8":
        out = np.clip(np.rint(norm * 128.0 + 128.0), 0, 255).astype(np.uint8)
    else:
        raise ValueError(f"Unknown sample kind: {kind}")
    return out[:, 0] if orig_ndim == 1 else out


def debreath_samples(
    pcm: np.ndarray,
    sr: int,
    *,
    floor_db: float = DEFAULT_FLOOR_DB,
    min_gain: float = DEFAULT_MIN_GAIN,
    fade_ms: float = DEFAULT_FADE_MS,
    adaptive: bool = True,
    max_speech_delta_db: float = MAX_PROTECTED_SPEECH_DELTA_DB,
    mask_mono: np.ndarray | None = None,
    protected_intervals: list[tuple[float, float]] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Attenuate >=140ms pause breath valleys while strictly preserving sample count and speech RMS."""
    if sr <= 0:
        raise ValueError(f"Sample rate must be positive, got {sr}")
    if fade_ms < 0:
        raise ValueError(f"fade_ms must be non-negative, got {fade_ms}")
    if fade_ms / 2.0 >= PRE_DILATE_MS:
        raise ValueError(
            f"fade_ms/2 ({fade_ms / 2.0:.1f}ms) must stay strictly smaller than PRE_DILATE_MS ({PRE_DILATE_MS:.1f}ms)"
        )
    pcm_arr = np.asarray(pcm)
    norm, kind, orig_ndim = _to_normalized_float(pcm_arr)
    n_samples = norm.shape[0]
    if n_samples == 0:
        return pcm_arr.copy(), {
            "frames": 0,
            "valleys_cleaned": 0,
            "breath_valleys_before": 0,
            "max_speech_delta_db": 0.0,
            "mean_speech_delta_db": 0.0,
        }

    mono = norm.mean(axis=1)
    mono_features = _compute_frame_features(mono, sr)
    if mask_mono is None:
        detect_mono = mono
        detect_features = mono_features
    else:
        detect_mono = np.asarray(mask_mono, dtype=np.float64)
        if len(detect_mono) != n_samples:
            raise ValueError(f"mask_mono length {len(detect_mono)} != audio length {n_samples}")
        detect_features = None

    analysis = analyze_pause_breaths(
        detect_mono, sr, adaptive=adaptive, protected_intervals=protected_intervals,
        _precomputed_features=detect_features,
    )
    if adaptive and not np.any(analysis["speech"]) and not protected_intervals:
        return pcm_arr.copy(), {
            "frames": n_samples,
            "sample_rate": sr,
            "channels": norm.shape[1],
            "valleys_cleaned": 0,
            "breath_valleys_before": 0,
            "breath_valleys_after": 0,
            "max_speech_delta_db": 0.0,
            "mean_speech_delta_db": 0.0,
            "skipped_reason": "no_speech_detected",
        }
    rms_db, _, _, hop, win = mono_features
    eval_mask = analysis["protected_eval_mask"]
    breath_spans = analysis["breath_valley_spans"]
    n_frames = len(rms_db)

    if n_frames == 0:
        return pcm_arr.copy(), {
            "frames": n_samples,
            "valleys_cleaned": 0,
            "breath_valleys_before": 0,
            "max_speech_delta_db": 0.0,
            "mean_speech_delta_db": 0.0,
        }

    # Only attenuate genuine breathy airflow valleys; keep room tone & soft voiced tails at gain 1.0.
    if not breath_spans:
        return pcm_arr.copy(), {
            "frames": n_samples,
            "sample_rate": sr,
            "channels": norm.shape[1],
            "valleys_cleaned": 0,
            "breath_valleys_before": analysis["breath_valleys"],
            "breath_valleys_after": analysis["breath_valleys"],
            "pause_breath_max_db_before": analysis["pause_breath_max_db"],
            "pause_breath_max_db_after": analysis["pause_breath_max_db"],
            "max_speech_delta_db": 0.0,
            "mean_speech_delta_db": 0.0,
        }

    active_dilated = np.ones(n_frames, dtype=bool)
    for st_i, en_i in breath_spans:
        active_dilated[st_i:en_i] = False

    # Hold local peak RMS across +/-20ms inside breath valleys so Hann fade-back never lifts breath tails.
    pad_r = max(1, int(round(0.020 * sr / hop)))
    valley_rms = np.where(~active_dilated, rms_db.astype(np.float64), -np.inf)
    padded_v = np.pad(valley_rms, (pad_r, pad_r), mode="constant", constant_values=-np.inf)
    local_max_rms = sliding_window_view(padded_v, 2 * pad_r + 1).max(axis=1)
    with np.errstate(over="ignore", invalid="ignore"):
        tg = np.power(10.0, (floor_db - local_max_rms) / 20.0)
    frame_gain = np.where(~active_dilated, np.clip(tg, min_gain, 1.0), 1.0)

    k_len = max(3, int(round((fade_ms / 1000.0) * sr)) | 1)
    half_k = k_len // 2
    hann = np.hanning(k_len)
    hann_sum = float(hann.sum())
    if hann_sum > 0:
        hann = hann / hann_sum

    # Merge affected sample spans (including Hann half-kernel support) and smooth only those slices.
    raw_spans: list[tuple[int, int]] = []
    for st_i, en_i in breath_spans:
        s_lo = max(0, int(math.floor((st_i - 1) * hop + hop * 0.5)) - half_k - 2)
        s_hi = min(n_samples, int(math.ceil(en_i * hop + hop * 0.5)) + half_k + 3)
        if s_hi > s_lo:
            if raw_spans and s_lo <= raw_spans[-1][1]:
                raw_spans[-1] = (raw_spans[-1][0], max(raw_spans[-1][1], s_hi))
            else:
                raw_spans.append((s_lo, s_hi))

    out_pcm = pcm_arr.copy()
    out_mono = mono.copy()
    t_frames = np.arange(n_frames, dtype=np.float64) * hop + hop * 0.5
    for s_lo, s_hi in raw_spans:
        ctx_lo = max(0, s_lo - half_k)
        ctx_hi = min(n_samples, s_hi + half_k)
        t_ctx = np.arange(ctx_lo, ctx_hi, dtype=np.float64)
        seg_gain = np.interp(t_ctx, t_frames, frame_gain)
        pad_left = half_k - (s_lo - ctx_lo)
        pad_right = half_k - (ctx_hi - s_hi)
        if pad_left > 0 or pad_right > 0:
            seg_padded = np.pad(seg_gain, (pad_left, pad_right), mode="edge")
        else:
            seg_padded = seg_gain
        if len(seg_gain) >= 1024 and k_len >= 16:
            seg_smooth = signal.oaconvolve(seg_padded, hann, mode="valid")
        else:
            seg_smooth = np.convolve(seg_padded, hann, mode="valid")
        np.clip(seg_smooth, min_gain, 1.0, out=seg_smooth)

        seg_out_norm = norm[s_lo:s_hi] * seg_smooth[:, None]
        seg_out_pcm = _from_normalized_float(seg_out_norm, kind, pcm_arr.dtype, orig_ndim)
        out_pcm[s_lo:s_hi] = seg_out_pcm
        seg_recheck, _, _ = _to_normalized_float(seg_out_pcm)
        out_mono[s_lo:s_hi] = seg_recheck.mean(axis=1)

    if out_pcm.shape != pcm_arr.shape:
        raise DebreathInvariantError(
            f"Sample count / shape mismatch: {out_pcm.shape} != {pcm_arr.shape}"
        )

    eps = 1e-9
    # Outside raw_spans, out_mono == mono identically (delta == 0.0), so only check eval frames overlapping raw_spans.
    affected_frames = np.zeros(n_frames, dtype=bool)
    for s_lo, s_hi in raw_spans:
        f_lo = max(0, (s_lo - win) // hop)
        f_hi = min(n_frames, s_hi // hop + 1)
        affected_frames[f_lo:f_hi] = True
    sp_idx = np.flatnonzero(eval_mask & affected_frames)
    if len(sp_idx) > 0:
        delta_vals: list[float] = []
        for fi in sp_idx:
            s0 = int(fi) * hop
            s1 = min(n_samples, s0 + win)
            r_in = math.sqrt(float(np.mean(mono[s0:s1] ** 2)))
            if r_in < 1e-6:
                continue
            r_out = math.sqrt(float(np.mean(out_mono[s0:s1] ** 2))) + eps
            delta_vals.append(20.0 * math.log10(r_out / (r_in + eps)))
        max_abs_delta = max((abs(x) for x in delta_vals), default=0.0)
        mean_delta = (sum(delta_vals) / len(delta_vals)) if delta_vals else 0.0
    else:
        max_abs_delta = 0.0
        mean_delta = 0.0
    if max_abs_delta > max_speech_delta_db:
        raise DebreathInvariantError(
            f"Protected speech RMS delta {max_abs_delta:.3f} dB exceeds {max_speech_delta_db:.3f} dB"
        )

    after_analysis = analyze_pause_breaths(
        out_mono, sr, adaptive=adaptive, protected_intervals=protected_intervals,
    )
    return out_pcm, {
        "frames": n_samples,
        "sample_rate": sr,
        "channels": norm.shape[1],
        "valleys_cleaned": len(breath_spans),
        "breath_valleys_before": analysis["breath_valleys"],
        "breath_valleys_after": after_analysis["breath_valleys"],
        "pause_breath_max_db_before": analysis["pause_breath_max_db"],
        "pause_breath_max_db_after": after_analysis["pause_breath_max_db"],
        "max_speech_delta_db": round(max_abs_delta, 4),
        "mean_speech_delta_db": round(mean_delta, 4),
    }


def _read_wav_pcm(path: Path) -> tuple[np.ndarray, int, Any]:
    """Read a WAV file into an (N, C) PCM array; decode non-standard WAV via ffmpeg if needed."""
    dtype_map = {1: np.uint8, 2: np.int16, 4: np.int32}
    try:
        with wave.open(str(path), "rb") as wf:
            params = wf.getparams()
            sr = wf.getframerate()
            nc = wf.getnchannels()
            sw = wf.getsampwidth()
            nf = wf.getnframes()
            raw = wf.readframes(nf)
    except wave.Error:
        sw = -1
        params = None
        sr = 0
        nc = 0
        nf = 0
        raw = b""

    if sw not in dtype_map:
        with tempfile.TemporaryDirectory() as td:
            decoded = Path(td) / "decoded.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
                 "-c:a", "pcm_s16le", "-bitexact", str(decoded)],
                check=True,
            )
            with wave.open(str(decoded), "rb") as wf:
                params = wf.getparams()
                sr = wf.getframerate()
                nc = wf.getnchannels()
                sw = wf.getsampwidth()
                nf = wf.getnframes()
                raw = wf.readframes(nf)

    pcm = np.frombuffer(raw, dtype=dtype_map[sw]).reshape(-1, nc)
    if len(pcm) != nf:
        raise DebreathInvariantError(f"Decoded WAV frames {len(pcm)} != header {nf}")
    return pcm, sr, params


def debreath_wav(
    inp: Path,
    out: Path,
    *,
    mask_wav: Path | None = None,
    words_path: Path | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Read a WAV file, apply debreath_samples, and atomically write output WAV."""
    pcm, sr, params = _read_wav_pcm(inp)
    nf = len(pcm)

    mask_mono = None
    if mask_wav is not None:
        m_pcm, m_sr, _ = _read_wav_pcm(mask_wav)
        if m_sr != sr or len(m_pcm) != nf:
            raise DebreathInvariantError(
                f"mask_wav mismatch: {(m_sr, len(m_pcm))} != {(sr, nf)}"
            )
        m_norm, _, _ = _to_normalized_float(m_pcm)
        mask_mono = m_norm.mean(axis=1)

    protected_intervals = kwargs.pop("protected_intervals", None)
    if protected_intervals is None and words_path is not None:
        protected_intervals = load_word_intervals(Path(words_path))

    out_pcm, stats = debreath_samples(
        pcm, sr, mask_mono=mask_mono, protected_intervals=protected_intervals, **kwargs,
    )
    if len(out_pcm) != nf:
        raise DebreathInvariantError(f"Output WAV frames {len(out_pcm)} != input {nf}")

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp_wav = Path(td) / out.name
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setparams(params)
            wf.writeframes(out_pcm.tobytes())
        shutil.move(str(tmp_wav), str(out))

    return stats
