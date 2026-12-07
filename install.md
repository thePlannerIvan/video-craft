---
name: video-craft-install
description: Install video-craft into the current agent (Claude Code, Codex, Antigravity, DSH, etc.) and wire up ffmpeg + the transcription keys so the user can start editing immediately.
---

# video-craft install

Use this file only for first-time install or reconnect. For daily editing, read `SKILL.md`. Always read `helpers/` — that's where the scripts live.

## What you're doing

You're setting up a conversation-driven video editor for the user. After install, the user drops raw footage into any folder, runs their agent (`claude`, `codex`, etc.) there, and says "edit these into a launch video." You do the rest by reading `SKILL.md`.

A round ends at a **playable review page in the side panel plus a to-do list — not a rendered film.**
`edit/_engineering/` holds review material (engineering state, re-renderable, not a deliverable);
`成品/` is the deliverable and is written only on the author's explicit "render it" instruction,
after a human submission covers the current review snapshot.

Three things must exist on this machine:

1. The `video-craft` skill directory, at a stable path.
2. `ffmpeg` / `ffprobe` on `$PATH` and Node.js 22+ (for SeedASR + the Remotion External Runtime Shell in `$VIDEO_CRAFT_REMOTION_HOME` or `~/.cache/video-craft/remotion-runtime/`).
3. A transcription service of the user's own: online preferred — `DOUBAO_APP_ID` + `DOUBAO_ACCESS_TOKEN` for 豆包流式语音识别 2.0 (SeedASR) in `.env`. Optional alternatives: `ELEVENLABS_API_KEY` (Scribe, cross-check) or the local mlx-whisper extra. **The repo ships no credentials**; without any, transcription cannot run — see step 5.

And one thing must be true about the current agent:

4. It can discover `SKILL.md` — either via a global skills directory (`~/.claude/skills/`, `~/.codex/skills/`, `~/.gemini/config/skills/`, `~/.dsh/skills/`) or via a `CLAUDE.md` / system-prompt import.

## Install prompt contract

- Do everything yourself. Only ask the user for things you cannot generate — **their own** transcription-service credentials, and confirmation before `brew install`. A credential goes into `<skill>/.env` only: never into a document, an example, a chat reply, a runtime copy checked into git, or a commit.
- Runtime skill directories should have a single canonical copy so edits never drift. Install via the Skills CLI (`npx skills add`) or point a single source checkout cleanly via symlink for agents that support it (Claude Code, Codex, Antigravity, DSH). Don't create stray duplicate copies of the skill folder.
- DSH is always a link, not a copy: `~/.dsh/skills/video-craft` points at the source directory you actually edit, so changes take effect immediately.
- The skill references helpers by bare name (`transcribe.py`, `render.py`). That works because SKILL.md and `helpers/` ship together — keep them as siblings when you register the skill.
- After install, verify by running one real command against one real file. Don't declare success on file-existence checks alone.

## Steps

### 1. Put the skill and its review core on a stable path

**Option A · Skills CLI install (recommended — one command per repo)**

```bash
npx skills add https://github.com/thePlannerIvan/planners-review-core --skill planners-review-core -y
npx skills add https://github.com/thePlannerIvan/video-craft --skill video-craft -y
```

It prints where it wrote each skill (for example `~/.claude/skills/video-craft` or `~/.codex/skills/video-craft`). Point `CRAFT_SRC` at the installed `video-craft` directory:

```bash
CRAFT_SRC="${CRAFT_SRC:-$HOME/.claude/skills/video-craft}"
CATEGORY_PY="${CATEGORY_PY:-python3}"
```

**Option B · Source clone checkout**

```bash
# Clone both siblings under the same parent directory (or set PLANNERS_MODULES_HOME):
git clone https://github.com/thePlannerIvan/planners-review-core.git
git clone https://github.com/thePlannerIvan/video-craft.git
CRAFT_SRC="${CRAFT_SRC:-$(pwd)/video-craft}"
CATEGORY_PY="${CATEGORY_PY:-python3}"
```

If updating an existing clone, run `git -C "$CRAFT_SRC" pull --ff-only` and continue.

Both tracks — fail with the exact fix rather than continuing on a path that is not there:

```bash
[ -d "$CRAFT_SRC" ] || { echo "CRAFT_SRC not found: $CRAFT_SRC" >&2; echo "  fix: CRAFT_SRC=<the video-craft directory>" >&2; exit 1; }
command -v "$CATEGORY_PY" >/dev/null || { echo "CATEGORY_PY not executable: $CATEGORY_PY" >&2; echo "  fix: CATEGORY_PY=<python 3.9+>" >&2; exit 1; }
cd "$CRAFT_SRC"
```

