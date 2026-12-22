# Voice Reader

Cross-platform (**Linux, macOS, Windows**) local read-aloud engine powered by **Kokoro-82M** (54 voices + voice blending) with optional **VOICEVOX** support, wired into **Antigravity** via a theme-synced MCP App side pane and sidebar.

## Features
- **Gapless local streaming:** PipeWire (`pw-cat`) / PulseAudio / ALSA on Linux, PortAudio (`sounddevice`) on Windows & macOS — with 10 ms declick fades and 1-chunk lookahead.
- **Lazy model loading & idle auto-sleep:** Starts at `0 MB` RAM; unload models or shut down the background server automatically after 5–60 min idle (or manually from **Settings → Models & Power**).
- **Theme-synced Antigravity UI:** Uses SEP-1865 host CSS variables so it matches any light or dark theme. Includes **Auto On/Off**, real **Pause / Resume**, last-10 **History**, multiline `<textarea>`, keyed **Reading Blocks** with **Select All / Clear**, and live SSE push updates.
- **Voice blending:** Mix any of Kokoro's 54 voices (e.g. `af_heart:0.6+jf_alpha:0.4` or presets like `@warm`, `@narrator`, `@bright`, `@anime_en`).
- **Auto-download models:** `kokoro-v1.0.onnx` (~311 MB) and `voices-v1.0.bin` (~27 MB) download automatically on install or first run (never stored in git).

## Install

### Linux / macOS
```bash
git clone <your-repo-url> voice-reader
cd voice-reader
./install.sh
```

### Windows (PowerShell)
```powershell
git clone <your-repo-url> voice-reader
cd voice-reader
.\install.ps1
```

Then open **Voice Reader** from Antigravity's **Side Pane `+` menu** or left sidebar.

> **Optional VOICEVOX:** Place a standalone `voicevox_engine` folder next to this repo (or set the `VOICEVOX_BIN` environment variable) and start it from **Settings → Models & Power**.

## CLI Quick Commands
```bash
./say --demo                                        # 3-voice showcase (Bella, Heart, George)
./say --list                                        # All 54 Kokoro voices + blend presets
./say --voice af_bella "Hello from Kokoro."         # Speak with Bella
./say --voice af_heart:0.6+jf_alpha:0.4 "Blend."    # Weighted voice blend
./say --file note.md --blocks                       # Preview numbered markdown blocks
./say --file note.md --only 1,3-5                   # Speak selected blocks
./say --repl                                        # Warm interactive mode
./say "Save me." --out sample.wav                   # Export WAV
```

## Development & Tests
```bash
.venv/bin/pytest -v
```
To rebuild `plugin/ui/app.html` after editing `ui-src/app.ts`, install deps in `ui-src/` and run `esbuild`.

## Licenses & Attribution
- **Voice Reader:** MIT License.
- **Kokoro-82M (`kokoro-onnx`):** Apache-2.0.
- **VOICEVOX (optional, not bundled):** Separate character-by-character attribution terms apply — follow each character's official VOICEVOX license when distributing generated audio.
