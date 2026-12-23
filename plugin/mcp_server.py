#!/usr/bin/env python3
"""Slim cross-platform MCP server for Voice Reader (generic backend_action + dynamic state)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from mcp import types
from mcp.server.mcpserver import MCPServer

IS_WINDOWS = sys.platform == "win32"
PLUGIN_DIR = Path(__file__).resolve().parent
UI_HTML_PATH = PLUGIN_DIR / "ui" / "app.html"


def _app_dir() -> Path:
    env = os.environ.get("VOICE_READER_HOME", "").strip()
    return Path(env).expanduser().resolve() if env else PLUGIN_DIR.parent


BASE_DIR = _app_dir()
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from voice_reader.backends.supertonic import SupertonicBackend  # noqa: E402
from voice_reader.config import apply_config_patch, load_config, save_config  # noqa: E402
from voice_reader.models import (  # noqa: E402
    KOKORO_VARIANTS,
    installed_kokoro_variants,
    kokoro_model_path,
    normalize_variant,
)

CONFIG_PATH = BASE_DIR / "config.json"
VENV_PYTHON = BASE_DIR / ".venv" / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
RUNTIME_DIR = Path(tempfile.gettempdir()) / "voice-reader"
RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
DAEMON_LOG = RUNTIME_DIR / "daemon.log"

APP_URI = "ui://voice-reader/app.html"
PORT = int(load_config(CONFIG_PATH).get("port", 8765))
PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Voice Reader", "hideFloatingComposer": True},
            {"type": "global", "title": "Voice Reader"},
        ]
    },
}
APP_ONLY = {"ui": {"visibility": ["app"]}}

mcp = MCPServer("voice-reader")


def _offline_state(note: str | None = None) -> dict[str, Any]:
    cfg = load_config(CONFIG_PATH)
    models_dir = BASE_DIR / "models"
    variant = normalize_variant(cfg.get("kokoro_variant", "fp32"))
    installed = set(installed_kokoro_variants(models_dir))
    voices_ok = (models_dir / "voices-v1.0.bin").exists() and (models_dir / "voices-v1.0.bin").stat().st_size > 0
    model_path = kokoro_model_path(models_dir, variant)
    kk_available = model_path.exists() and model_path.stat().st_size > 0 and voices_ok
    return {
        "ok": True,
        "daemonOnline": False,
        "idleSecondsLeft": None,
        "config": cfg,
        "backends": [
            {
                "id": "kokoro",
                "name": "Kokoro-82M",
                "available": kk_available,
                "canDownload": True,
                "loaded": False,
                "loadLabel": "Load",
                "unloadLabel": "Unload",
                "variant": variant,
                "loadedVariant": None,
                "installedVariants": sorted(installed),
                "variants": [
                    {
                        "id": vid,
                        "label": info["label"],
                        "sizeMb": info["size_mb"],
                        "installed": vid in installed,
                    }
                    for vid, info in KOKORO_VARIANTS.items()
                ],
                "voices": [],
                "voiceCount": 0,
            },
            {
                "id": "supertonic",
                "name": "Supertonic 3",
                "available": SupertonicBackend(BASE_DIR).is_available(),
                "canDownload": True,
                "loaded": False,
                "loadLabel": "Load",
                "unloadLabel": "Unload",
                "voices": SupertonicBackend(BASE_DIR).list_voices(),
                "voiceCount": len(SupertonicBackend(BASE_DIR).list_voices()),
            },
            {"id": "voicevox", "name": "VOICEVOX", "available": False, "loaded": False, "loadLabel": "Start", "unloadLabel": "Stop", "voices": [], "voiceCount": 0},
        ],
        "blocks": [],
        "activeTitle": "Server is off",
        "history": [],
        "currentIndex": -1,
        "pausedIndex": -1,
        "isPlaying": False,
        "isPaused": False,
        "lastError": note,
    }


def _http(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 3.0) -> tuple[dict[str, Any] | None, str | None]:
    port = int(load_config(CONFIG_PATH).get("port", 8765))
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        return None, f"HTTP {exc.code}: {detail}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def _ensure_daemon(wait_sec: float = 4.5) -> tuple[bool, str | None]:
    if _http("GET", "/state", timeout=0.6)[0] is not None:
        return True, None
    py = VENV_PYTHON if VENV_PYTHON.exists() else Path(sys.executable)
    env = {**os.environ, "PYTHONPATH": str(BASE_DIR), "VOICE_READER_HOME": str(BASE_DIR)}
    kwargs: dict[str, Any] = (
        {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0), "close_fds": True}
        if IS_WINDOWS
        else {"start_new_session": True, "close_fds": True}
    )
    try:
        with DAEMON_LOG.open("a", encoding="utf-8") as logf:
            subprocess.Popen([str(py), "-m", "voice_reader.daemon"], cwd=str(BASE_DIR), env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, **kwargs)
    except Exception as exc:
        return False, str(exc)
    deadline = time.time() + wait_sec
    while time.time() < deadline:
        if _http("GET", "/state", timeout=0.5)[0] is not None:
            return True, None
        time.sleep(0.25)
    return False, f"Daemon did not respond within {wait_sec:.1f}s (check {DAEMON_LOG})"


def _wrap(ok_text: str, data: dict[str, Any] | None, err: str | None) -> types.CallToolResult:
    if data is None or err is not None:
        msg = err or "Daemon unavailable"
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=msg)],
            structured_content={"ok": False, "daemonOnline": False, "lastError": msg},
            is_error=True,
        )
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=ok_text)],
        structured_content=data,
        is_error=not bool(data.get("ok", True)),
    )


@mcp.resource(APP_URI, name="Voice Reader app", mime_type="text/html;profile=mcp-app", meta={"ui": {"prefersBorder": False, "csp": {"connectDomains": [f"http://127.0.0.1:{PORT}"]}}})
def app_html() -> str:
    return UI_HTML_PATH.read_text(encoding="utf-8")


@mcp.tool(name="open_voice_reader", title="Voice Reader", description="Open the theme-synced Voice Reader panel.", meta=PANE_META)
def open_voice_reader() -> types.CallToolResult:
    data, _ = _http("GET", "/state", timeout=0.8)
    if data is None:
        return _wrap("Voice Reader opened (server off).", _offline_state(), None)
    return _wrap(f"Voice Reader ready (backend: {data['config'].get('backend')}).", data, None)


@mcp.tool(name="get_state", title="Get state", description="Fetch current daemon state without auto-starting.", meta=APP_ONLY)
def get_state() -> types.CallToolResult:
    data, _ = _http("GET", "/state", timeout=1.0)
    return _wrap("State loaded.", data, None) if data else _wrap("Server is off.", _offline_state(), None)


@mcp.tool(name="update_config", title="Update settings", description="Persist Voice Reader settings.", meta=APP_ONLY)
def update_config(
    auto_read: bool | None = None,
    backend: str | None = None,
    kokoro_variant: str | None = None,
    voice: str | None = None,
    speed: float | None = None,
    skip_code_blocks: bool | None = None,
    skip_parentheses: bool | None = None,
    skip_tables: bool | None = None,
    pause_sec: float | None = None,
    idle_timeout_min: int | None = None,
    idle_action: str | None = None,
    show_mini_art: bool | None = None,
    show_compose_box: bool | None = None,
) -> types.CallToolResult:
    patch = {k: v for k, v in locals().items() if v is not None}
    data, _ = _http("POST", "/config", patch, timeout=3.0)
    if data is not None:
        return _wrap("Settings saved.", data, None)
    save_config(CONFIG_PATH, apply_config_patch(load_config(CONFIG_PATH), patch))
    return _wrap("Settings saved (server off).", _offline_state(), None)


@mcp.tool(name="backend_action", title="Control TTS backend", description="Load or unload any registered TTS backend.", meta=APP_ONLY)
def backend_action(backend: str, action: str) -> types.CallToolResult:
    if action == "load":
        ok, err = _ensure_daemon()
        if not ok:
            return _wrap("", None, err)
    timeout = 300.0 if action == "load" else 18.0
    data, err = _http("POST", "/backend", {"backend": backend, "action": action}, timeout=timeout)
    if data is None and action == "unload":
        return _wrap(f"{backend} already off.", _offline_state(), None)
    return _wrap(f"{backend}: {action} done.", data, err)


@mcp.tool(name="ingest_text", title="Load text", description="Split text into reading blocks and optionally play.", meta=APP_ONLY)
def ingest_text(text: str, title: str = "", autoplay: bool = False) -> types.CallToolResult:
    ok, err = _ensure_daemon()
    if not ok:
        return _wrap("", None, err)
    data, err = _http("POST", "/ingest", {"text": text, "title": title, "autoplay": bool(autoplay)})
    return _wrap("Loaded text.", data, err)


@mcp.tool(name="play_blocks", title="Play blocks", description="Play specific 0-based indices or from start_index.", meta=APP_ONLY)
def play_blocks(indices: list[int] | None = None, start_index: int | None = None) -> types.CallToolResult:
    ok, err = _ensure_daemon()
    if not ok:
        return _wrap("", None, err)
    body: dict[str, Any] = {}
    if indices is not None:
        body["indices"] = [int(i) for i in indices]
    if start_index is not None:
        body["start_index"] = int(start_index)
    data, err = _http("POST", "/play", body)
    return _wrap("Playing.", data, err)


@mcp.tool(name="pause_playback", title="Pause", description="Pause playback while keeping position.", meta=APP_ONLY)
def pause_playback() -> types.CallToolResult:
    data, err = _http("POST", "/pause", {}, timeout=2.0)
    return _wrap("Paused.", data, err)


@mcp.tool(name="resume_playback", title="Resume", description="Resume playback from paused block.", meta=APP_ONLY)
def resume_playback() -> types.CallToolResult:
    data, err = _http("POST", "/resume", {}, timeout=2.0)
    return _wrap("Resumed.", data, err)


@mcp.tool(name="stop_playback", title="Stop", description="Stop playback and clear pause state.", meta=APP_ONLY)
def stop_playback() -> types.CallToolResult:
    data, err = _http("POST", "/stop", {}, timeout=2.0)
    return _wrap("Stopped.", data, err)


@mcp.tool(name="select_history", title="Select history", description="Load a prior reply from history.", meta=APP_ONLY)
def select_history(entry_id: str) -> types.CallToolResult:
    data, err = _http("POST", "/history/select", {"id": str(entry_id)}, timeout=2.0)
    return _wrap("Loaded reply.", data, err)


@mcp.tool(name="start_daemon", title="Start server", description="Start the background Voice Reader daemon.", meta=APP_ONLY)
def start_daemon() -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_sec=5.0)
    if not ok:
        return _wrap("", None, err)
    data, err = _http("GET", "/state", timeout=2.0)
    return _wrap("Server started.", data, err)


@mcp.tool(name="shutdown_daemon", title="Shut down server", description="Unload all backends and stop the daemon.", meta=APP_ONLY)
def shutdown_daemon() -> types.CallToolResult:
    _http("POST", "/shutdown", {}, timeout=3.0)
    return _wrap("Server shut down.", _offline_state(), None)


if __name__ == "__main__":
    mcp.run()
