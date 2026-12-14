#!/usr/bin/env python3
"""Thin two-step sniff-audit (candidate scan + audition strip) and zero-drift window ducking.

Step 1 (`run_sniff_audit`):
  Scans inter-word silence gaps for unvoiced high-turbulence airflow candidates
  (high HF/broadband ratio, low <400Hz fundamental proportion, low voicing periodicity,
  moderate peak below speech), emits the Spec v1 candidate JSON manifest, and stitches
  a compact audition WAV strip with short pre/post context and crisp acoustic separator
  chimes for multimodal Agent or human listening.

Step 2 (`duck_windows_samples` / `duck_windows_wav`):
  Applies deterministic raised-cosine envelope attenuation (default -24.0 dB, 18 ms fade)
  ONLY to validated target windows, guaranteeing exact sample-count preservation
  (0.000s drift) and bit-exact zero modification outside [start_s - fade, end_s + fade].
"""
from __future__ import annotations

import hashlib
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

try:
    from . import _debreath
except ImportError:
    import _debreath

SCHEMA_VERSION = 1
DEFAULT_SNIFF_ATTENUATION_DB = -24.0
DEFAULT_SNIFF_FADE_MS = 18
AUDIT_SR = 48000
WORD_EDGE_GUARD_S = 0.025
ACOUSTIC_DILATE_MS = 40.0
MIN_CANDIDATE_S = 0.050
MAX_CANDIDATE_S = 1.500
MAX_VOICING_PERIODICITY = 0.55
AUDITION_CONTEXT_S = 0.35


