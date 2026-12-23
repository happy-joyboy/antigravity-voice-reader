# AGENTS.md — Voice Reader Architecture & Extension Guide

This document is the single technical reference for AI coding agents and contributors working on **Voice Reader**. Read this before modifying code so you follow existing contracts and avoid rebuilding pieces that already exist.

## 1. Purpose & Design Philosophy
- **Goal:** Lightweight, cross-platform (**Linux, macOS, Windows**) local read-aloud engine + theme-synced **Antigravity MCP App** side pane and sidebar.
- **Core constraints:**
  - Keep the core `.venv` **PyTorch-free** and fast to install (`kokoro-onnx`, `numpy`, `soundfile`, `mcp`, plus `sounddevice` on non-Linux).
  - Run heavy/GPU/experimental TTS engines as **external local HTTP servers** (like VOICEVOX), never inside the core `.venv`.
  - Keep modules small, focused, and readable — add new backends in one file rather than scattering engine logic across the daemon or UI.

## Quick Task Routing (Common User Requests)

| User asks for… | Fastest path |
| --- | --- |
| *"I want an Arabic / Korean / French / … voice"* | Already built in via **Supertonic 3** (31 languages). Switch `backend` to `"supertonic"` and set `supertonic_lang` to `"ar"` (or `"auto"`). Weights (~400 MB) download on first Load/Play. To add a different Arabic engine (e.g., Nabra-7M ONNX, Piper, `edge-tts`), follow **Recipe A**. |
| *"I want a custom / cloned voice"* | Drop a Supertonic Voice Builder `.json` file into `models/supertonic_voices/` (auto-discovered under **Custom Voices**), blend Kokoro voices (`af_heart:0.6+bf_emma:0.4`), or add a local cloner backend (Chatterbox Turbo ONNX / ZONOS3-Mini GGUF) via **Recipe A**. |
| *"Add ElevenLabs / Google Gemini TTS / OpenAI TTS"* | Follow **Recipe A**. Read API keys from `os.environ` (set in `mcp_config.json` `env`, **never** in `config.json`). Request **24 kHz mono PCM or WAV** directly so you don't need `ffmpeg` for MP3 decoding. |
| *"Don't read citations / brackets / URLs"* | Add regexes to `config.json` `"strip_patterns"` or literal swaps to `"replacements"` (**Recipe B**). |

## 2. Architecture & Data Flow

```text
Antigravity Stop Hook (hook_stop.py, stdlib-only)
  ── POST /ingest ──┐
Antigravity UI (plugin/ui/app.html, SEP-1865 MCP App)
  ── MCP tools (plugin/mcp_server.py) ──┤
CLI / REPL (voice_reader/cli.py via ./say or say.cmd)
                                        ▼
                        HTTP + SSE Daemon (daemon.py)
                            127.0.0.1:8765 (default)
                         │        │           │
                         ▼        ▼           ▼
                   cleaner.py  config.py  backends/*.py
                                   │          │
                                   ▼          ▼
                              player.py (BlockPlayer)
                          1-chunk lookahead + micro-chunks
                                      │
                                      ▼
                    audio.py (24 kHz mono float32 PCM)
               Linux: pw-cat --latency 30ms / pacat / aplay
                    Windows & macOS: sounddevice (PortAudio)
```

- **State sync:** `daemon.py` pushes live JSON snapshots over SSE (`GET /events`) so the UI never polls aggressively or rebuilds DOM needlessly.
- **Cold-start safety:** `hook_stop.py` starts `daemon.py` detached if offline and only records `(conversationId, step_index)` in `hook-state.json` **after** `POST /ingest` returns HTTP `200`.

## 3. Complete File Map

