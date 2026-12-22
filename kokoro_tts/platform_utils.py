"""Cross-platform path, process, and locking helpers (Linux, macOS, Windows)."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator

IS_WINDOWS = sys.platform == "win32"


def get_app_dir() -> Path:
    env_home = os.environ.get("VOICE_READER_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def get_runtime_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "voice-reader"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_venv_python(app_dir: Path | None = None) -> Path:
    root = app_dir or get_app_dir()
    if IS_WINDOWS:
        return root / ".venv" / "Scripts" / "python.exe"
    return root / ".venv" / "bin" / "python"


def get_plugin_install_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins" / "voice-reader"


def detached_popen_kwargs() -> dict:
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Cross-platform exclusive advisory file lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as f:
        if IS_WINDOWS:
            import msvcrt

            f.seek(0)
            if f.tell() == 0:
                f.write(" ")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass


def terminate_pid(pid: int) -> None:
    """Terminate a process tree cleanly on Windows or POSIX."""
    if pid <= 0:
        return
    if IS_WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return
        except Exception:
            pass
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def find_voicevox_bin(app_dir: Path | None = None) -> Path | None:
    """Locate a standalone VOICEVOX Engine executable on Linux, macOS, or Windows."""
    env_bin = os.environ.get("VOICEVOX_BIN", "").strip()
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p

    root = app_dir or get_app_dir()
    search_dirs = [
        root / "voicevox_engine",
        root.parent / "agy-voicevox" / "engine",
        root.parent / "voicevox_engine",
    ]
    target_name = "run.exe" if IS_WINDOWS else "run"
    for base in search_dirs:
        if not base.exists():
            continue
        for cand in sorted(base.rglob(target_name)):
            if cand.is_file() and (IS_WINDOWS or os.access(cand, os.X_OK)):
                return cand
    return None