def sha256_file(path: Path) -> str:
    """Compute streamed SHA-256 digest of a file as 'sha256:<hex>'."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted((max(0.0, a), max(0.0, b)) for a, b in intervals if b > a)
    if not ordered:
        return []
    merged: list[tuple[float, float]] = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _normalized_pitch_periodicity(seg: np.ndarray, sr: int) -> float:
    """Return max normalized lag autocorrelation across vocal pitch lags (65..450 Hz)."""
    n = len(seg)
    if n < 32 or sr <= 0:
        return 0.0
    s = np.asarray(seg, dtype=np.float64)
    s = s - float(np.mean(s))
    e_total = float(np.dot(s, s))
    if e_total <= 1e-18:
        return 0.0

    lag_lo = max(1, int(math.floor(sr / 450.0)))
    lag_hi = min(n // 2, int(math.ceil(sr / 65.0)))
    if lag_hi <= lag_lo:
        return 0.0

    n_fft = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(s, n=n_fft)
    ac = np.fft.irfft(spec * np.conj(spec), n=n_fft)[:n]

    sq = s * s
    csum = np.concatenate(([0.0], np.cumsum(sq)))
    lags = np.arange(lag_lo, lag_hi + 1)
    # Exact overlap energies: sum(s[:n-L]^2) and sum(s[L:]^2)
    e_left = csum[n - lags]
    e_right = e_total - csum[lags]
    denom = np.sqrt(np.maximum(e_left * e_right, 1e-24))
    corr = ac[lags] / denom
    return float(np.clip(np.max(corr), 0.0, 1.0))


def _speech_reference_and_floor(
    rms_db: np.ndarray,
    hop: int,
    sr: int,
    word_intervals: list[tuple[float, float]] | None,
) -> tuple[float, float]:
    n_frames = len(rms_db)
    if n_frames == 0:
        return -20.0, -64.0

    if word_intervals:
        w_mask = np.zeros(n_frames, dtype=bool)
        for t0, t1 in word_intervals:
            i0 = max(0, int(math.floor(t0 * sr / hop)))
            i1 = min(n_frames, max(i0 + 1, int(math.ceil(t1 * sr / hop))))
            if i0 < n_frames and i1 > 0:
                w_mask[i0:i1] = True
        w_vals = rms_db[w_mask & (rms_db > -55.0)]
        if len(w_vals) > 0:
            speech_p50 = float(np.percentile(w_vals, 50))
        else:
            active = rms_db[rms_db > -55.0]
            speech_p50 = float(np.percentile(active, 50)) if len(active) > 0 else -20.0
    else:
        active = rms_db[rms_db > -55.0]
        speech_p50 = float(np.percentile(active, 50)) if len(active) > 0 else -20.0

    p10 = float(np.percentile(rms_db, 10))
    noise_floor = max(-68.0, min(-48.0, p10))
    return speech_p50, noise_floor


def _extract_word_gaps(
    word_intervals: list[tuple[float, float]],
    total_dur_s: float,
    edge_guard_s: float = WORD_EDGE_GUARD_S,
) -> list[tuple[float, float]]:
    merged = _merge_intervals(word_intervals)
    gaps: list[tuple[float, float]] = []
    if not merged:
        return gaps

    # Leading gap before first word
    lead_hi = merged[0][0] - edge_guard_s
    if lead_hi >= MIN_CANDIDATE_S:
        gaps.append((0.0, lead_hi))

    # Inter-word gaps strictly between adjacent word boundaries
    for (_, prev_end), (next_start, _) in zip(merged, merged[1:]):
        g0 = prev_end + edge_guard_s
        g1 = next_start - edge_guard_s
        if (g1 - g0) >= MIN_CANDIDATE_S:
            gaps.append((g0, g1))

    # Trailing gap after last word
    trail_lo = merged[-1][1] + edge_guard_s
    if (total_dur_s - trail_lo) >= MIN_CANDIDATE_S:
        gaps.append((trail_lo, total_dur_s))

    return gaps


def _extract_acoustic_gaps(
    rms_db: np.ndarray,
    low_db: np.ndarray,
    hf_ratio: np.ndarray,
    speech_p50: float,
    hop: int,
    sr: int,
) -> list[tuple[float, float]]:
    n_frames = len(rms_db)
    if n_frames == 0:
        return []
    voiced_gate = max(-52.0, min(-36.0, speech_p50 - 21.0))
    low_gate = max(-52.0, min(-36.0, speech_p50 - 19.0))
    loud_gate = max(-38.0, min(-20.0, speech_p50 - 2.0))
    tilt = low_db - rms_db
    voiced = (rms_db > voiced_gate) & (hf_ratio < 0.24) & (tilt > -10.0)
    speech = voiced | (low_db > low_gate) | (rms_db > loud_gate)

    pad_f = max(1, int(round((ACOUSTIC_DILATE_MS / 1000.0) * sr / hop)))
    padded_sp = np.pad(speech, (pad_f, pad_f), mode="constant", constant_values=False)
    dilated = sliding_window_view(padded_sp, 2 * pad_f + 1).any(axis=1)

    gap_mask = ~dilated
    padded = np.concatenate(([False], gap_mask, [False]))
    starts = np.flatnonzero(~padded[:-1] & padded[1:])
    ends = np.flatnonzero(padded[:-1] & ~padded[1:])

    gaps: list[tuple[float, float]] = []
    for st, en in zip(starts, ends):
        g0 = float(int(st) * hop) / sr
        g1 = float(int(en) * hop) / sr
        if (g1 - g0) >= MIN_CANDIDATE_S:
            gaps.append((g0, g1))
    return gaps


def scan_sniff_candidates(
    mono_norm: np.ndarray,
    sr: int,
    *,
    word_intervals: list[tuple[float, float]] | None = None,
    attenuation_db: float = DEFAULT_SNIFF_ATTENUATION_DB,
    fade_ms: int = DEFAULT_SNIFF_FADE_MS,
) -> tuple[list[dict[str, Any]], str]:
    """Scan inter-word or speech-pause silence gaps for unvoiced high-turbulence airflow candidates."""
    mono = np.asarray(mono_norm, dtype=np.float64)
    n_samples = len(mono)
    if n_samples == 0 or sr <= 0:
        return [], ("words" if word_intervals else "acoustic")

    total_dur_s = n_samples / float(sr)
    rms_db, low_db, hf_ratio, hop, _ = _debreath._compute_frame_features(mono, sr)
    n_frames = len(rms_db)
    if n_frames == 0:
        return [], ("words" if word_intervals else "acoustic")

    merged_words = _merge_intervals(word_intervals) if word_intervals else []
    speech_p50, noise_floor = _speech_reference_and_floor(rms_db, hop, sr, merged_words or None)

    if merged_words:
        gap_source = "words"
        gaps = _extract_word_gaps(merged_words, total_dur_s)
    else:
        gap_source = "acoustic"
        gaps = _extract_acoustic_gaps(rms_db, low_db, hf_ratio, speech_p50, hop, sr)

    tilt = low_db - rms_db
    min_db = max(noise_floor + 8.0, min(-48.0, max(-60.0, speech_p50 - 34.0)))
    max_db = speech_p50 + 2.0
    airflow_frame = (
        (rms_db >= min_db)
        & (rms_db <= max_db)
        & (hf_ratio >= 0.20)
        & (tilt <= -8.0)
    )

    min_frames = max(1, int(round(MIN_CANDIDATE_S * sr / hop)))
    max_frames = max(min_frames, int(round(MAX_CANDIDATE_S * sr / hop)))
    bridge_frames = max(1, int(round(0.025 * sr / hop)))

    candidates: list[dict[str, Any]] = []
    for g0, g1 in gaps:
        f0 = max(0, int(math.ceil(g0 * sr / hop)))
        f1 = min(n_frames, int(math.floor(g1 * sr / hop)))
        if (f1 - f0) < min_frames:
            continue

        sub = airflow_frame[f0:f1].copy()
        if not np.any(sub):
            continue

        # Bridge tiny 1-2 frame internal airflow dips within the same silence gap.
        idx_true = np.flatnonzero(sub)
        for a, b in zip(idx_true, idx_true[1:]):
            if 1 < (b - a) <= bridge_frames:
                sub[a:b] = True

        padded = np.concatenate(([False], sub, [False]))
        r_starts = np.flatnonzero(~padded[:-1] & padded[1:])
        r_ends = np.flatnonzero(padded[:-1] & ~padded[1:])

        for rs, re_idx in zip(r_starts, r_ends):
            span_f = int(re_idx - rs)
            if span_f < min_frames or span_f > max_frames:
                continue
            af0 = f0 + int(rs)
            af1 = f0 + int(re_idx)
            start_s = max(g0, (af0 * hop) / float(sr))
            end_s = min(g1, (af1 * hop) / float(sr))
            if (end_s - start_s) < MIN_CANDIDATE_S:
                continue

            s0 = max(0, int(round(start_s * sr)))
            s1 = min(n_samples, int(round(end_s * sr)))
            seg = mono[s0:s1]
            if len(seg) == 0:
                continue

            periodicity = _normalized_pitch_periodicity(seg, sr)
            if periodicity >= MAX_VOICING_PERIODICITY:
                continue

            seg_rms = float(np.sqrt(np.mean(seg * seg))) + 1e-12
            seg_peak = float(np.max(np.abs(seg))) + 1e-12
            candidates.append({
                "id": len(candidates) + 1,
                "start_s": round(start_s, 3),
                "end_s": round(end_s, 3),
                "attenuation_db": float(attenuation_db),
                "fade_ms": int(fade_ms),
                "duration_s": round(end_s - start_s, 3),
                "rms_db": round(20.0 * math.log10(seg_rms), 1),
                "peak_db": round(20.0 * math.log10(seg_peak), 1),
                "hf_ratio": round(float(np.mean(hf_ratio[af0:af1])), 3),
                "periodicity": round(periodicity, 3),
            })

    return candidates, gap_source


def _hann_tone(freq: float, dur_s: float, sr: int, amp: float = 0.24) -> np.ndarray:
    n = max(1, int(round(dur_s * sr)))
    t = np.arange(n, dtype=np.float64) / sr
    return amp * np.sin(2.0 * math.pi * freq * t) * np.hanning(n)


def _make_numbered_pip_cue(cand_id: int, sr: int) -> np.ndarray:
    """Deterministic pure-DSP numbered pip-group cue: low sep + N distinct pips + high sep."""
    n_id = max(1, int(cand_id))
    short_gap = np.zeros(max(1, int(round(0.025 * sr))), dtype=np.float64)
    pip_gap = np.zeros(max(1, int(round(0.032 * sr))), dtype=np.float64)
    group_gap = np.zeros(max(1, int(round(0.060 * sr))), dtype=np.float64)

    parts: list[np.ndarray] = [_hann_tone(660.0, 0.040, sr, amp=0.22), short_gap]
    if n_id <= 10:
        for idx in range(n_id):
            if idx > 0:
                parts.append(pip_gap)
            # Subtle ascending pitch step per pip for quick auditory counting.
            parts.append(_hann_tone(1100.0 + 35.0 * idx, 0.038, sr, amp=0.25))
    else:
        tens, ones = divmod(n_id, 10)
        for idx in range(tens):
            if idx > 0:
                parts.append(pip_gap)
            parts.append(_hann_tone(880.0, 0.052, sr, amp=0.24))
        if ones > 0:
            parts.append(group_gap)
            for idx in range(ones):
                if idx > 0:
                    parts.append(pip_gap)
                parts.append(_hann_tone(1280.0 + 30.0 * idx, 0.036, sr, amp=0.25))
    parts.extend([short_gap, _hann_tone(1568.0, 0.040, sr, amp=0.22)])
    return np.concatenate(parts)


def _synthesize_spoken_number_cues(cand_ids: list[int], sr: int) -> dict[int, np.ndarray] | None:
    """Batch-synthesize distinct spoken candidate ID announcements via macOS `say` into mono PCM."""
    say_bin = shutil.which("say")
    if not say_bin or not cand_ids:
        return None
    unique_ids = list(dict.fromkeys(int(cid) for cid in cand_ids))
    # Cap spoken batch size to keep total synthesis snappy (<1s typical); fall back to DSP if huge.
    if len(unique_ids) > 40:
        return None

    text = " [[slnc 420]] ".join(str(cid) for cid in unique_ids)
    with tempfile.TemporaryDirectory(prefix="sniff_say_") as td:
        wav_path = Path(td) / "numbers.wav"
        voice_attempts = (["-v", "Samantha"], [])
        rendered = False
        for voice_flags in voice_attempts:
            cmd = [
                say_bin,
                "-r", "300",
                *voice_flags,
                "-o", str(wav_path),
                "--file-format=WAVE",
                f"--data-format=LEI16@{int(sr)}",
                text,
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8.0, check=False)
            except (OSError, subprocess.SubprocessError):
                return None
            if proc.returncode == 0 and wav_path.is_file() and wav_path.stat().st_size > 44:
                rendered = True
                break
        if not rendered:
            return None

        try:
            with wave.open(str(wav_path), "rb") as wf:
                wav_sr = wf.getframerate()
                n_ch = wf.getnchannels()
                sw = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())
        except (OSError, wave.Error):
            return None
        if sw != 2 or not raw:
            return None

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if n_ch > 1:
        pcm = pcm.reshape(-1, n_ch).mean(axis=1)
    if wav_sr != sr and len(pcm) > 0:
        g = math.gcd(int(wav_sr), int(sr))
        pcm = signal.resample_poly(pcm, int(sr // g), int(wav_sr // g))

    hop = max(1, int(round(0.01 * sr)))
    n_usable = (len(pcm) // hop) * hop
    if n_usable == 0:
        return None
    rms = np.sqrt(np.mean(pcm[:n_usable].reshape(-1, hop) ** 2, axis=1))
    active = rms > 0.004
    idx = np.flatnonzero(active)
    if len(idx) == 0:
        return None
    # Bridge brief internal consonant dips (<220ms) while preserving the 420ms inter-number silences.
    for a, b in zip(idx, idx[1:]):
        if (b - a) < 22:
            active[a:b] = True
    padded = np.concatenate(([False], active, [False]))
    starts = np.flatnonzero(~padded[:-1] & padded[1:])
    ends = np.flatnonzero(padded[:-1] & ~padded[1:])
    if len(starts) != len(unique_ids):
        return None

    pad_samp = max(1, int(round(0.012 * sr)))
    tick_lo = _hann_tone(880.0, 0.032, sr, amp=0.20)
    tick_hi = _hann_tone(1320.0, 0.032, sr, amp=0.20)
    gap = np.zeros(max(1, int(round(0.022 * sr))), dtype=np.float64)
    target_rms = 10.0 ** (-17.0 / 20.0)

    cues: dict[int, np.ndarray] = {}
    for cid, s_f, e_f in zip(unique_ids, starts, ends):
        i0 = max(0, int(s_f) * hop - pad_samp)
        i1 = min(len(pcm), int(e_f) * hop + pad_samp)
        seg = pcm[i0:i1].copy()
        seg_rms = float(np.sqrt(np.mean(seg * seg))) + 1e-12
        gain = min(3.0, target_rms / seg_rms)
        seg = np.clip(seg * gain, -0.85, 0.85)
        seg = _apply_edge_fades(seg, sr, fade_ms=6.0)
        cues[cid] = np.concatenate([tick_lo, gap, seg, gap, tick_hi])
    return cues


def _build_candidate_cues(candidates: list[dict[str, Any]], sr: int) -> dict[int, np.ndarray]:
    """Return a distinct audible cue waveform per candidate ID (macOS `say` with DSP pip fallback)."""
    ids = [int(cand.get("id", idx + 1)) for idx, cand in enumerate(candidates)]
    spoken = _synthesize_spoken_number_cues(ids, sr)
    if spoken is not None:
        return spoken
    return {cid: _make_numbered_pip_cue(cid, sr) for cid in dict.fromkeys(ids)}


def _apply_edge_fades(seg: np.ndarray, sr: int, fade_ms: float = 8.0) -> np.ndarray:
    out = seg.copy()
    fn = min(len(out) // 2, max(1, int(round((fade_ms / 1000.0) * sr))))
    if fn <= 1:
        return out
    ramp = 0.5 * (1.0 - np.cos(math.pi * np.arange(fn, dtype=np.float64) / fn))
    out[:fn] *= ramp
    out[-fn:] *= ramp[::-1]
    return out


def build_audition_strip(
    mono_norm: np.ndarray,
    sr: int,
    candidates: list[dict[str, Any]],
    out_wav: Path,
    *,
    target_sr: int = AUDIT_SR,
    context_s: float = AUDITION_CONTEXT_S,
) -> float:
    """Stitch numbered candidate context slices preceded by audible per-candidate ID cues into a mono WAV strip.

    Mutates each candidate dict in-place with `cue_start_s`, `audition_start_s`, and `audition_end_s`
    pointing to the announcement and slice spans inside the audition strip. Returns strip duration in seconds.
    """
    mono = np.asarray(mono_norm, dtype=np.float64)
    if sr != target_sr and len(mono) > 0:
        g = math.gcd(int(sr), int(target_sr))
        mono = signal.resample_poly(mono, int(target_sr // g), int(sr // g))
    work_sr = target_sr
    n_total = len(mono)

    if not candidates:
        strip = np.zeros(int(round(0.25 * work_sr)), dtype=np.float64)
    else:
        pre_sil = np.zeros(int(round(0.08 * work_sr)), dtype=np.float64)
        post_cue_sil = np.zeros(int(round(0.08 * work_sr)), dtype=np.float64)
        trail_sil = np.zeros(int(round(0.18 * work_sr)), dtype=np.float64)
        cues = _build_candidate_cues(candidates, work_sr)

        parts: list[np.ndarray] = []
        cursor = 0
        for idx, cand in enumerate(candidates):
            cid = int(cand.get("id", idx + 1))
            cue = cues[cid]
            parts.append(pre_sil)
            cursor += len(pre_sil)
            cand["cue_start_s"] = round(cursor / float(work_sr), 3)
            parts.append(cue)
            cursor += len(cue)
            parts.append(post_cue_sil)
            cursor += len(post_cue_sil)

            c_start = max(0, int(round((float(cand["start_s"]) - context_s) * work_sr)))
            c_end = min(n_total, int(round((float(cand["end_s"]) + context_s) * work_sr)))
            clip = _apply_edge_fades(mono[c_start:c_end], work_sr)
            cand["audition_start_s"] = round(cursor / float(work_sr), 3)
            parts.append(clip)
            cursor += len(clip)
            cand["audition_end_s"] = round(cursor / float(work_sr), 3)

            parts.append(trail_sil)
            cursor += len(trail_sil)

        strip = np.concatenate(parts)

    pcm = np.clip(np.rint(strip * 32767.0), -32768, 32767).astype(np.int16)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp_wav = Path(td) / out_wav.name
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(work_sr)
            wf.writeframes(pcm.tobytes())
        shutil.move(str(tmp_wav), str(out_wav))

    return round(len(pcm) / float(work_sr), 3)


def _resolve_audit_paths(voice_path: Path, out_target: Path | None) -> tuple[Path, Path]:
    if out_target is None:
        out_dir = voice_path.parent
        return (
            out_dir / f"{voice_path.stem}-sniff-candidates.json",
            out_dir / f"{voice_path.stem}-sniff-audition.wav",
        )
    if out_target.suffix.lower() == ".json":
        cand_json = out_target
        aud_wav = out_target.with_name(f"{out_target.stem}-audition.wav")
        return cand_json, aud_wav
    out_dir = out_target
    return (
        out_dir / f"{voice_path.stem}-sniff-candidates.json",
        out_dir / f"{voice_path.stem}-sniff-audition.wav",
    )


def run_sniff_audit(
    voice_path: Path,
    out_target: Path | None = None,
    *,
    words_path: Path | None = None,
) -> dict[str, Any]:
    """Execute Step 1 sniff-audit: scan candidates, write manifest JSON + stitched audition WAV."""
    voice_resolved = voice_path.resolve()
    source_hash = sha256_file(voice_resolved)
    pcm, sr, _ = _debreath._read_wav_pcm(voice_resolved)
    norm, _, _ = _debreath._to_normalized_float(pcm)
    mono = norm.mean(axis=1)

    word_intervals = _debreath.load_word_intervals(words_path) if words_path is not None else None
    candidates, gap_source = scan_sniff_candidates(mono, sr, word_intervals=word_intervals)

    cand_json, aud_wav = _resolve_audit_paths(voice_resolved, out_target.resolve() if out_target else None)
    cand_json.parent.mkdir(parents=True, exist_ok=True)
    aud_dur_s = build_audition_strip(mono, sr, candidates, aud_wav)

    manifest = {
        "version": SCHEMA_VERSION,
        "sourceAudioHash": source_hash,
        "windows": candidates,
    }
    with tempfile.TemporaryDirectory() as td:
        tmp_json = Path(td) / cand_json.name
        tmp_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.move(str(tmp_json), str(cand_json))

    return {
        "mode": "sniff-audit",
        "voice": str(voice_resolved),
        "sourceAudioHash": source_hash,
        "gap_source": gap_source,
        "candidate_count": len(candidates),
        "candidates_json": str(cand_json),
        "audition_audio": str(aud_wav),
        "audition_duration_s": aud_dur_s,
        "windows": candidates,
    }


def parse_duck_ids(raw: str) -> list[int]:
    """Parse comma-separated integer window IDs (e.g. '1,3,5')."""
    tokens = [tok.strip() for tok in raw.split(",")]
    if not tokens or any(not tok for tok in tokens):
        raise ValueError(f"无效的 --duck-ids 列表：{raw!r}（应为逗号分隔的正整数，如 '1,3,5'）")
    ids: list[int] = []
    for tok in tokens:
        if not tok.lstrip("-").isdigit():
            raise ValueError(f"--duck-ids 包含非整数项：{tok!r}")
        val = int(tok)
        if val <= 0:
            raise ValueError(f"--duck-ids 仅接受正整数编号，收到：{val}")
        if val not in ids:
            ids.append(val)
    return ids


def _require_finite_number(val: Any, field: str, idx: int) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"windows[{idx}].{field} 必须为数字，收到：{val!r}")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"windows[{idx}].{field} 必须为有限数值，收到：{val!r}")
    return fval


def load_duck_windows(
    path: Path,
    *,
    duration_s: float,
    duck_ids: list[int] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Load, validate, and optionally ID-filter a Spec v1 duck-windows JSON manifest."""
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise ValueError(f"找不到 --duck-windows 清单文件：{manifest_path}")
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"--duck-windows JSON 无法解析（{manifest_path}）：{exc}") from exc

    if not isinstance(doc, dict):
        raise ValueError("--duck-windows 根节点必须为 JSON 对象")

    version = doc.get("version", SCHEMA_VERSION)
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValueError(f"不支持的 --duck-windows version={version!r}（仅支持 version={SCHEMA_VERSION}）")

    raw_windows = doc.get("windows")
    if not isinstance(raw_windows, list):
        raise ValueError("--duck-windows 缺少有效的 windows 数组")

    source_hash = doc.get("sourceAudioHash")
    if source_hash is not None and not isinstance(source_hash, str):
        raise ValueError(f"sourceAudioHash 必须为字符串，收到：{source_hash!r}")

    if duration_s <= 0 or not math.isfinite(duration_s):
        raise ValueError(f"音频时长无效：{duration_s}")
    max_end_s = duration_s + 0.05

    validated: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for idx, item in enumerate(raw_windows):
        if not isinstance(item, dict):
            raise ValueError(f"windows[{idx}] 必须为对象")
        start_s = _require_finite_number(item.get("start_s"), "start_s", idx)
        end_s = _require_finite_number(item.get("end_s"), "end_s", idx)
        if start_s < 0.0:
            raise ValueError(f"windows[{idx}].start_s={start_s} 不能小于 0")
        if end_s <= start_s:
            raise ValueError(f"windows[{idx}] 区间无效：start_s={start_s} >= end_s={end_s}")
        if end_s > max_end_s:
            raise ValueError(
                f"windows[{idx}].end_s={end_s:.3f} 超出音频时长 {duration_s:.3f}s"
            )

        att_raw = item.get("attenuation_db", DEFAULT_SNIFF_ATTENUATION_DB)
        att_db = _require_finite_number(att_raw, "attenuation_db", idx)
        if att_db > 0.0 or att_db < -80.0:
            raise ValueError(
                f"windows[{idx}].attenuation_db={att_db} 越界（必须位于 [-80.0, 0.0] dB，禁止正向放大）"
            )

        fade_raw = item.get("fade_ms", DEFAULT_SNIFF_FADE_MS)
        fade_ms = _require_finite_number(fade_raw, "fade_ms", idx)
        if fade_ms < 0.0 or fade_ms > 500.0:
            raise ValueError(f"windows[{idx}].fade_ms={fade_ms} 越界（必须位于 [0, 500] ms）")

        wid_raw = item.get("id", idx + 1)
        if isinstance(wid_raw, bool) or not isinstance(wid_raw, int) or wid_raw <= 0:
            raise ValueError(f"windows[{idx}].id 必须为正整数，收到：{wid_raw!r}")
        if wid_raw in seen_ids:
            raise ValueError(f"windows 存在重复 id={wid_raw}")
        seen_ids.add(wid_raw)

        validated.append({
            "id": wid_raw,
            "start_s": start_s,
            "end_s": min(end_s, duration_s),
            "attenuation_db": att_db,
            "fade_ms": fade_ms,
        })

    if duck_ids is not None:
        by_id = {w["id"]: w for w in validated}
        missing = [wid for wid in duck_ids if wid not in by_id]
        if missing:
            raise ValueError(f"--duck-ids 指定了清单中不存在的编号：{missing}")
        selected = [by_id[wid] for wid in duck_ids]
        return selected, source_hash

    return validated, source_hash


