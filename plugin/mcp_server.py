#!/usr/bin/env python3
"""Portable cross-platform MCP server + MCP App backend for Voice Reader."""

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


def _get_app_dir() -> Path:
    env_home = os.environ.get("VOICE_READER_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return PLUGIN_DIR.parent


def _get_venv_python(app_dir: Path) -> Path:
    if IS_WINDOWS:
        return app_dir / ".venv" / "Scripts" / "python.exe"
    return app_dir / ".venv" / "bin" / "python"


def _detached_popen_kwargs() -> dict[str, Any]:
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


BASE_DIR = _get_app_dir()
CONFIG_PATH = BASE_DIR / "config.json"
VOICES_BIN = BASE_DIR / "models" / "voices-v1.0.bin"
VENV_PYTHON = _get_venv_python(BASE_DIR)
RUNTIME_DIR = Path(tempfile.gettempdir()) / "voice-reader"
RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
DAEMON_LOG = RUNTIME_DIR / "daemon.log"

APP_URI = "ui://voice-reader/app.html"
DAEMON_PORT = 8765


def _load_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "auto_read": False,
        "engine": "kokoro",
        "kokoro_voice": "af_bella",
        "kokoro_lang": "auto",
        "voicevox_speaker": 3,
        "speed": 1.0,
        "skip_code_blocks": True,
        "pause_sec": 0.18,
        "port": DAEMON_PORT,
        "voicevox_url": "http://127.0.0.1:50021",
        "idle_timeout_min": 15,
        "idle_action": "unload",
    }
    if CONFIG_PATH.exists():
        try:
            defaults.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return defaults


def _save_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _voicevox_installed() -> bool:
    env_bin = os.environ.get("VOICEVOX_BIN", "").strip()
    if env_bin and Path(env_bin).expanduser().is_file():
        return True
    target = "run.exe" if IS_WINDOWS else "run"
    for base in (BASE_DIR / "voicevox_engine", BASE_DIR.parent / "agy-voicevox" / "engine", BASE_DIR.parent / "voicevox_engine"):
        if base.exists() and any(p.is_file() for p in base.rglob(target)):
            return True
    return False


def _offline_state(note: str | None = None) -> dict[str, Any]:
    cfg = _load_config()
    voices: list[str] = []
    if VOICES_BIN.exists():
        try:
            import numpy as np

            with np.load(str(VOICES_BIN)) as vdata:
                voices = sorted(vdata.files)
        except Exception:
            pass
    return {
        "ok": True,
        "daemonOnline": False,
        "kokoroLoaded": False,
        "idleSecondsLeft": None,
        "config": cfg,
        "kokoroVoices": voices,
        "kokoroPresets": {
            "@anime_en": "af_heart:0.55+jf_alpha:0.45",
            "@warm": "af_heart:0.6+af_bella:0.4",
            "@narrator": "bm_george:0.7+am_michael:0.3",
            "@bright": "af_sky:0.5+af_nova:0.5",
        },
        "voicevoxOnline": False,
        "voicevoxSpeakers": [],
        "voicevoxInstalled": _voicevox_installed(),
        "blocks": [],
        "activeTitle": "Server is off",
        "history": [],
        "currentIndex": -1,
        "pausedIndex": -1,
        "isPlaying": False,
        "isPaused": False,
        "lastError": note,
    }


PORT = int(_load_config().get("port", DAEMON_PORT))
DAEMON_ORIGIN = f"http://127.0.0.1:{PORT}"

PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Voice Reader", "hideFloatingComposer": True},
            {"type": "global", "title": "Voice Reader"},
        ]
    },
}

APP_ONLY_META = {
    "ui": {"visibility": ["app"]},
}

mcp = MCPServer("voice-reader")


def _http_json(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout: float = 3.0,
) -> tuple[dict[str, Any] | None, str | None]:
    port = int(_load_config().get("port", DAEMON_PORT))
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:
            detail = str(exc)
        return None, f"HTTP {exc.code}: {detail[:200]}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def _ensure_daemon(wait_seconds: float = 4.5) -> tuple[bool, str | None]:
    st, _ = _http_json("GET", "/state", timeout=0.6)
    if st is not None:
        return True, None
    py = VENV_PYTHON if VENV_PYTHON.exists() else Path(sys.executable)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BASE_DIR)
    env["VOICE_READER_HOME"] = str(BASE_DIR)
    try:
        with DAEMON_LOG.open("a", encoding="utf-8") as logf:
            subprocess.Popen(
                [str(py), "-m", "kokoro_tts.daemon"],
                cwd=str(BASE_DIR),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=logf,
                **_detached_popen_kwargs(),
            )
    except Exception as exc:
        return False, str(exc)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        st, _ = _http_json("GET", "/state", timeout=0.5)
        if st is not None:
            return True, None
        time.sleep(0.25)
    return False, f"Daemon did not respond within {wait_seconds:.1f}s (check {DAEMON_LOG})"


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


