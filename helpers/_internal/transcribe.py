"""Transcribe a video with ElevenLabs Scribe / local mlx-whisper.

Extracts mono 16kHz audio via ffmpeg, uploads to Scribe with verbatim +
diarize + audio events + word-level timestamps, writes the full response
to <edit_dir>/transcripts/<video_stem>.json.

Cached: if the output file already exists, the upload is skipped.

Backend:
  --backend auto   (default) Scribe only; if ELEVENLABS_API_KEY is missing,
                    quota is insufficient, or Scribe returns 401, fail clearly
                    and recommend transcribe_seedasr.py or explicit --backend mlx.
  --backend scribe Scribe only — fail hard when quota is insufficient.
  --backend mlx    Local only, never touches the network.

Usage:
    python helpers/_internal/transcribe.py <video_path>
    python helpers/_internal/transcribe.py <video_path> --edit-dir /custom/edit
    python helpers/_internal/transcribe.py <video_path> --language en
    python helpers/_internal/transcribe.py <video_path> --num-speakers 2
    python helpers/_internal/transcribe.py <video_path> --audio-track 1

Multi-track sources: OBS and most screen recorders write the application on
track 0 and the microphone on track 1. Without `--audio-track` ffmpeg applies
its DEFAULT STREAM SELECTION (it picks the track with the most channels, not
track 0), which silently uploads the wrong audio and drops the narration. Use
`--audio-track N` (zero-based) to pick one. A track whose peak is below
-60 dBFS is refused before upload — silence costs the same as speech.
"""

from __future__ import annotations

import argparse
import array
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import requests


SCRIBE_URL = "https://api.elevenlabs.io/v1/speech-to-text"
_NO_ARK_FALLBACK_HINT = (
    "词级转写请改用首选 helpers/_internal/transcribe_seedasr.py"
    "（需 DOUBAO_APP_ID / DOUBAO_ACCESS_TOKEN），或离线本地兜底显式传 --backend mlx；"
    "禁止自动回退至 ark（见 GOTCHAS #1）。"
)


def _read_env_key(key: str) -> str:
    env_val = os.environ.get(key, "").strip()
    if env_val:
        return env_val
    override = os.environ.get("VIDEO_CRAFT_ENV_FILE")
    if override is None:
        candidates = [Path(__file__).resolve().parents[2] / ".env", Path(".env")]
    elif override.strip().lower() in ("", "none", "0", "false"):
        candidates = []
    else:
        candidates = [Path(override).expanduser()]
    for candidate in candidates:
        if candidate.is_file():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                k, v = line.split("=", 1)
                if k.strip() == key:
                    val = v.strip().strip('"').strip("'")
                    if val:
                        return val
    return ""


def load_api_key(required: bool = True) -> str:
    v = _read_env_key("ELEVENLABS_API_KEY")
    if not v and required:
        sys.exit(f"ELEVENLABS_API_KEY not found in .env or environment — {_NO_ARK_FALLBACK_HINT}")
    return v