### 2. Python

Use any Python 3.9+ interpreter (`python3`, or an active virtualenv). This Skill's runtime dependencies are declared in `pyproject.toml` (`requests`, `librosa`, `matplotlib`, `pillow`, `numpy`, plus `playwright` if running browser verification suites):

```bash
"$CATEGORY_PY" -V                     # must be 3.9+
"$CATEGORY_PY" -m pip install -e "$CRAFT_SRC"
```

### 3. Install ffmpeg + initialize External Runtime Shell (Remotion 4)

`ffmpeg`, `ffprobe`, and Node.js 22+ are hard requirements (`yt-dlp` is optional). Motion projects use Remotion 4, installed into a single portable External Runtime Shell (`$VIDEO_CRAFT_REMOTION_HOME` or `~/.cache/video-craft/remotion-runtime/`) outside your video folders and cloud sync drives — **never install `node_modules` inside a video project**.

```bash
# macOS
command -v ffmpeg >/dev/null || brew install ffmpeg
command -v yt-dlp >/dev/null || brew install yt-dlp     # optional

# Initialize the shared Remotion External Runtime Shell (idempotent; reuses installed Chrome/Chromium or $REMOTION_BROWSER_EXECUTABLE if present, avoiding unnecessary headless-shell downloads on restricted networks)
"$CATEGORY_PY" "$CRAFT_SRC"/helpers/remotion_runtime.py setup
# Optional: explicitly fetch Remotion's bundled Chrome Headless Shell on demand
# "$CATEGORY_PY" "$CRAFT_SRC"/helpers/remotion_runtime.py setup --download-browser
"$CATEGORY_PY" "$CRAFT_SRC"/helpers/remotion_runtime.py doctor

# Optional China mainland mirror tip (respects user npm config; never hardcoded in scripts):
# NPM_CONFIG_REGISTRY=https://registry.npmmirror.com "$CATEGORY_PY" "$CRAFT_SRC"/helpers/remotion_runtime.py setup

# Debian / Ubuntu
# sudo apt-get update && sudo apt-get install -y ffmpeg
# pip install yt-dlp

# Arch
# sudo pacman -S ffmpeg yt-dlp
```

If `brew` / `apt` / `pacman` requires a sudo prompt, tell the user the exact command and wait. Do not invent a password. If you skip `setup` now, ensure Node.js 22+ and `ffmpeg` are on `$PATH` first — Remotion stage and gate commands will validate prerequisites and lazily install missing runtime packages/browser via `remotion_runtime.py` (or run `helpers/remotion_runtime.py setup` directly upfront).

### 4. Register the skill with the current agent

If you installed via `npx skills add` (Option A), the Skills CLI already registered Claude Code / Codex / Cursor skills it detected. If you cloned from source (Option B), register or symlink the whole `video-craft` and `planners-review-core` directories cleanly (never symlink just `SKILL.md` — `helpers/` must sit next to it):

- **Claude Code / Codex** — install with `npx skills add` above, or symlink into `~/.claude/skills/` / `~/.codex/skills/`:

    ```bash
    ln -sfn "$CRAFT_SRC" ~/.claude/skills/video-craft
    ```

- **Antigravity** — symlink to your canonical `video-craft` (and `planners-review-core`) directory:

    ```bash
    mkdir -p ~/.gemini/config/skills
    ln -sfn "$CRAFT_SRC" ~/.gemini/config/skills/video-craft
    ```

- **DSH (DeepSeek Harness)** — link the directory you actually run so changes take effect immediately:

    ```bash
    mkdir -p ~/.dsh/skills
    ln -sfn "$CRAFT_SRC" ~/.dsh/skills/video-craft
    ```

- **Module discovery check** — `helpers/_internal/lib/planners_modules.py` resolves `planners-review-core` read-only from `$PLANNERS_MODULES_HOME`, sibling skill directories, `~/.planners-modules/`, or `~/.agents|~/.codex|~/.claude|~/.gemini/config/skills`. Run `python3 "$CRAFT_SRC"/helpers/_internal/lib/planners_modules.py --check` to verify it resolves without error.

**Another agent (Hermes / Openclaw / …):** use that agent's own installer if it has one, or register the whole directory (`SKILL.md` + `helpers/` as siblings).

If you can't tell which agent you're in, ask the user once: "which agent am I running under
— Claude Code, Codex, Antigravity, DSH, or something else?" Then pick the right target.

### 5. Transcription: an online service is the default

