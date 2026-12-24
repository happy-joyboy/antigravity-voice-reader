# Voice Reader for Antigravity

> **Antigravity Plugin:** Built specifically for **Google Antigravity** (uses Antigravity's plugin system, `after_model` stop hooks, and SEP-1865 MCP App side pane/sidebar). It is **not** a general-purpose browser or OS-wide TTS app — though the bundled `./say` CLI can also be run standalone from the terminal.

Cross-platform (**Linux, macOS, Windows**) local read-aloud plugin powered by **Kokoro-82M** (54 voices + voice blending), optional **VOICEVOX**, and zero-edit drop-in **custom backends**, with a theme-synced side pane and sidebar UI.

> **Using an AI coding agent?** Point it to [`AGENTS.md`](AGENTS.md) for the complete file map, backend contract, invariants, extension recipes, limitations, and verification commands.

![Voice Reader Live Demo](assets/demo.gif)

> **Watch with sound:** [voice-reader-demo.mp4](assets/voice-reader-demo.mp4) *(full 45s demo with Kokoro-82M & VOICEVOX audio)*

## Screenshots

| Smart Cleaning & Reading Blocks | Settings, INT8 & Engine Switcher | Mini Mode · 5 Live ASCII Visualizers |
| :---: | :---: | :---: |
| ![Smart Cleaning & Reading Blocks](assets/overview.png) | ![Settings, INT8 & Engine Switcher](assets/settings.png) | ![Mini Mode Cassette Visualizer](assets/mini-mode.png) |

## Features
- **Fast sub-sentence streaming:** Splits long blocks into short micro-clauses under the hood (`--latency 30ms` on PipeWire / PortAudio `sounddevice` on Windows & macOS) so audio starts in ~0.5–0.7 s while keeping UI blocks clean.
- **Lazy model loading & idle auto-sleep:** Starts at `0 MB` RAM; unload models or shut down the background server automatically after 5–60 min idle (or manually from **Settings → Models & Power**).
- **Theme-synced Antigravity UI:** Uses SEP-1865 host CSS variables to match any light or dark theme. Includes **Auto On/Off**, searchable rounded pickers, scalable engine chips, collapsible **+ Paste** box, live **Mini ASCII/graffiti visualizer**, real **Pause / Resume**, last-10 **History**, and keyed **Reading Blocks**.
- **Smart markdown cleaner:** Strips emojis, decorative glyphs, box drawing, LaTeX math (preserving currency like `$100`), fenced code blocks, text inside parentheses `(...)` / `（...）`, Markdown or tab-separated tables, and long file paths (`file:///.../daemon.py` → `daemon.py`); normalizes arrows/comparisons; supports custom regex `strip_patterns` and literal `replacements`. Code blocks, parentheses, and tables are each toggleable in **Settings**.
- **Pluggable backends & auto-download models:**
  - **Kokoro-82M** (`FP32` 311 MB or `INT8` 88 MB, 54 voices across 9 languages + blending), switchable in **Settings → Kokoro Model**.
  - **VOICEVOX** (optional external HTTP server on port `50021`).
  - **Custom drop-in backends:** drop any `.py` file into `custom_backends/` — zero core edits needed.

## Install

### Linux / macOS
```bash
git clone https://github.com/happy-joyboy/antigravity-voice-reader.git antigravity-voice-reader
cd antigravity-voice-reader
./install.sh
```

### Windows (PowerShell)
```powershell
git clone https://github.com/happy-joyboy/antigravity-voice-reader.git antigravity-voice-reader
cd antigravity-voice-reader
.\install.ps1
```

Pass `--kokoro-model int8` (or `both`) to `./install.sh` / `.\install.ps1` to install the lightweight 88 MB quantized Kokoro model instead of the default 311 MB FP32 model.

Open **Voice Reader** from Antigravity's **Side Pane `+` menu** or left sidebar.

## CLI Quick Commands
On Windows, replace `./say` with `.\say.cmd`.
```bash
./say --demo                                        # 3-voice showcase (Bella, Heart, George)
./say --list                                        # All 54 Kokoro voices + blend presets
./say --voice af_bella "Hello from Kokoro."         # Speak with Bella
./say --voice af_heart:0.6+jf_alpha:0.4 "Blend."    # Weighted voice blend
./say --file note.md --blocks                       # Preview numbered markdown blocks
./say --file note.md --only 1,3-5                   # Speak selected blocks
./say --kokoro-model int8 "Light and fast."         # Use 88 MB INT8 Kokoro model
./say --file note.md --keep-parens --keep-tables    # Read parens and tables instead of skipping
./say --repl                                        # Warm interactive mode
./say "Save me." --out sample.wav                   # Export WAV
```

## Configuration (`config.json`)
| Key | Default | Description |
| --- | --- | --- |
| `auto_read` | `true` | Auto-play new replies (when `false`, replies still load into blocks). |
| `backend` | `"kokoro"` | Active TTS backend ID (`"kokoro"`, `"voicevox"`, or custom). |
| `kokoro_variant` | `"fp32"` | Kokoro ONNX precision (`"fp32"` 311 MB or `"int8"` 88 MB). |
| `voices` | `{"kokoro": "af_bella", "voicevox": "3"}` | Last selected voice ID per backend. |
| `speed` | `1.0` | Playback speed (`0.5`–`2.0`). |
| `pause_sec` | `0.18` | Silence gap between logical blocks. |
| `skip_code_blocks` | `true` | Skip fenced markdown code blocks. |
| `skip_parentheses` | `true` | Skip text inside `(...)` and `（...）`. |
| `skip_tables` | `true` | Skip Markdown pipe tables and tab-separated tables. |
| `show_mini_art` | `true` | Show the live ASCII/graffiti visualizer in Mini mode. |
| `mini_art_style` | `"graffiti"` | Mini visualizer style: `"graffiti"`, `"cassette"`, `"vinyl"`, `"cat"`, or `"wave"`. |
| `show_compose_box` | `false` | Keep the custom text box always visible (otherwise use `+ Paste`). |
| `idle_timeout_min` | `15` | Minutes of idle time before auto-sleep (`0` = never). |
| `idle_action` | `"unload"` | `"unload"` (free model RAM) or `"shutdown"` (exit server). |
| `replacements` | `{}` | Literal speech overrides, e.g. `{"TTS": "text to speech"}`. |
| `strip_patterns` | `[]` | Custom regex patterns to remove before speaking, e.g. `["\\[\\d+\\]"]`. |
| `port` | `8765` | Local HTTP/SSE daemon port (`127.0.0.1`). |

## Add a Custom TTS Backend
Drop one `.py` file into `custom_backends/` (see [`custom_backends/README.md`](custom_backends/README.md)) implementing `TTSBackend`. Voice Reader auto-discovers it on startup, adds its engine chip & voice picker, and automatically renders any `extra_settings()` (`slider`, `select`, `chips`, `toggle`, `text`) — **no edits to core files or UI rebuild needed**.

## For AI Agents & Contributors
See [`AGENTS.md`](AGENTS.md) for the complete architecture diagram, every module's responsibility, what the project can and cannot do, exact extension recipes (backends, cleaner rules, UI settings), invariants, and improvement roadmap.

## Troubleshooting & Uninstall
- **Logs:** stored in your OS temp directory under `voice-reader/` (`daemon.log`, `hook.log`, `voicevox-engine.log`).
- **Optional VOICEVOX:** place a standalone `voicevox_engine` folder next to this repo or set the `VOICEVOX_BIN` environment variable, then start it from **Settings → Models & Power**.
- **No audio on Windows/macOS:** ensure `sounddevice` is installed in `.venv` (`pip install sounddevice`).
- **Clean Uninstall:**
  - Click **Settings → Shut Down All** (or disable **Voice Reader** in Antigravity Plugins).
  - Remove `~/.gemini/config/plugins/voice-reader` (`%USERPROFILE%\.gemini\config\plugins\voice-reader` on Windows) and delete the cloned repo folder.

## Development & Tests
```bash
PYTHONPATH=. .venv/bin/pytest -v
cd ui-src && npm run build   # rebuilds plugin/ui/app.html
```

## Licenses & Attribution
- **Voice Reader:** MIT License.
- **Kokoro-82M (`kokoro-onnx`):** Apache-2.0.
- **VOICEVOX (optional, not bundled):** Separate character-by-character attribution terms apply — follow each character's official VOICEVOX license when distributing generated audio.