def duck_windows_samples(
    pcm: np.ndarray,
    sr: int,
    windows: list[dict[str, Any]],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply deterministic raised-cosine attenuation ONLY to specified windows.

    Guarantees:
    - Exact sample-count & shape/dtype preservation (0.000s drift).
    - Strictly zero (bit-exact) modification outside the union of [start_s - fade, end_s + fade].
    """
    if sr <= 0:
        raise ValueError(f"Sample rate must be positive, got {sr}")
    pcm_arr = np.asarray(pcm)
    norm, kind, orig_ndim = _debreath._to_normalized_float(pcm_arr)
    n_samples = norm.shape[0]
    out_pcm = pcm_arr.copy()

    if n_samples == 0 or not windows:
        return out_pcm, {
            "frames": n_samples,
            "sample_rate": sr,
            "channels": norm.shape[1],
            "windows_applied": 0,
        }

    # Resolve per-window sample bounds and support spans [lo, hi)
    resolved: list[tuple[int, int, int, int, int, float]] = []
    for w in windows:
        i_start = max(0, min(n_samples, int(round(float(w["start_s"]) * sr))))
        i_end = max(i_start, min(n_samples, int(round(float(w["end_s"]) * sr))))
        if i_end <= i_start:
            continue
        fade_n = max(0, int(round((float(w.get("fade_ms", DEFAULT_SNIFF_FADE_MS)) / 1000.0) * sr)))
        lo = max(0, i_start - fade_n)
        hi = min(n_samples, i_end + fade_n)
        g_min = float(10.0 ** (float(w.get("attenuation_db", DEFAULT_SNIFF_ATTENUATION_DB)) / 20.0))
        resolved.append((lo, hi, i_start, i_end, fade_n, g_min))

    if not resolved:
        return out_pcm, {
            "frames": n_samples,
            "sample_rate": sr,
            "channels": norm.shape[1],
            "windows_applied": 0,
        }

    # Group into disjoint merged support slices so samples outside support are never touched.
    resolved.sort(key=lambda item: (item[0], item[1]))
    groups: list[tuple[int, int, list[tuple[int, int, int, int, int, float]]]] = []
    for item in resolved:
        lo, hi = item[0], item[1]
        if groups and lo <= groups[-1][1]:
            g_lo, g_hi, members = groups[-1]
            members.append(item)
            groups[-1] = (g_lo, max(g_hi, hi), members)
        else:
            groups.append((lo, hi, [item]))

    for s_lo, s_hi, members in groups:
        seg_len = s_hi - s_lo
        env = np.ones(seg_len, dtype=np.float64)
        for lo, hi, i_start, i_end, fade_n, g_min in members:
            w_env = np.ones(seg_len, dtype=np.float64)
            # Core flat attenuation plateau [i_start, i_end)
            c0 = i_start - s_lo
            c1 = i_end - s_lo
            w_env[c0:c1] = g_min
            # Left raised-cosine ramp [lo, i_start): 1.0 -> g_min
            if fade_n > 0 and i_start > lo:
                idx_l = np.arange(lo, i_start, dtype=np.float64)
                u_l = (idx_l - float(i_start - fade_n)) / float(fade_n)
                alpha_l = 0.5 * (1.0 + np.cos(math.pi * u_l))
                w_env[lo - s_lo: c0] = g_min + (1.0 - g_min) * alpha_l
            # Right raised-cosine ramp [i_end, hi): g_min -> 1.0
            if fade_n > 0 and hi > i_end:
                idx_r = np.arange(i_end, hi, dtype=np.float64)
                u_r = (idx_r - float(i_end)) / float(fade_n)
                alpha_r = 0.5 * (1.0 - np.cos(math.pi * u_r))
                w_env[c1: hi - s_lo] = g_min + (1.0 - g_min) * alpha_r
            np.minimum(env, w_env, out=env)

        seg_out_norm = norm[s_lo:s_hi] * env[:, None]
        out_pcm[s_lo:s_hi] = _debreath._from_normalized_float(
            seg_out_norm, kind, pcm_arr.dtype, orig_ndim
        )

    if out_pcm.shape != pcm_arr.shape:
        raise _debreath.DebreathInvariantError(
            f"Duck-windows shape mismatch: {out_pcm.shape} != {pcm_arr.shape}"
        )

    return out_pcm, {
        "frames": n_samples,
        "sample_rate": sr,
        "channels": norm.shape[1],
        "windows_applied": len(resolved),
    }


def duck_windows_wav(
    inp: Path,
    out: Path,
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Read a WAV (or ffmpeg-decoded audio), apply duck_windows_samples, and atomically write WAV."""
    pcm, sr, params = _debreath._read_wav_pcm(inp)
    nf = len(pcm)
    out_pcm, stats = duck_windows_samples(pcm, sr, windows)
    if len(out_pcm) != nf:
        raise _debreath.DebreathInvariantError(
            f"Output WAV frames {len(out_pcm)} != input {nf}"
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp_wav = Path(td) / out.name
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setparams(params)
            wf.writeframes(out_pcm.tobytes())
        shutil.move(str(tmp_wav), str(out))

    return stats