@mcp.resource(
    APP_URI,
    name="Voice Reader app",
    mime_type="text/html;profile=mcp-app",
    meta={
        "ui": {
            "prefersBorder": False,
            "csp": {"connectDomains": [DAEMON_ORIGIN]},
        }
    },
)
def app_html() -> str:
    return UI_HTML_PATH.read_text(encoding="utf-8")


@mcp.tool(
    name="open_voice_reader",
    title="Voice Reader",
    description="Open the theme-synced Voice Reader panel (Kokoro-82M + VOICEVOX).",
    meta=PANE_META,
)
def open_voice_reader() -> types.CallToolResult:
    data, _ = _http_json("GET", "/state", timeout=0.8)
    if data is None:
        return _wrap("Voice Reader opened (server currently off).", _offline_state(), None)
    eng = data.get("config", {}).get("engine", "kokoro")
    return _wrap(f"Voice Reader ready (engine: {eng}).", data, None)


@mcp.tool(
    name="get_state",
    title="Get Voice Reader state",
    description="Fetch current daemon state without auto-starting if stopped.",
    meta=APP_ONLY_META,
)
def get_state() -> types.CallToolResult:
    data, _ = _http_json("GET", "/state", timeout=1.0)
    if data is None:
        return _wrap("Server is off.", _offline_state(), None)
    return _wrap("State loaded.", data, None)


@mcp.tool(
    name="update_config",
    title="Update Voice Reader config",
    description="Persist config changes (engine, voice, speaker, speed, auto_read, idle timer).",
    meta=APP_ONLY_META,
)
def update_config(
    auto_read: bool | None = None,
    engine: str | None = None,
    kokoro_voice: str | None = None,
    voicevox_speaker: int | None = None,
    speed: float | None = None,
    skip_code_blocks: bool | None = None,
    pause_sec: float | None = None,
    idle_timeout_min: int | None = None,
    idle_action: str | None = None,
) -> types.CallToolResult:
    patch: dict[str, Any] = {}
    if auto_read is not None:
        patch["auto_read"] = bool(auto_read)
    if engine is not None:
        patch["engine"] = str(engine)
    if kokoro_voice is not None:
        patch["kokoro_voice"] = str(kokoro_voice)
    if voicevox_speaker is not None:
        patch["voicevox_speaker"] = int(voicevox_speaker)
    if speed is not None:
        patch["speed"] = float(speed)
    if skip_code_blocks is not None:
        patch["skip_code_blocks"] = bool(skip_code_blocks)
    if pause_sec is not None:
        patch["pause_sec"] = float(pause_sec)
    if idle_timeout_min is not None:
        patch["idle_timeout_min"] = int(idle_timeout_min)
    if idle_action is not None:
        patch["idle_action"] = str(idle_action)

    data, _ = _http_json("POST", "/config", patch, timeout=3.0)
    if data is not None:
        return _wrap("Settings saved.", data, None)
    cfg = _load_config()
    cfg.update(patch)
    _save_config(cfg)
    return _wrap("Settings saved (server off).", _offline_state(), None)


@mcp.tool(
    name="ingest_text",
    title="Load text into blocks",
    description="Clean and split text into reading blocks, optionally playing immediately.",
    meta=APP_ONLY_META,
)
def ingest_text(text: str, title: str = "", autoplay: bool = False) -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_seconds=4.5)
    if not ok:
        return _wrap("", None, err)
    data, err = _http_json("POST", "/ingest", {"text": text, "title": title, "autoplay": bool(autoplay)}, timeout=3.0)
    return _wrap("Loaded text.", data, err)


@mcp.tool(
    name="play_blocks",
    title="Play reading blocks",
    description="Play specific 0-based block indices or start from an index.",
    meta=APP_ONLY_META,
)
def play_blocks(indices: list[int] | None = None, start_index: int | None = None) -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_seconds=4.5)
    if not ok:
        return _wrap("", None, err)
    body: dict[str, Any] = {}
    if indices is not None:
        body["indices"] = [int(i) for i in indices]
    if start_index is not None:
        body["start_index"] = int(start_index)
    data, err = _http_json("POST", "/play", body, timeout=3.0)
    return _wrap("Playback started.", data, err)


