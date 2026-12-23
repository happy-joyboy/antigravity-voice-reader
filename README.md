# Voice Reader

Cross-platform (**Linux, macOS, Windows**) local read-aloud engine powered by **Kokoro-82M** (54 voices + voice blending), **Supertonic 3 ONNX** (31 languages incl. Arabic), and optional **VOICEVOX**, wired into **Antigravity** via a theme-synced MCP App side pane and sidebar.

> **Using an AI coding agent?** Point it to [`AGENTS.md`](AGENTS.md) for the complete file map, backend contract, invariants, extension recipes, limitations, and verification commands.

## Features
- **Fast sub-sentence streaming:** Splits long blocks into short micro-clauses under the hood (`--latency 30ms` on PipeWire / PortAudio `sounddevice` on Windows & macOS) so audio starts in ~0.5–0.7 s while keeping UI blocks clean.
- **Lazy model loading & idle auto-sleep:** Starts at `0 MB` RAM; unload models or shut down the background server automatically after 5–60 min idle (or manually from **Settings → Models & Power**).
- **Theme-synced Antigravity UI:** Uses SEP-1865 host CSS variables to match any light or dark theme. Includes **Auto On/Off**, searchable rounded pickers, scalable engine chips, collapsible **+ Paste** box, live **Mini ASCII/graffiti visualizer**, real **Pause / Resume**, last-10 **History**, and keyed **Reading Blocks**.
- **Smart markdown cleaner:** Strips emojis, decorative glyphs, box drawing, LaTeX math (preserving currency like `$100`), fenced code blocks, text inside parentheses `(...)` / `（...）`, Markdown or tab-separated tables, and long file paths (`file:///.../daemon.py` → `daemon.py`); normalizes arrows/comparisons; supports custom regex `strip_patterns` and literal `replacements`. Code blocks, parentheses, and tables are each toggleable in **Settings**.
- **Pluggable backends & auto-download models:**
  - **Kokoro-82M** (`FP32` 311 MB or `INT8` 88 MB, 54 voices across 9 languages + blending), switchable in **Settings → Kokoro Model**.
  - **Supertonic 3 ONNX** (~400 MB, 31 languages incl. Arabic/English/Japanese/Korean, 10 built-in voices + custom Voice Builder `.json` styles), **downloaded on demand** the first time you click **Download & Load** or press **Play**.
  - **VOICEVOX** (optional external HTTP server on port `50021`).

## Install

### Linux / macOS
```bash
git clone https://github.com/happy-joyboy/voice-reader.git voice-reader
cd voice-reader
./install.sh
```

### Windows (PowerShell)
```powershell
git clone https://github.com/happy-joyboy/voice-reader.git voice-reader
cd voice-reader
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
| `auto_read` | `false` | Auto-play new replies (when `false`, replies still load into blocks). |
| `backend` | `"kokoro"` | Active TTS backend ID (`"kokoro"`, `"supertonic"`, `"voicevox"`, or custom). |
| `kokoro_variant` | `"fp32"` | Kokoro ONNX precision (`"fp32"` 311 MB or `"int8"` 88 MB). |
| `supertonic_steps` | `8` | Supertonic 3 quality steps (`4`–`16` in UI; `1`–`32` in config). |
| `supertonic_lang` | `"auto"` | Supertonic 3 language override (`"auto"`, `"en"`, `"ar"`, `"fr"`, … 31 languages, or `"na"`). |
| `voices` | `{"kokoro": "af_bella", "supertonic": "F1", "voicevox": "3"}` | Last selected voice ID per backend. |
| `speed` | `1.0` | Playback speed (`0.5`–`2.0`). |
| `pause_sec` | `0.18` | Silence gap between logical blocks. |
| `skip_code_blocks` | `true` | Skip fenced markdown code blocks. |
| `skip_parentheses` | `true` | Skip text inside `(...)` and `（...）`. |
| `skip_tables` | `true` | Skip Markdown pipe tables and tab-separated tables. |
| `show_mini_art` | `true` | Show the live ASCII/graffiti visualizer in Mini mode. |
| `show_compose_box` | `false` | Keep the custom text box always visible (otherwise use `+ Paste`). |
| `idle_timeout_min` | `15` | Minutes of idle time before auto-sleep (`0` = never). |
| `idle_action` | `"unload"` | `"unload"` (free model RAM) or `"shutdown"` (exit server). |
| `replacements` | `{}` | Literal speech overrides, e.g. `{"TTS": "text to speech"}`. |
| `strip_patterns` | `[]` | Custom regex patterns to remove before speaking, e.g. `["\\[\\d+\\]"]`. |
| `port` | `8765` | Local HTTP/SSE daemon port (`127.0.0.1`). |

## Add a Custom TTS Backend
Create one file implementing `TTSBackend` (e.g. `voice_reader/backends/my_engine.py`):

```python
import numpy as np
from .base import TTSBackend, declick

class MyBackend(TTSBackend):
    id = "my_engine"
    name = "My Engine"

    def is_available(self) -> bool: return True
    def is_loaded(self) -> bool: return self._ready
    def load(self) -> tuple[bool, str | None]:
        self._ready = True
        return True, None
    def unload(self) -> None:
        self._ready = False
    def list_voices(self) -> list[dict[str, str]]:
        return [{"id": "default", "label": "Default Voice", "group": "My Engine"}]
    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        pcm = ...  # 24 kHz mono float32 numpy array
        return declick(pcm)
```

Then register `"my_engine": MyBackend()` in `voice_reader/backends/__init__.py` — the daemon, CLI, MCP server, and UI engine chips all pick it up automatically.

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
- **Supertonic 3 (`supertonic`):** MIT SDK / OpenRAIL-M weights (downloaded on demand into `~/.cache/supertonic3`).
- **VOICEVOX (optional, not bundled):** Separate character-by-character attribution terms apply — follow each character's official VOICEVOX license when distributing generated audio.
