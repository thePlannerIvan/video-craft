#!/usr/bin/env python3
"""The one mix output: raw/dry cut voice (+ optional ducked music) -> delivery loudness.

Default voice preset is C-preset `podcast-warm` (-14.0 LUFS / -1.5 dBTP). Pass raw/dry cut
speech directly into `audio_mix.py`; if input was already processed by `audio_fix.py`, pass
`--voice-preset none` explicitly to avoid double compression.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
INTERNAL_DIR = HERE / "_internal"
for _p in (str(HERE), str(INTERNAL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SKILL_ROOT = HERE.parent
SFX_DIR = SKILL_ROOT / "assets" / "sfx"
SFX_MANIFEST = SFX_DIR / "manifest.json"


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        lines = (r.stderr or r.stdout or "").strip().splitlines()
        detail = lines[-1][:240] if lines else f"exit {r.returncode}"
        sys.exit(f"ffmpeg 失败：{detail}")
    return r


def lufs(path: Path) -> float:
    r = run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "loudnorm=print_format=json",
             "-f", "null", "-"])
    m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr, re.S)
    if not m:
        sys.exit(f"量不到响度：{path}")
    return float(json.loads(m.group(0))["input_i"])


def probe_duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "csv=p=0", str(path)]).stdout.strip()
    return float(out)


def load_sfx_catalog() -> list[dict]:
    if not SFX_MANIFEST.is_file():
        return []
    doc = json.loads(SFX_MANIFEST.read_text(encoding="utf-8"))
    items = doc.get("items") or []
    out = []
    for item in items:
        entry = dict(item)
        entry["path"] = str((SFX_DIR / item["file"]).resolve())
        out.append(entry)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Single final mix output: pass raw/dry cut voice directly (applies C-preset "
            "'podcast-warm' by default to -14.0 LUFS / -1.5 dBTP) + optional ducked BGM. "
            "Normally call audio_mix.py directly; only pass --voice-preset none if input "
            "voice was already processed by audio_fix.py."
        )
    )
    ap.add_argument(
        "voice", nargs="?", type=Path, default=None,
        help="Raw/dry cut voice input track (normally call audio_mix.py directly without pre-running audio_fix.py)",
    )
    ap.add_argument("-o", "--output", type=Path, default=None)
    ap.add_argument("--bgm", type=Path, default=None)
    ap.add_argument("--bgm-lufs", type=float, default=-32.0)
    ap.add_argument("--target-lufs", type=float, default=-14.0)
    ap.add_argument("--tail", type=float, default=0.0, help="seconds of BGM tail after voice")
    ap.add_argument(
        "--voice-preset", "--preset", dest="voice_preset",
        choices=("none", "podcast-warm", "raw"), default="podcast-warm",
        help=(
            "Voice preset applied before mix (default: podcast-warm; expects raw/dry cut speech). "
            "Pass --voice-preset none if voice was already processed by audio_fix.py to avoid "
            "double compression; 'raw' bypasses EQ/compression/loudnorm."
        ),
    )
    ap.add_argument("--raw-voice", "--raw", dest="raw_voice", action="store_true",
                    help="Force pure raw voice without EQ/compression")
    db_group = ap.add_mutually_exclusive_group()
    db_group.add_argument("--debreath", dest="debreath", action="store_const", const=True, default=None,
                          help="Attenuate >=140ms pause breaths to -62 dBFS (default ON for podcast-warm)")
    db_group.add_argument("--no-debreath", dest="debreath", action="store_const", const=False,
                          help="Disable pause de-breathing (useful for A/B comparison)")
    ap.add_argument("--words", type=Path, default=None,
                    help="Optional caption_words.json / captions.json to hard-protect spoken word intervals during de-breathing")
    ap.add_argument("--ab", type=str, default=None,
                    help="A/B audition excerpt 'START,DUR' in seconds (writes 原始 & 处理 WAVs without BGM)")
    ap.add_argument("--ab-out", type=Path, default=None, help="A/B output directory (default: voice parent)")
    ap.add_argument("--allow-reprocess", action="store_true",
                    help="Explicitly allow re-applying a voice preset on input tagged by audio_fix.py (not recommended)")
    ap.add_argument(
        "--dry", action="store_true",
        help="One-flag pure dry voice export: bypass EQ/compression and BGM (ignores preset/BGM)",
    )
    ap.add_argument("--list-sfx", action="store_true", help="List built-in local restrained SFX assets and exit")
    ap.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    a = ap.parse_args()

    if a.list_sfx:
        items = load_sfx_catalog()
        if a.json:
            print(json.dumps({"items": items}, ensure_ascii=False, indent=2))
        else:
            for item in items:
                print(f"{item['id']}\t{item['kind']}\t{item['duration_s']}s\t{item['file']}")
        return 0

    if not a.voice:
        sys.exit("必须提供 voice 输入与 -o/--output 输出路径（或使用 --ab / --list-sfx）")
    if not a.voice.is_file():
        sys.exit(f"找不到人声：{a.voice}")
    if a.words is not None and not a.words.is_file():
        sys.exit(f"找不到词级时间轴文件：{a.words}")

    voice_mode = "raw" if (a.dry or a.raw_voice) else a.voice_preset
    effective_debreath = (
        False if a.dry
        else ((voice_mode == "podcast-warm") if a.debreath is None else bool(a.debreath))
    )

    if a.ab:
        try:
            parts = [float(v.strip()) for v in a.ab.split(",")]
            if len(parts) != 2 or parts[1] <= 0:
                raise ValueError
            start_s, dur_s = parts
        except ValueError:
            sys.exit(f"--ab 格式无效（应为 'START,DUR'，如 '5,12'）：{a.ab}")
        import audio_fix
        fallback_dir = a.output if (a.output and not a.output.suffix) else a.voice.parent
        ab_out = (a.ab_out or fallback_dir).resolve()
        ab_info = audio_fix.make_ab(
            a.voice.resolve(), ab_out, start_s, dur_s, a.target_lufs, False,
            preset=voice_mode, debreath=effective_debreath, quiet=a.json, words_path=a.words,
        )
        if a.json:
            print(json.dumps(ab_info, ensure_ascii=False))
        return 0

    if not a.output:
        sys.exit("必须提供 voice 输入与 -o/--output 输出路径（或使用 --ab / --list-sfx）")

    a.output.parent.mkdir(parents=True, exist_ok=True)
    dur = probe_duration(a.voice)

    use_bgm = None if a.dry else a.bgm

    if voice_mode == "podcast-warm" and not a.allow_reprocess:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(a.voice)],
            capture_output=True, text=True,
        )
        if probe.returncode == 0 and probe.stdout:
            try:
                tags = (json.loads(probe.stdout).get("format") or {}).get("tags") or {}
            except ValueError:
                tags = {}
            tag_val = str(tags.get("comment") or tags.get("COMMENT") or "")
            if tag_val.startswith("video-craft:") and tag_val != "video-craft:raw":
                sys.exit(
                    f"拒绝二次压限：{a.voice.name} 已带有预处理标记（{tag_val}）；"
                    "请传原始干声给 audio_mix.py，或加 --voice-preset none 跳过人声压缩（确需强制重处理加 --allow-reprocess）"
                )

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        voice_wav = a.voice
        voice_stats: dict = {}
        if voice_mode in ("podcast-warm", "raw"):
            import audio_fix
            voice_wav = tmp / "voice_prepped.wav"
            voice_stats = audio_fix.apply_voice_preset(
                a.voice, voice_wav, preset=voice_mode, target_lufs=a.target_lufs,
                debreath=effective_debreath, words_path=a.words,
            )
        elif effective_debreath:
            import _debreath
            voice_wav = tmp / "voice_debreathed.wav"
            voice_stats = _debreath.debreath_wav(a.voice, voice_wav, words_path=a.words)

        if a.dry:
            # Pure dry voice: keep exact clean signal without EQ/comp/loudnorm/SFX/BGM
            if voice_wav != a.voice:
                run(["ffmpeg", "-v", "error", "-y", "-i", str(voice_wav),
                     "-ar", "48000", "-ac", "2", str(a.output)])
            else:
                run(["ffmpeg", "-v", "error", "-y", "-i", str(a.voice),
                     "-vn", "-ar", "48000", "-ac", "2", str(a.output)])
            out_lu = lufs(a.output)
            if a.json:
                print(json.dumps({
                    "mode": "dry", "voice_preset": "raw", "debreath": False, "sfx_count": 0,
                    "output_lufs": round(out_lu, 2), "output": str(a.output),
                }, ensure_ascii=False))
            else:
                print(f"dry voice · {out_lu:.1f} LUFS -> {a.output}")
            return 0

        # Pre-level voice to exact target_lufs unless simple single-voice mode
        if not use_bgm:
            if voice_mode in ("raw", "podcast-warm"):
                # podcast-warm already ran two-pass loudnorm + true-peak limiter (-1.5 dBTP)
                run(["ffmpeg", "-v", "error", "-y", "-i", str(voice_wav),
                     "-ar", "48000", "-ac", "2", str(a.output)])
            else:
                gain = a.target_lufs - lufs(voice_wav)
                af = f"volume={gain:.2f}dB,alimiter=limit=0.841:level=false"
                run(["ffmpeg", "-v", "error", "-y", "-i", str(voice_wav), "-af", af,
                     "-ar", "48000", "-ac", "2", str(a.output)])
            out_lu = lufs(a.output)
            if a.json:
                payload = {
                    "mode": "voice-only",
                    "voice_preset": voice_mode,
                    "debreath": effective_debreath,
                    "words_protected": bool(a.words),
                    "sfx_count": 0,
                    "output_lufs": round(out_lu, 2),
                    "output": str(a.output),
                }
                if "debreath_valleys" in voice_stats:
                    payload["debreath_valleys"] = voice_stats["debreath_valleys"]
                print(json.dumps(payload, ensure_ascii=False))
            else:
                print(f"voice only · {out_lu:.1f} LUFS → {a.output}")
            return 0

        # Complex graph: voice + ducked BGM
        inputs = ["-i", str(voice_wav)]
        filters = []
        mix_labels = []

        voice_split = ",asplit=2[voice][sc]" if use_bgm else "[voice]"
        if voice_mode == "raw":
            filters.append(f"[0:a]aresample=48000,aformat=channel_layouts=stereo{voice_split}")
        else:
            v_gain = a.target_lufs - lufs(voice_wav)
            filters.append(
                f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
                f"volume={v_gain:.2f}dB,alimiter=limit=0.841:level=false{voice_split}"
            )
        mix_labels.append("[voice]")

        if not use_bgm.is_file():
            sys.exit(f"找不到 BGM：{use_bgm}")
        inputs.extend(["-i", str(use_bgm)])
        bed_gain = a.bgm_lufs - lufs(use_bgm)
        total = dur + max(0.0, a.tail)
        filters.append(
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            f"volume={bed_gain:.2f}dB,afade=t=in:st=0:d=0.8[bed0];"
            f"[bed0][sc]sidechaincompress=threshold=0.1:ratio=2.5:attack=40:release=500[bed]"
        )
        mix_labels.append("[bed]")

        amix_in = "".join(mix_labels)
        filters.append(
            f"{amix_in}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0,"
            f"loudnorm=I={a.target_lufs}:TP=-1.5:LRA=11[out]"
        )

        fc = ";".join(filters)
        run(["ffmpeg", "-v", "error", "-y", *inputs,
             "-filter_complex", fc, "-map", "[out]", "-ar", "48000", "-ac", "2", str(a.output)])
        out_lu = lufs(a.output)
        if a.json:
            print(json.dumps({
                "mode": "mix",
                "voice_preset": voice_mode,
                "debreath": effective_debreath,
                "bgm": True,
                "sfx_count": 0,
                "output_lufs": round(out_lu, 2),
                "output": str(a.output),
            }, ensure_ascii=False))
        else:
            print(f"mix · bgm=1 · {out_lu:.1f} LUFS → {a.output}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