@mcp.tool(
    name="pause_playback",
    title="Pause playback",
    description="Pause current playback while remembering position.",
    meta=APP_ONLY_META,
)
def pause_playback() -> types.CallToolResult:
    data, err = _http_json("POST", "/pause", {}, timeout=2.0)
    return _wrap("Paused.", data, err)


@mcp.tool(
    name="resume_playback",
    title="Resume playback",
    description="Resume playback from the paused block.",
    meta=APP_ONLY_META,
)
def resume_playback() -> types.CallToolResult:
    data, err = _http_json("POST", "/resume", {}, timeout=2.0)
    return _wrap("Resumed.", data, err)


@mcp.tool(
    name="stop_playback",
    title="Stop playback",
    description="Stop current playback and clear paused state.",
    meta=APP_ONLY_META,
)
def stop_playback() -> types.CallToolResult:
    data, err = _http_json("POST", "/stop", {}, timeout=2.0)
    return _wrap("Stopped.", data, err)


@mcp.tool(
    name="select_history",
    title="Select history reply",
    description="Load a previous reply's blocks from daemon history.",
    meta=APP_ONLY_META,
)
def select_history(entry_id: str) -> types.CallToolResult:
    data, err = _http_json("POST", "/history/select", {"id": str(entry_id)}, timeout=2.0)
    return _wrap("Loaded reply from history.", data, err)


@mcp.tool(
    name="load_kokoro",
    title="Load Kokoro model",
    description="Start daemon if needed and load Kokoro-82M into RAM.",
    meta=APP_ONLY_META,
)
def load_kokoro() -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_seconds=4.5)
    if not ok:
        return _wrap("", None, err)
    data, err = _http_json("POST", "/kokoro/load", {}, timeout=12.0)
    return _wrap("Kokoro loaded.", data, err)


@mcp.tool(
    name="unload_kokoro",
    title="Unload Kokoro model",
    description="Unload Kokoro-82M from RAM while keeping the lightweight daemon alive.",
    meta=APP_ONLY_META,
)
def unload_kokoro() -> types.CallToolResult:
    data, err = _http_json("POST", "/kokoro/unload", {}, timeout=3.0)
    if data is None:
        return _wrap("Server already off.", _offline_state(), None)
    return _wrap("Kokoro unloaded.", data, err)


@mcp.tool(
    name="start_voicevox",
    title="Start VOICEVOX Engine",
    description="Launch the local standalone VOICEVOX CPU engine.",
    meta=APP_ONLY_META,
)
def start_voicevox() -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_seconds=4.5)
    if not ok:
        return _wrap("", None, err)
    data, err = _http_json("POST", "/voicevox/start", {}, timeout=18.0)
    return _wrap("VOICEVOX started.", data, err)


@mcp.tool(
    name="stop_voicevox",
    title="Stop VOICEVOX Engine",
    description="Terminate the local VOICEVOX CPU engine process to free RAM.",
    meta=APP_ONLY_META,
)
def stop_voicevox() -> types.CallToolResult:
    data, err = _http_json("POST", "/voicevox/stop", {}, timeout=6.0)
    if data is None:
        return _wrap("Server already off.", _offline_state(), None)
    return _wrap("VOICEVOX stopped.", data, err)


@mcp.tool(
    name="start_daemon",
    title="Start Voice Reader server",
    description="Start the background Voice Reader daemon.",
    meta=APP_ONLY_META,
)
def start_daemon() -> types.CallToolResult:
    ok, err = _ensure_daemon(wait_seconds=5.0)
    if not ok:
        return _wrap("", None, err)
    data, err = _http_json("GET", "/state", timeout=2.0)
    return _wrap("Server started.", data, err)


@mcp.tool(
    name="shutdown_daemon",
    title="Shut down Voice Reader server",
    description="Stop playback, unload models, stop VOICEVOX, and exit the background daemon cleanly.",
    meta=APP_ONLY_META,
)
def shutdown_daemon(stop_voicevox: bool = True) -> types.CallToolResult:
    _http_json("POST", "/shutdown", {"stop_voicevox": bool(stop_voicevox)}, timeout=3.0)
    return _wrap("Server shut down.", _offline_state(), None)


if __name__ == "__main__":
    mcp.run()