| Path | Responsibility | Key Symbols / Notes |
| --- | --- | --- |
| `voice_reader/config.py` | Single source of truth for config defaults, legacy migration, and validated patching | `DEFAULT_CONFIG`, `migrate_config()`, `load_config()`, `save_config()`, `apply_config_patch()` |
| `voice_reader/cleaner.py` | Ordered 10-stage markdown-to-speech cleaner, block splitter, micro-chunker | `clean_markdown()`, `clean_and_split()`, `split_micro_chunks()`, `parse_block_selection()`, `_strip_parentheses()`, `_strip_tables()` |
| `voice_reader/models.py` | Atomic downloader & registry for Kokoro ONNX weights (`fp32` 311 MB, `int8` 88 MB) | `KOKORO_VARIANTS`, `normalize_variant()`, `kokoro_model_path()`, `installed_kokoro_variants()`, `ensure_kokoro_models()` |
| `voice_reader/audio.py` | Cross-platform gapless raw float32 PCM streaming | `SAMPLE_RATE` (`24000`), `linux_stream_command()`, `open_audio_stream()` |
| `voice_reader/player.py` | Thread-safe lookahead player with pause/resume & WAV export | `BlockPlayer`, `save_blocks_wav()`; calls `split_micro_chunks()` for fast TTFB |
| `voice_reader/daemon.py` | Thin HTTP + SSE server, lazy backend load, idle watchdog, history (last 10) | `VoiceDaemon`, `Handler`, endpoints: `/state`, `/health`, `/events`, `/ingest`, `/play`, `/pause`, `/resume`, `/stop`, `/clear`, `/config`, `/history/select`, `/backend`, `/shutdown` |
| `voice_reader/hook_stop.py` | Stdlib-only Antigravity `Stop` hook | `find_latest_model_reply()`, `get_full_content()`, `post_ingest()`, `ensure_daemon()`; reads `transcript_full.jsonl` when truncated |
| `voice_reader/platform_utils.py` | OS-agnostic paths, detached spawning, locking, PID termination, VOICEVOX lookup | `get_app_dir()`, `get_runtime_dir()`, `get_venv_python()`, `detached_popen_kwargs()`, `file_lock()`, `terminate_pid()`, `find_voicevox_bin()` |
| `voice_reader/cli.py` | CLI & warm REPL sharing the same backends and `BlockPlayer` | `--backend`, `--voice`, `--speed`, `--pause`, `--file`, `--blocks`, `--only`, `--from`, `--out`, `--list`, `--demo`, `--repl`, `--kokoro-model`, `--keep-code`, `--keep-parens`, `--keep-tables` |
| `voice_reader/backends/base.py` | Pluggable backend interface & audio helpers | `TTSBackend` (6 abstract methods + optional `extra_settings()` / `apply_options()`), `declick()`, `resample_linear()` |
| `voice_reader/backends/kokoro.py` | In-process Kokoro-82M ONNX backend (54 voices, blends, 9 languages, FP32/INT8) | `KokoroBackend`, `VOICE_PRESETS`, `set_variant()`, `pick_lang()` |
| `voice_reader/backends/supertonic.py` | In-process Supertonic 3 ONNX backend (31 languages incl. Arabic, 10 voices + custom `.json` styles, on-demand ~400 MB download) | `SupertonicBackend`, `pick_lang()`, `default_supertonic_cache_dir()` |
| `voice_reader/backends/voicevox.py` | External local HTTP backend for VOICEVOX Engine (`127.0.0.1:50021`) | `VoicevoxBackend` (manages spawn/stop via PID file + `/version`, `/speakers`, `/audio_query`, `/synthesis`) |
| `voice_reader/backends/__init__.py` | Backend registry + drop-in auto-loader | `create_backends(app_dir, cfg)`, `discover_custom_backends()` (scans `custom_backends/*.py`) |
| `custom_backends/README.md` | Zero-edit drop-in backend template | Drop any `.py` implementing `TTSBackend` here — no core edits or UI rebuild needed |
| `plugin/mcp_server.py` | MCP App server exposing UI resource & app-only tools (offline backend list is built dynamically via `create_backends()`) | `open_voice_reader`, `get_state`, `update_config`, `backend_action`, `ingest_text`, `play_blocks`, `pause_playback`, `resume_playback`, `stop_playback`, `clear_blocks`, `select_history`, `start_daemon`, `shutdown_daemon` |
| `plugin/plugin.json` | Antigravity plugin manifest | Name, logo (`assets/logo.svg`), suggested prompts |
| `plugin/ui/app.html` | **Pre-built** single-file self-contained MCP App HTML | Generated by `ui-src/build.mjs` — commit this so users don't need Node.js |
| `ui-src/template.html` | UI markup + pure SEP-1865 host-theme CSS | Uses `--color-*` variables, zero hardcoded theme hex colors |
| `ui-src/app.ts` | UI logic (SSE client, keyed DOM updates, `CustomPicker`, Mini ASCII visualizer) | Keep controls routed through `runTool()` |
| `ui-src/build.mjs` | esbuild bundler inlining `app.ts` into `plugin/ui/app.html` | Run via `cd ui-src && npm run build` |
| `install.py` / `install.sh` / `install.ps1` | Cross-platform venv, model download, plugin sync, `mcp_config.json` & `hooks.json` generator | Supports `--skip-install`, `--skip-models`, `--kokoro-model fp32\|int8\|both` |
| `say` / `say.cmd` | Repo-root CLI launchers (POSIX / Windows) | Invoke `.venv` python with `PYTHONPATH` set |
| `tests/test_*.py` | Unit tests covering backends, config, cleaner, platform helpers, MCP server, UI hygiene | Run with `python -m pytest -v` |
| `.github/workflows/ci.yml` | GitHub Actions matrix | Tests `ubuntu-latest`, `windows-latest`, `macos-latest` on Python 3.11 |

