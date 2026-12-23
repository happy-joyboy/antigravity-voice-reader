#!/usr/bin/env python3
"""Cross-platform Antigravity Stop hook: ingests latest reply blocks into daemon.py.

Stdlib only, fast startup, never drops cold-start replies (only records
conversationId+step_index AFTER /ingest returns HTTP 200). Always prints `{}`
and exits 0.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Allow running directly as a script from hooks.json on any OS
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from voice_reader.platform_utils import (  # noqa: E402
    detached_popen_kwargs,
    file_lock,
    get_app_dir,
    get_runtime_dir,
    get_venv_python,
)

BASE_DIR = get_app_dir()
CONFIG_PATH = BASE_DIR / "config.json"
VENV_PYTHON = get_venv_python(BASE_DIR)
RUNTIME_DIR = get_runtime_dir()
STATE_PATH = RUNTIME_DIR / "hook-state.json"
HOOK_LOG = RUNTIME_DIR / "hook.log"
DAEMON_LOG = RUNTIME_DIR / "daemon.log"
LOCK_PATH = RUNTIME_DIR / "spawn.lock"


def log(msg: str) -> None:
    try:
        with HOOK_LOG.open("a", encoding="utf-8") as f:
            f.write(msg.rstrip() + "\n")
    except Exception:
        pass


def load_port() -> int:
    try:
        return int(json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("port", 8765))
    except Exception:
        return 8765


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def get_full_content(transcript_path: Path, step_index: int | None) -> str | None:
    if step_index is None:
        return None
    full_path = transcript_path.with_name("transcript_full.jsonl")
    if not full_path.exists():
        return None
    try:
        with full_path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                if entry.get("step_index") == step_index:
                    c = entry.get("content")
                    if isinstance(c, str) and c.strip():
                        return c
    except Exception as exc:
        log(f"full transcript read error: {exc}")
    return None


def find_latest_model_reply(transcript_path: Path) -> tuple[int | None, str | None]:
    if not transcript_path.exists():
        return None, None
    last_step = None
    last_content = None
    last_truncated = False
    try:
        with transcript_path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                if entry.get("source") == "MODEL" and entry.get("type") != "GENERIC":
                    c = entry.get("content")
                    if isinstance(c, str) and c.strip():
                        last_step = entry.get("step_index")
                        last_content = c
                        last_truncated = "content" in (entry.get("truncated_fields") or [])
    except Exception as exc:
        log(f"transcript read error: {exc}")
        return None, None

    if last_content and last_truncated:
        full = get_full_content(transcript_path, last_step)
        if full:
            last_content = full
    return last_step, last_content


def post_ingest(port: int, text: str, title: str, timeout: float = 2.0) -> bool:
    url = f"http://127.0.0.1:{port}/ingest"
    data = json.dumps({"text": text, "title": title, "autoplay": None}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def is_daemon_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/state", timeout=0.4) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_daemon(port: int, wait_sec: float = 3.5) -> bool:
    if is_daemon_up(port):
        return True
    py = VENV_PYTHON if VENV_PYTHON.exists() else Path(sys.executable)
    try:
        with file_lock(LOCK_PATH):
            if not is_daemon_up(port):
                env = os.environ.copy()
                env["PYTHONPATH"] = str(BASE_DIR)
                env["VOICE_READER_HOME"] = str(BASE_DIR)
                with DAEMON_LOG.open("a", encoding="utf-8") as logf:
                    subprocess.Popen(
                        [str(py), "-m", "voice_reader.daemon"],
                        cwd=str(BASE_DIR),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=logf,
                        stderr=logf,
                        **detached_popen_kwargs(),
                    )
    except Exception as exc:
        log(f"spawn failed: {exc}")
        return False

    deadline = time.time() + wait_sec
    while time.time() < deadline:
        if is_daemon_up(port):
            return True
        time.sleep(0.2)
    return False


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception as exc:
        log(f"bad stdin: {exc}")
        print("{}")
        return

    if payload.get("terminationReason", "") in ("USER_CANCELED", "ERROR"):
        print("{}")
        return

    transcript_raw = payload.get("transcriptPath", "")
    if not transcript_raw:
        print("{}")
        return

    step_idx, content = find_latest_model_reply(Path(transcript_raw))
    if not content:
        print("{}")
        return

    conv_id = str(payload.get("conversationId", ""))
    state = load_state()
    if conv_id and step_idx is not None and state.get(conv_id) == step_idx:
        print("{}")
        return

    ws = payload.get("workspacePaths") or []
    title = Path(ws[0]).name if ws else "Chat reply"

    port = load_port()
    ok = post_ingest(port, content, title, timeout=1.5)
    if not ok:
        if ensure_daemon(port, wait_sec=3.5):
            ok = post_ingest(port, content, title, timeout=2.0)

    if ok and conv_id and step_idx is not None:
        state[conv_id] = step_idx
        save_state(state)
    elif not ok:
        log(f"ingest failed for conv={conv_id} step={step_idx}")

    print("{}")


if __name__ == "__main__":
    main()