def count_audio_tracks(video_path: Path) -> int:
    """How many audio streams the container holds."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=index", "-of", "csv=p=0", str(video_path)],
        capture_output=True, text=True,
    )
    return len([ln for ln in out.stdout.splitlines() if ln.strip()])


def peak_dbfs(wav_path: Path) -> float:
    """Peak level of a 16-bit PCM wav, in dBFS. -inf for digital silence."""
    peak = 0
    with wave.open(str(wav_path), "rb") as w:
        # A chunk at a time: batch mode runs several of these at once, and a
        # two-hour take is 230 MB of 16 kHz mono before the array copy doubles it.
        while frames := w.readframes(1 << 16):
            samples = array.array("h", frames)
            peak = max(peak, max(samples), -min(samples))
    return 20 * math.log10(peak / 32768) if peak > 0 else float("-inf")


def transcript_path(edit_dir: Path, video: Path, audio_track: int = 0) -> Path:
    """Where a video's transcript lands.

    The track belongs in the name, or a rerun with --audio-track hands back the
    transcript of the track it was meant to replace. Track 0 keeps the plain name
    so transcripts made before the flag existed stay valid. Batch mode tests its
    cache with this same function, so the two cannot drift apart.
    """
    suffix = "" if audio_track == 0 else f".track{audio_track}"
    return edit_dir / "transcripts" / f"{video.stem}{suffix}.json"


def extract_audio(video_path: Path, dest: Path, audio_track: int = 0) -> None:
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-map", f"0:a:{audio_track}",
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        "-bitexact",
        str(dest),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def silence_guard(video: Path, audio: Path, audio_track: int, n_tracks: int) -> None:
    """Refuse to upload a silent track: it bills the same and returns nothing."""
    peak = peak_dbfs(audio)
    if peak >= -60.0:
        return
    if n_tracks > 1:
        others = " or ".join(str(i) for i in range(n_tracks) if i != audio_track)
        hint = f"The file has {n_tracks} audio tracks; try --audio-track {others}."
    else:
        hint = "Check the source audio."
    raise RuntimeError(
        f"track {audio_track + 1} of {video.name} is silent "
        f"(peak {peak:.1f} dBFS) - not uploading. {hint}"
    )


def call_scribe(
    audio_path: Path,
    api_key: str,
    language: str | None = None,
    num_speakers: int | None = None,
) -> dict:
    data: dict[str, str] = {
        "model_id": "scribe_v1",
        "diarize": "true",
        "tag_audio_events": "true",
        "timestamps_granularity": "word",
    }
    if language:
        data["language_code"] = language
    if num_speakers:
        data["num_speakers"] = str(num_speakers)

    with open(audio_path, "rb") as f:
        resp = requests.post(
            SCRIBE_URL,
            headers={"xi-api-key": api_key},
            files={"file": (audio_path.name, f, "audio/wav")},
            data=data,
            timeout=1800,
        )

    if resp.status_code != 200:
        raise RuntimeError(f"Scribe returned {resp.status_code}: {resp.text[:500]}")

    return resp.json()


def check_quota(api_key: str, video: Path) -> tuple[float, float] | None:
    """Return (remaining, needed) credits, or None when unknowable.

    Scribe consumes roughly 1.1 credits per second of audio (measured:
    647 credits for a 582s upload). Quota exhaustion otherwise surfaces as a
    401 only AFTER the whole file is uploaded.
    """
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True).stdout.strip())
    needed = dur * 1.1
    try:
        r = requests.get("https://api.elevenlabs.io/v1/user",
                         headers={"xi-api-key": api_key}, timeout=30)
        data = r.json()
        remaining = (data.get("character_count") or {}).get("remaining_character_count")
    except Exception as e:
        # Endpoint/format quirks make this pre-check unreliable — do NOT fail
        # silently; the upload must not look "pre-checked" when it wasn't.
        print(f"  [warn] Scribe quota pre-check unavailable ({e}); "
              f"quota exhaustion will surface as a 401 after upload", flush=True)
        return None
    if remaining is None:
        print("  [warn] Scribe quota pre-check returned no data; "
              "quota exhaustion will surface as a 401 after upload", flush=True)
        return None
    return float(remaining), needed


def mlx_python() -> str:
    """Return a Python that can import mlx_whisper (current, else repo venv)."""
    try:
        import mlx_whisper  # noqa: F401
        return sys.executable
    except ImportError:
        venv = Path(__file__).resolve().parents[2] / ".venv" / "bin" / "python"
        if venv.exists():
            return str(venv)
    sys.exit(
        "mlx_whisper not importable and no <video-craft>/.venv found.\n"
        "Install `mlx-whisper` inside the video-craft venv (see install.md) "
        "to enable the local fallback.")


def transcribe_mlx(video: Path, edit_dir: Path, language: str | None, verbose: bool) -> Path:
    """Transcribe locally with mlx-whisper (helpers/_internal/mlx_transcribe.py)."""
    helper = Path(__file__).resolve().parent / "mlx_transcribe.py"
    cmd = [mlx_python(), str(helper), str(video), "--edit-dir", str(edit_dir)]
    if language:
        cmd += ["--language", language]
    if verbose:
        print(f"  [fallback] local mlx-whisper transcription", flush=True)
    subprocess.run(cmd, check=True)
    return edit_dir / "transcripts" / f"{video.stem}.json"


def transcribe_one(
    video: Path,
    edit_dir: Path,
    api_key: str,
    language: str | None = None,
    num_speakers: int | None = None,
    verbose: bool = True,
    backend: str = "auto",
    audio_track: int = 0,
) -> Path:
    """Transcribe a single video. Returns path to transcript JSON.

    Cached: returns existing path immediately if the transcript already exists.
    The cache key includes the audio track, so rerunning with --audio-track does
    not hand back the transcript of the track it was meant to replace.
    backend: auto | scribe | mlx — auto runs Scribe only (recommends
    transcribe_seedasr.py or explicit --backend mlx when unavailable).
    """
    transcripts_dir = edit_dir / "transcripts"
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    out_path = transcript_path(edit_dir, video, audio_track)

    if out_path.exists():
        if verbose:
            print(f"cached: {out_path.name}")
        return out_path

    if backend == "mlx":
        return transcribe_mlx(video, edit_dir, language, verbose)
    if backend not in ("auto", "scribe"):
        raise ValueError(f"unsupported transcription backend: {backend}")
    if not api_key:
        sys.exit(f"ELEVENLABS_API_KEY not found in .env or environment — {_NO_ARK_FALLBACK_HINT}")

    n_tracks = count_audio_tracks(video)
    if n_tracks > 1 and verbose:
        print(f"  note: {video.name} has {n_tracks} audio tracks, using track "
              f"{audio_track + 1} (--audio-track to change)", flush=True)

    quota = check_quota(api_key, video)
    if quota is not None:
        remaining, needed = quota
        if remaining < needed:
            sys.exit(
                f"Scribe quota insufficient: {remaining:.0f} credits left, "
                f"~{needed:.0f} needed for {video.name} — {_NO_ARK_FALLBACK_HINT}")

    if verbose:
        print(f"  extracting audio from {video.name}", flush=True)

    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / f"{video.stem}.wav"
        extract_audio(video, audio, audio_track)
        # Uploading silence costs the same as uploading speech and returns
        # nothing, so catch the wrong-track case before paying for it.
        silence_guard(video, audio, audio_track, n_tracks)
        size_mb = audio.stat().st_size / (1024 * 1024)
        if verbose:
            print(f"  uploading {video.stem}.wav ({size_mb:.1f} MB)", flush=True)
        try:
            payload = call_scribe(audio, api_key, language, num_speakers)
        except RuntimeError as e:
            if "401" in str(e) and backend == "auto":
                raise RuntimeError(f"Scribe rejected the upload ({e}) — {_NO_ARK_FALLBACK_HINT}") from e
            raise

    out_path.write_text(json.dumps(payload, indent=2))
    dt = time.time() - t0

    if verbose:
        kb = out_path.stat().st_size / 1024
        print(f"  saved: {out_path.name} ({kb:.1f} KB) in {dt:.1f}s")
        if isinstance(payload, dict) and "words" in payload:
            print(f"    words: {len(payload['words'])}")

    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Transcribe a video with ElevenLabs Scribe")
    ap.add_argument("video", type=Path, help="Path to video file")
    ap.add_argument(
        "--edit-dir",
        type=Path,
        default=None,
        help="Edit output directory (default: <video_parent>/edit)",
    )
    ap.add_argument(
        "--language",
        type=str,
        default=None,
        help="Optional ISO language code (e.g., 'en'). Omit to auto-detect.",
    )
    ap.add_argument(
        "--num-speakers",
        type=int,
        default=None,
        help="Optional number of speakers when known. Improves diarization accuracy.",
    )
    ap.add_argument(
        "--backend",
        choices=["auto", "scribe", "mlx"],
        default="auto",
        help="Transcription backend: auto (Scribe only), scribe, mlx",
    )
    ap.add_argument(
        "--audio-track",
        type=int,
        default=0,
        help="Zero-based audio track to transcribe. OBS writes the application on "
             "track 0 and the mic on track 1; without this ffmpeg applies its "
             "default audio stream selection, which picks the track with the most "
             "channels.",
    )
    args = ap.parse_args()

    video = args.video.resolve()
    if not video.exists():
        sys.exit(f"video not found: {video}")

    edit_dir = (args.edit_dir or (video.parent / "edit")).resolve()
    api_key = load_api_key(required=False)

    transcribe_one(
        video=video,
        edit_dir=edit_dir,
        api_key=api_key,
        language=args.language,
        num_speakers=args.num_speakers,
        backend=args.backend,
        audio_track=args.audio_track,
    )


if __name__ == "__main__":
    main()