## 4. What It Can & Cannot Do

### Currently Supported
- **Local TTS:**
  - **Kokoro-82M ONNX** in **FP32** (311 MB) or **INT8** (88 MB, ~1.75× faster load, ~38% lower RSS delta), 54 voices across 9 languages + weighted voice blending (`af_heart:0.6+jf_alpha:0.4`).
  - **Supertonic 3 ONNX** (~400 MB, downloaded on demand into `~/.cache/supertonic3` when first clicked/played), 31 languages including Arabic/English/Japanese/Korean, 10 built-in voices (`F1`–`F5`, `M1`–`M5`) + custom Voice Builder `.json` styles in `models/supertonic_voices/`, tunable **Quality Steps** (`supertonic_steps`) and **Language** override (`supertonic_lang`) in Settings.
- **Optional external engine:** VOICEVOX Engine (auto-detected if binary exists in `voicevox_engine/` or `VOICEVOX_BIN` env var).
- **Ordered 10-stage text cleaning:** Strips fenced code blocks, Markdown & TSV tables, LaTeX math (keeps currency like `$100`), links/images/URLs/HTML, `(...)` and `（...）` parentheticals (incl. nested), long Unix/Windows/`file://` paths, symbols/emojis/box-drawing, custom regex `strip_patterns`, and literal `replacements`.
- **Playback & power:** Gapless streaming, sub-sentence micro-chunks, real Pause/Resume, block selection, WAV export, last-10 reply history, lazy model loading, idle auto-unload/shutdown.
- **UI:** Pure SEP-1865 host CSS variable syncing (light/dark themes), searchable rounded `CustomPicker`, collapsible `+ Paste`, animated Mini ASCII/graffiti visualizer.

### Current Limitations (Know Before Building)
- **No built-in zero-shot voice cloning** (Kokoro uses fixed style embeddings; Supertonic 3 loads pre-exported Voice Builder `.json` styles).
- **No built-in Thai voice** (Kokoro covers 9 languages; Supertonic 3 covers 31 incl. Arabic).
- **Single shared daemon playback queue** — overlapping replies from concurrent chats replace the active queue (previous replies stay in History).
- **Sentence splitter** (`_SENTENCE_BREAK_RE` in `cleaner.py`) currently splits on `. ! ? 。 ！ ？`; Arabic `؟` and space-less Thai chunking are not yet tuned.
- **Core `.venv` excludes PyTorch/CUDA** by design.

## 5. Agent Extension Recipes

### Recipe A — Add a New TTS Backend (Zero Core Edits!)
Drop a single `.py` file into `custom_backends/` (see `custom_backends/README.md`) implementing `TTSBackend`. Voice Reader auto-discovers it on startup, renders any `extra_settings()` (`slider`, `select`, `chips`, `toggle`, `text`) automatically in Settings, and persists values in `config["backend_options"][id]` — **no edits to core files or Node.js rebuilds needed**.

```python
from __future__ import annotations
import numpy as np
from .base import TTSBackend, declick, resample_linear

class MyBackend(TTSBackend):
    id = "my_engine"
    name = "My Engine"
    load_label = "Load"
    unload_label = "Unload"

    def __init__(self) -> None:
        self._ready = False

    def is_available(self) -> bool:
        return True

    def is_loaded(self) -> bool:
        return self._ready

    def load(self) -> tuple[bool, str | None]:
        self._ready = True
        return True, None

    def unload(self) -> None:
        self._ready = False

    def list_voices(self) -> list[dict[str, str]]:
        return [{"id": "default", "label": "Default", "group": "My Engine"}]

    def synthesize(self, text: str, voice: str = "default", speed: float = 1.0) -> np.ndarray:
        pcm, src_sr = ...  # mono float32 audio
        return declick(resample_linear(pcm, src_sr))  # always return 24 kHz float32
```

2. Register it in `voice_reader/backends/__init__.py`:

```python
"my_engine": MyBackend(),
```