Word-level timing is the spine of cutting, captions, and delivery, so the default backend is an **online transcription service**: 豆包流式语音识别 2.0 (SeedASR SAUC, `volc.seedasr.sauc.duration`), driven by `helpers/_internal/transcribe_seedasr.py`. It returns per-word millisecond timestamps and does not invent words in silence. Read `GOTCHAS.md` #1 before choosing anything else.

| # | backend | credentials / runtime | role |
|---|---|---|---|
| 1 | **SeedASR 2.0 (online, `transcribe_seedasr.py`)** | `DOUBAO_APP_ID` + `DOUBAO_ACCESS_TOKEN` in `.env` — 火山引擎 **语音技术** console, old-style AppID/token pair — plus Node 22 and `ws` in the copy you run | **preferred**: the word-level source |
| 2 | Scribe (ElevenLabs, `transcribe.py --backend scribe`) | `ELEVENLABS_API_KEY` | optional second engine for cross-checking (its tokens merge — GOTCHAS #2) |
| 3 | mlx-whisper (local, `mlx_transcribe.py`) | `pip install -e '.[mlx]'` | offline last resort |

`transcribe.py --backend auto` runs Scribe only when `ELEVENLABS_API_KEY` is present and fails clearly when missing or unauthorized (it never falls back to `mlx` or any multimodal LLM — `--backend ark` has been physically removed). Use `--backend mlx` only for explicit offline fallback. Word-level transcription always goes through `transcribe_seedasr.py`. The SeedASR pair and an Ark LLM key are **different accounts** — an Ark key cannot stand in for the speech-console pair.

Check what the user already has before asking for anything:

```bash
# a) already exported?
[ -n "$DOUBAO_APP_ID" ] && echo "seedasr app id env"
[ -n "$DOUBAO_ACCESS_TOKEN" ] && echo "seedasr token env"
# b) .env at the skill root?
grep -qE '^DOUBAO_APP_ID=.+' "$CRAFT_SRC"/.env 2>/dev/null && echo "seedasr app id dotenv"
grep -qE '^DOUBAO_ACCESS_TOKEN=.+' "$CRAFT_SRC"/.env 2>/dev/null && echo "seedasr token dotenv"
# c) the WebSocket bridge resolves from the copy you actually run
(cd "$CRAFT_SRC" && node -e "require.resolve('ws')") 2>/dev/null && echo "ws OK" \
  || echo "ws missing: cd $CRAFT_SRC && npm install ws"
```

If the pair is missing, ask the user once for **their own** speech-console credentials (they must open the 语音技术 console and enable 流式语音识别 themselves — you cannot generate one), and write only the missing keys rather than clobbering the file:

```bash
touch "$CRAFT_SRC"/.env && chmod 600 "$CRAFT_SRC"/.env
grep -q '^DOUBAO_APP_ID=' "$CRAFT_SRC"/.env \
  || printf 'DOUBAO_APP_ID=%s\n' "$DOUBAO_APP_ID" >> "$CRAFT_SRC"/.env
grep -q '^DOUBAO_ACCESS_TOKEN=' "$CRAFT_SRC"/.env \
  || printf 'DOUBAO_ACCESS_TOKEN=%s\n' "$DOUBAO_ACCESS_TOKEN" >> "$CRAFT_SRC"/.env
```

Rules that make this safe to publish:

- Never echo a credential in tool output, a document, an example, or a commit. `.env` is gitignored — keep it that way, and never put a credential in a user's footage directory.
- Each runtime copy reads its **own** `.env` — fill the copy you actually run from (`~/.codex/skills/video-craft`, `~/.claude/skills/video-craft`, or the library source).
- No transcript without a credential: if the user has none, say so and stop. Never substitute a generic model and present its output as word-level timing.
- These docs and `.env.example` carry placeholders only. Publishing this Skill publishes the service choice and the key names — not anyone's account.

Optional second engine (only if the user supplies that key too):

```bash
# ElevenLabs: ask for a model list with the key. 200 = usable.
# (`/v1/user` is NOT a valid probe any more — it returns 401 even for a
#  working key, which sent a previous install down a wrong path.)
curl -s -o /dev/null -w '%{http_code}\n' \
  -H "xi-api-key: $(sed -n 's/^ELEVENLABS_API_KEY=//p' "$CRAFT_SRC"/.env)" \
  https://api.elevenlabs.io/v1/models
```

`200` for ElevenLabs means the key is usable. `401` means wrong/expired key — ask once more and stop. Anything else (network, 5xx), move on and verify during first real transcription.

There is no credit-free handshake probe for SeedASR: the honest check is one 2–5 s clip through `transcribe_seedasr.py`, and it bills a call — run it only when the user asks, not during routine install.

To enable the local mlx fallback (only when the user wants an offline path):

```bash
"$CATEGORY_PY" -m pip install -e "$CRAFT_SRC[mlx]"   # installs mlx-whisper
```

### 6. Verify end-to-end

Run one real thing. Prefer the lightest verification that still proves the pipeline is wired up:

```bash
"$CATEGORY_PY" "$CRAFT_SRC"/helpers/deliver.py --help >/dev/null && echo "helpers OK"
"$CATEGORY_PY" "$CRAFT_SRC"/helpers/remotion_runtime.py doctor
ffprobe -version | head -1
```

Full transcription test is optional at install time — SeedASR and Scribe both bill per call. Better to wait until the user hands you their first clip.

### 7. Hand off

Tell the user, in one short message:

- Where the skill is installed (`$CRAFT_SRC`).
- That they should `cd` into their footage folder and start their agent there (e.g. `claude`).
- That a good first message is: *"edit these into a launch video"* or *"inventory these takes and propose a strategy."*
- That a round ends at a **playable review page in the side panel plus a to-do list**, not a film: outputs land in `<videos_dir>/edit/` (review material, including `edit/_engineering/`), while `成品/` is the deliverable and only gets written on their explicit "render it" instruction after a human submission covers the current snapshot. The skill repo stays clean.

## Keeping the skill current

- **Installed via Skills CLI:** re-run the two `npx skills add` commands from step 1 (`planners-review-core` and `video-craft`); `pyproject.toml` changes → re-run `"$CATEGORY_PY" -m pip install -e "$CRAFT_SRC"`.
- **Cloned from git:** run `git -C "$CRAFT_SRC" pull --ff-only`, and re-run `"$CATEGORY_PY" -m pip install -e "$CRAFT_SRC"` if `pyproject.toml` changed.

## Cold-start reminders

- Register the **whole directory**, not just `SKILL.md`. The helpers and `planners-review-core` need to resolve cleanly.
- If `.env` exists but the key is empty, treat it the same as missing — don't assume existence means validity.
- `ffmpeg` from static builds works fine. Any modern (≥ 4.x) build is enough for the cut/render path, **but check for libass before promising burned subtitles**: `ffmpeg -filters | grep -c subtitles` must be ≥ 1. Homebrew's default `ffmpeg` on this machine ships WITHOUT `--enable-libass`, so the `subtitles`/`ass` filters do not exist and `render.py` without `--no-subtitles` fails with "No such filter: 'subtitles'". The independent-SRT delivery path (`--no-subtitles` + `srt_export.py`) is unaffected — and is the recommended Chinese-caption path anyway. If burned subtitles are truly required, install a libass-enabled build (`brew install ffmpeg --with-libass` on older formulae, or a static gpl build that includes libass).
- `yt-dlp` is optional. Don't block install on it; install lazily the first time a user asks to pull from a URL.
- Node.js/npm are needed for Remotion 4 (Node 22+) AND for the preferred transcriber: `transcribe_seedasr.py` bridges to the 豆包 streaming API through `helpers/_internal/doubao_asr_file.js` over WebSocket, which needs `ws` installed in the repo (not just "somewhere on the machine"):

  ```bash
  cd "$CRAFT_SRC" && npm install ws   # Node 22+
  ```

  Without it the WebSocket bridge fails immediately. This bit a real install:
  three synced copies of the skill existed, only one had `node_modules/ws`, and
  the run had to borrow it via `NODE_PATH`. Install it in whatever copy you
  actually run from.
- The preferred SeedASR backend needs a speech-console `DOUBAO_APP_ID` + `DOUBAO_ACCESS_TOKEN` pair in `.env` (an Ark LLM key is a different account and will not work; the full check list is step 5).
- Remotion 4 (via the shared External Runtime Shell managed by `helpers/remotion_runtime.py`) is the single animation engine for `motion` projects; all dependencies live under `$VIDEO_CRAFT_REMOTION_HOME` or `~/.cache/video-craft/remotion-runtime/` and are injected automatically when running live-stage preview, `remotion still`, or `remotion render`. (Frozen legacy HyperFrames projects are archived at git tag `v3-hyperframes-archive`.)
- Never run transcription as part of install verification unless the user explicitly asks — SeedASR and Scribe both bill per call.
- If the user is on Linux without a package manager Claude recognizes, print the manual `ffmpeg` install URL and wait rather than guessing.

### Note on Python virtual environments

Use one dedicated Python 3.9+ environment (system `python3` or a `venv` you activate consistently) for running `helpers/*.py` and `pip install -e "$CRAFT_SRC"`.