The daemon, CLI (`-b my_engine`), `plugin/mcp_server.py` offline state, UI engine chips, searchable voice picker, **Models & Power** button, and idle watchdog pick it up automatically — **no other file needs editing**. For heavy/GPU models, talk to an external local HTTP server like `voicevox.py` instead of adding PyTorch to `pyproject.toml`. For cloud APIs (ElevenLabs, Gemini TTS, OpenAI), read API keys from `os.environ` (never `config.json`) and request 24 kHz PCM/WAV directly.

### Recipe B — Customize Text Cleaning
- **Zero-code (user `config.json`):**
  ```json
  {
    "skip_code_blocks": true,
    "skip_parentheses": true,
    "skip_tables": true,
    "strip_patterns": ["\\[\\d+\\]", "\\b\\d{2}:\\d{2}\\b"],
    "replacements": { "kubectl": "cube control", "TTS": "text to speech" }
  }
  ```
  Invalid regexes in `strip_patterns` are safely skipped without crashing.
- **In Python (`voice_reader/cleaner.py`):** add a compiled regex near the top and call `.sub(...)` inside `clean_markdown()` at the right pipeline stage:
  1. Fenced code blocks → 2. Tables → 3. LaTeX math → 4. Links/images/code/URLs/HTML → 5. Parentheses → 6. File paths → 7. Symbol words & emoji/glyph strip → 8. `strip_patterns` → 9. `replacements` → 10. Per-line markdown/snake_case/punctuation-space polish.

### Recipe C — Add a New Setting + UI Control (5-Step Checklist)
1. `voice_reader/config.py`: add key to `DEFAULT_CONFIG`, `migrate_config()`, and `apply_config_patch()`.
2. `voice_reader/daemon.py`: read `self.cfg.get("<key>")` where needed (and react in `update_config()` if changing live state).
3. `plugin/mcp_server.py`: add `<key>: <type> | None = None` to `update_config(...)`.
4. `ui-src/template.html` + `ui-src/app.ts`: add the control using SEP-1865 CSS vars, add field to `State['config']`, sync in `render()`, send via `runTool('update_config', { <key>: val })` in `wireUI()`.
5. Rebuild UI: `cd ui-src && npm run build` (updates `plugin/ui/app.html`).

## 6. Hard Invariants & Pitfalls
- **Theme-safe UI:** `tests/test_plugin_mcp.py` enforces pure SEP-1865 CSS variables (`--color-background-primary`, `--color-text-primary`), no hardcoded `#14161b` / `#4f7cff`, and no external `<script src=...>`. Never use native `<select>` dropdowns — use `CustomPicker`.
- **Pre-built UI:** Always commit the rebuilt `plugin/ui/app.html` whenever `ui-src/` changes.
- **Never commit:** `models/`, `voicevox_engine/`, `.venv/`, `config.json`, `*.onnx`, `*.bin`, `*.wav`, logs, or PID files (all in `.gitignore`).
- **Cross-platform rules:** Use `platform_utils.py` for paths, locking (`fcntl`/`msvcrt`), and detached spawning. Never hardcode `/home/...` or `/tmp/...`.
- **`hook_stop.py` must stay stdlib-only**, exit `0`, print `{}`, and only record `hook-state.json` after HTTP `200` from `/ingest`.
- **After changing plugin/daemon code locally:** sync with `install.py --skip-install --skip-models` and send `POST http://127.0.0.1:8765/shutdown` so the next request spawns a fresh daemon.
- **After adding/changing MCP tools in `plugin/mcp_server.py`:** toggle **Voice Reader** Off → On in Antigravity Plugins (or restart Antigravity) so the long-lived stdio MCP server respawns with the updated tool schema.

## 7. Verification & Release Commands

```bash
# 1. Rebuild UI bundle (if ui-src/ changed)
cd ui-src && npm run build && cd ..

# 2. Run full test suite (all tests must pass)
.venv/bin/python -m pytest -v

# 3. Sync installed Antigravity plugin & reset running daemon
.venv/bin/python install.py --skip-install --skip-models
curl -s -X POST http://127.0.0.1:8765/shutdown > /dev/null || true
```

## 8. Improvement Roadmap (Good Next Tasks)
- **Additional lightweight backends (drop into `custom_backends/`):** **Nabra-7M-Distill-ONNX** (16 MB Apache-2.0 Gulf Arabic), **Chatterbox Turbo ONNX** (English zero-shot cloning on 6 GB GPU), or **ZONOS3-Mini GGUF** (43+ langs via external C++ HTTP server).
- **Non-Latin sentence splitting:** space-less Thai chunking heuristics in `cleaner.py`.
- **Modularize `ui-src/app.ts`** by extracting `picker.ts` and `mini-art.ts`.
