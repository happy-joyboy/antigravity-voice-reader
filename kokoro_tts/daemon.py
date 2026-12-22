"""Cross-platform Kokoro-82M + VOICEVOX daemon with lazy load, idle sleep, shutdown, and SSE push."""

from __future__ import annotations

import gc
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np

from .audio import SAMPLE_RATE, AudioStream, open_audio_stream
from .cleaner import clean_and_split
from .engine import VOICE_PRESETS, KokoroEngine
from .platform_utils import (
    IS_WINDOWS,
    detached_popen_kwargs,
    find_voicevox_bin,
    get_app_dir,
    get_runtime_dir,
    terminate_pid,
)
from .voicevox import DEFAULT_VOICEVOX_URL, VoicevoxClient

BASE_DIR = get_app_dir()
CONFIG_PATH = BASE_DIR / "config.json"
RUNTIME_DIR = get_runtime_dir()
PID_PATH = RUNTIME_DIR / "daemon.pid"
VV_PID_PATH = RUNTIME_DIR / "voicevox.pid"
VOICEVOX_LOG = RUNTIME_DIR / "voicevox-engine.log"
MAX_HISTORY = 10


def load_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "auto_read": False,
        "engine": "kokoro",
        "kokoro_voice": "af_bella",
        "kokoro_lang": "auto",
        "voicevox_speaker": 3,
        "speed": 1.0,
        "skip_code_blocks": True,
        "pause_sec": 0.18,
        "port": 8765,
        "voicevox_url": DEFAULT_VOICEVOX_URL,
        "idle_timeout_min": 15,
        "idle_action": "unload",
    }
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            defaults.update(loaded)
        except Exception:
            pass
    return defaults


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _read_kokoro_voice_names() -> list[str]:
    voices_bin = BASE_DIR / "models" / "voices-v1.0.bin"
    if not voices_bin.exists():
        return []
    try:
        with np.load(str(voices_bin)) as vdata:
            return sorted(vdata.files)
    except Exception:
        return []


def _stop_external_voicevox() -> None:
    """Stop VOICEVOX tracked by PID file, plus best-effort fallback on Unix/Windows."""
    if VV_PID_PATH.exists():
        try:
            pid = int(VV_PID_PATH.read_text(encoding="utf-8").strip())
            terminate_pid(pid)
        except Exception:
            pass
        try:
            VV_PID_PATH.unlink(missing_ok=True)
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/IM", "run.exe", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:
            pass
    else:
        for pattern in ("agy-voicevox/engine/.*/run", "voicevox_engine/.*/run"):
            try:
                subprocess.run(
                    ["pkill", "-TERM", "-f", pattern],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except Exception:
                pass


class VoiceDaemon:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._httpd: ThreadingHTTPServer | None = None
        self.cfg = load_config()

        self._kokoro: KokoroEngine | None = None
        self._kokoro_voices: list[str] = _read_kokoro_voice_names()

        self.voicevox = VoicevoxClient(str(self.cfg.get("voicevox_url", DEFAULT_VOICEVOX_URL)))

        self._generation = 0
        self._stop_event = threading.Event()
        self._stream: AudioStream | None = None
        self._play_thread: threading.Thread | None = None
        self._last_activity_ts: float = time.time()
        self._shutting_down: bool = False

        self.blocks: list[str] = []
        self.active_title: str = ""
        self.history: list[dict[str, Any]] = []
        self.current_index: int = -1
        self.paused_index: int = -1
        self.remaining_indices: list[int] = []
        self.is_playing: bool = False
        self.is_paused: bool = False
        self.last_error: str | None = None
        self._last_voicevox_online: bool = False
        self._last_speakers: list[dict[str, Any]] = []

        self._subs_lock = threading.Lock()
        self._subscribers: list[queue.Queue[str]] = []

        self._refresh_voicevox_status()

        self._watchdog_thread = threading.Thread(target=self._idle_watchdog, daemon=True)
        self._watchdog_thread.start()

    def attach_server(self, httpd: ThreadingHTTPServer) -> None:
        self._httpd = httpd

    def _touch(self) -> None:
        with self._lock:
            self._last_activity_ts = time.time()

    def _idle_watchdog(self) -> None:
        while not self._shutting_down:
            time.sleep(15.0)
            if self._shutting_down:
                return
            with self._lock:
                timeout_min = int(self.cfg.get("idle_timeout_min", 0) or 0)
                action = str(self.cfg.get("idle_action", "unload"))
                playing = self.is_playing
                last_ts = self._last_activity_ts
                has_loaded = (self._kokoro is not None) or self._last_voicevox_online
            if timeout_min <= 0 or playing:
                continue
            if (time.time() - last_ts) >= timeout_min * 60:
                if action == "shutdown":
                    print(f"[daemon] idle timeout ({timeout_min}m) -> shutting down", flush=True)
                    self.request_shutdown(stop_voicevox=True)
                    return
                elif has_loaded:
                    print(f"[daemon] idle timeout ({timeout_min}m) -> unloading models", flush=True)
                    self.unload_kokoro()
                    self.stop_voicevox()
                    self._touch()

    def load_kokoro(self) -> dict[str, Any]:
        self._touch()
        with self._lock:
            if self._kokoro is None:
                print("[daemon] loading Kokoro-82M into RAM...", flush=True)
                self._kokoro = KokoroEngine(BASE_DIR / "models")
                self._kokoro_voices = self._kokoro.list_voices()
                self.last_error = None
        state = self.get_state(refresh_vv=True)
        self._broadcast()
        return state

    def unload_kokoro(self) -> dict[str, Any]:
        with self._lock:
            if self.is_playing and self.cfg.get("engine") == "kokoro":
                self._generation += 1
                self._stop_event.set()
                self._abort_stream_locked()
                self.is_playing = False
                self.current_index = -1
            if self._kokoro is not None:
                print("[daemon] unloading Kokoro-82M from RAM", flush=True)
                self._kokoro = None
                gc.collect()
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def _refresh_voicevox_status(self) -> None:
        online = self.voicevox.is_online(timeout=0.5)
        speakers = self._last_speakers
        if online and not speakers:
            try:
                speakers = self.voicevox.list_speakers(force_refresh=True)
            except Exception as exc:
                self.last_error = f"VOICEVOX speakers error: {exc}"
        elif not online:
            speakers = []
        with self._lock:
            self._last_voicevox_online = online
            self._last_speakers = speakers

    def ensure_voicevox_started(self, wait_seconds: float = 12.0) -> tuple[bool, str | None]:
        self._touch()
        if self.voicevox.is_online(timeout=0.6):
            self._refresh_voicevox_status()
            self._broadcast()
            return True, None
        exe = find_voicevox_bin(BASE_DIR)
        if exe is None:
            return False, "VOICEVOX binary not found (set VOICEVOX_BIN env var or place in voicevox_engine/)."
        try:
            with VOICEVOX_LOG.open("a", encoding="utf-8") as logf:
                proc = subprocess.Popen(
                    [str(exe), "--host", "127.0.0.1", "--port", "50021"],
                    cwd=str(exe.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=logf,
                    stderr=logf,
                    **detached_popen_kwargs(),
                )
            VV_PID_PATH.write_text(str(proc.pid), encoding="utf-8")
        except Exception as exc:
            return False, str(exc)

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if self.voicevox.is_online(timeout=0.5):
                self._refresh_voicevox_status()
                self._broadcast()
                return True, None
            time.sleep(0.4)
        return False, "VOICEVOX is still starting — try again in a few seconds."

    def stop_voicevox(self) -> dict[str, Any]:
        with self._lock:
            if self.is_playing and self.cfg.get("engine") == "voicevox":
                self._generation += 1
                self._stop_event.set()
                self._abort_stream_locked()
                self.is_playing = False
                self.current_index = -1
        _stop_external_voicevox()
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if not self.voicevox.is_online(timeout=0.3):
                break
            time.sleep(0.2)
        with self._lock:
            self._last_voicevox_online = self.voicevox.is_online(timeout=0.3)
            if not self._last_voicevox_online:
                self._last_speakers = []
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def request_shutdown(self, stop_voicevox: bool = True) -> dict[str, Any]:
        with self._lock:
            self._shutting_down = True
            self._generation += 1
            self._stop_event.set()
            self._abort_stream_locked()
            self.is_playing = False
            self.is_paused = False
            self.current_index = -1
            self._kokoro = None
            gc.collect()
        if stop_voicevox:
            _stop_external_voicevox()
        try:
            PID_PATH.unlink(missing_ok=True)
        except Exception:
            pass

        def _do_exit() -> None:
            time.sleep(0.2)
            if self._httpd is not None:
                self._httpd.shutdown()

        threading.Thread(target=_do_exit, daemon=True).start()
        return {
            "ok": True,
            "daemonOnline": False,
            "kokoroLoaded": False,
            "voicevoxOnline": False,
            "isPlaying": False,
            "isPaused": False,
            "config": dict(self.cfg),
            "kokoroVoices": list(self._kokoro_voices),
            "kokoroPresets": dict(VOICE_PRESETS),
            "voicevoxSpeakers": [],
            "voicevoxInstalled": find_voicevox_bin(BASE_DIR) is not None,
            "blocks": list(self.blocks),
            "activeTitle": self.active_title,
            "history": [],
            "currentIndex": -1,
            "pausedIndex": -1,
            "idleSecondsLeft": None,
            "lastError": None,
        }

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=16)
        with self._subs_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._subs_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self) -> None:
        payload = json.dumps(self.get_state(refresh_vv=False))
        with self._subs_lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(payload)
                    except Exception:
                        dead.append(q)
            for q in dead:
                if q in self._subscribers:
                    self._subscribers.remove(q)

    def get_state(self, refresh_vv: bool = True) -> dict[str, Any]:
        if refresh_vv:
            self._refresh_voicevox_status()
        with self._lock:
            timeout_min = int(self.cfg.get("idle_timeout_min", 0) or 0)
            idle_left: int | None = None
            if timeout_min > 0 and not self.is_playing:
                idle_left = max(0, int(timeout_min * 60 - (time.time() - self._last_activity_ts)))
            return {
                "ok": True,
                "daemonOnline": True,
                "kokoroLoaded": self._kokoro is not None,
                "idleSecondsLeft": idle_left,
                "config": dict(self.cfg),
                "kokoroVoices": list(self._kokoro_voices),
                "kokoroPresets": dict(VOICE_PRESETS),
                "voicevoxOnline": self._last_voicevox_online,
                "voicevoxSpeakers": list(self._last_speakers),
                "voicevoxInstalled": find_voicevox_bin(BASE_DIR) is not None,
                "blocks": list(self.blocks),
                "activeTitle": self.active_title,
                "history": [
                    {
                        "id": h["id"],
                        "title": h["title"],
                        "preview": h["preview"],
                        "count": len(h["blocks"]),
                        "blocks": h["blocks"],
                        "ts": h["ts"],
                    }
                    for h in self.history
                ],
                "currentIndex": self.current_index,
                "pausedIndex": self.paused_index,
                "isPlaying": self.is_playing,
                "isPaused": self.is_paused,
                "lastError": self.last_error,
            }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        self._touch()
        with self._lock:
            cfg = dict(self.cfg)
            if "auto_read" in patch and patch["auto_read"] is not None:
                cfg["auto_read"] = bool(patch["auto_read"])
            if "engine" in patch and patch["engine"] in ("voicevox", "kokoro"):
                cfg["engine"] = str(patch["engine"])
            if "kokoro_voice" in patch and patch["kokoro_voice"]:
                cfg["kokoro_voice"] = str(patch["kokoro_voice"])
            if "kokoro_lang" in patch and patch["kokoro_lang"]:
                cfg["kokoro_lang"] = str(patch["kokoro_lang"])
            if "voicevox_speaker" in patch and patch["voicevox_speaker"] is not None:
                cfg["voicevox_speaker"] = int(patch["voicevox_speaker"])
            if "speed" in patch and patch["speed"] is not None:
                cfg["speed"] = max(0.5, min(2.0, float(patch["speed"])))
            if "skip_code_blocks" in patch and patch["skip_code_blocks"] is not None:
                cfg["skip_code_blocks"] = bool(patch["skip_code_blocks"])
            if "pause_sec" in patch and patch["pause_sec"] is not None:
                cfg["pause_sec"] = max(0.0, min(1.5, float(patch["pause_sec"])))
            if "idle_timeout_min" in patch and patch["idle_timeout_min"] is not None:
                cfg["idle_timeout_min"] = max(0, min(240, int(patch["idle_timeout_min"])))
            if "idle_action" in patch and patch["idle_action"] in ("unload", "shutdown"):
                cfg["idle_action"] = str(patch["idle_action"])
            self.cfg = cfg
            save_config(cfg)
            self.last_error = None
        state = self.get_state(refresh_vv=True)
        self._broadcast()
        return state

    def _abort_stream_locked(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            stream.abort()

    def stop(self, clear_pause: bool = True) -> dict[str, Any]:
        self._touch()
        with self._lock:
            self._generation += 1
            self._stop_event.set()
            self._abort_stream_locked()
            self.is_playing = False
            self.current_index = -1
            if clear_pause:
                self.is_paused = False
                self.paused_index = -1
                self.remaining_indices = []
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def pause(self) -> dict[str, Any]:
        self._touch()
        with self._lock:
            if not self.is_playing:
                return self.get_state(refresh_vv=False)
            cur = self.current_index if self.current_index >= 0 else 0
            if cur in self.remaining_indices:
                pos = self.remaining_indices.index(cur)
                self.remaining_indices = self.remaining_indices[pos:]
            self.paused_index = cur
            self.is_paused = True
            self.is_playing = False
            self._generation += 1
            self._stop_event.set()
            self._abort_stream_locked()
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if not self.is_paused or not self.remaining_indices:
                return self.get_state(refresh_vv=False)
            target = list(self.remaining_indices)
        return self.play_indices(target)

    def ingest(self, text: str, title: str = "", autoplay: bool | None = None) -> dict[str, Any]:
        self._touch()
        with self._lock:
            skip_code = bool(self.cfg.get("skip_code_blocks", True))
            auto_read = bool(self.cfg.get("auto_read", False))
        blocks = clean_and_split(text, skip_code_blocks=skip_code)
        if not blocks:
            return self.get_state(refresh_vv=False)

        should_play = auto_read if autoplay is None else bool(autoplay)
        label = title.strip() or (blocks[0][:42] + ("…" if len(blocks[0]) > 42 else ""))
        entry = {
            "id": uuid.uuid4().hex[:8],
            "title": label,
            "preview": blocks[0][:100],
            "blocks": blocks,
            "ts": int(time.time()),
        }
        with self._lock:
            self.blocks = blocks
            self.active_title = label
            self.history.insert(0, entry)
            self.history = self.history[:MAX_HISTORY]
            self.is_paused = False
            self.paused_index = -1
            self.last_error = None

        if should_play:
            return self.play_indices(list(range(len(blocks))))
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def select_history(self, entry_id: str) -> dict[str, Any]:
        self._touch()
        with self._lock:
            found = next((h for h in self.history if h["id"] == entry_id), None)
            if found is None:
                self.last_error = "History item not found."
                return self.get_state(refresh_vv=False)
            self.blocks = list(found["blocks"])
            self.active_title = found["title"]
            self.is_paused = False
            self.paused_index = -1
            self.current_index = -1
        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def _synthesize_block(self, text: str, cfg: dict[str, Any]) -> tuple[np.ndarray, int]:
        engine_name = str(cfg.get("engine", "kokoro"))
        speed = float(cfg.get("speed", 1.0))
        if engine_name == "voicevox":
            if not self.voicevox.is_online(timeout=0.4):
                raise RuntimeError("VOICEVOX is offline — click Start in Settings.")
            speaker_id = int(cfg.get("voicevox_speaker", 3))
            return self.voicevox.synthesize(text, speaker_id=speaker_id, speed=speed)
        with self._lock:
            if self._kokoro is None:
                print("[daemon] lazy-loading Kokoro-82M...", flush=True)
                self._kokoro = KokoroEngine(BASE_DIR / "models")
                self._kokoro_voices = self._kokoro.list_voices()
            kokoro = self._kokoro
        voice = str(cfg.get("kokoro_voice", "af_bella"))
        lang = str(cfg.get("kokoro_lang", "auto"))
        return kokoro.synthesize(text, voice=voice, speed=speed, lang=lang)

    def play_indices(
        self,
        indices: list[int] | None = None,
        start_index: int | None = None,
    ) -> dict[str, Any]:
        self._touch()
        with self._lock:
            if not self.blocks:
                self.last_error = "No blocks loaded."
                self._broadcast()
                return self.get_state(refresh_vv=False)
            if indices is not None:
                target = [int(i) for i in indices if 0 <= int(i) < len(self.blocks)]
            elif start_index is not None:
                s = max(0, int(start_index))
                target = list(range(s, len(self.blocks)))
            else:
                target = list(range(len(self.blocks)))
            if not target:
                self.last_error = "No valid blocks selected."
                self._broadcast()
                return self.get_state(refresh_vv=False)

            self._generation += 1
            gen = self._generation
            self._stop_event.set()
            self._abort_stream_locked()
            stop_ev = threading.Event()
            self._stop_event = stop_ev
            blocks_snapshot = list(self.blocks)
            cfg_snapshot = dict(self.cfg)

            self.remaining_indices = list(target)
            self.current_index = target[0]
            self.paused_index = -1
            self.is_paused = False
            self.is_playing = True
            self.last_error = None

            t = threading.Thread(
                target=self._run_playback,
                args=(gen, stop_ev, blocks_snapshot, target, cfg_snapshot),
                daemon=True,
            )
            self._play_thread = t
            t.start()

        state = self.get_state(refresh_vv=False)
        self._broadcast()
        return state

    def _run_playback(
        self,
        gen: int,
        stop_ev: threading.Event,
        blocks: list[str],
        indices: list[int],
        cfg: dict[str, Any],
    ) -> None:
        audio_q: queue.Queue[tuple[int, np.ndarray | None, Exception | None] | None] = queue.Queue(maxsize=1)

        def producer() -> None:
            try:
                for b_idx in indices:
                    if stop_ev.is_set():
                        break
                    try:
                        pcm, _ = self._synthesize_block(blocks[b_idx], cfg)
                    except Exception as exc:
                        audio_q.put((b_idx, None, exc))
                        return
                    while not stop_ev.is_set():
                        try:
                            audio_q.put((b_idx, pcm, None), timeout=0.05)
                            break
                        except queue.Full:
                            continue
            finally:
                while not stop_ev.is_set():
                    try:
                        audio_q.put(None, timeout=0.05)
                        break
                    except queue.Full:
                        continue

        prod = threading.Thread(target=producer, daemon=True)
        prod.start()

        try:
            stream = open_audio_stream(SAMPLE_RATE)
        except Exception as exc:
            with self._lock:
                if gen == self._generation:
                    self.last_error = f"Audio stream failed: {exc}"
                    self.is_playing = False
                    self.current_index = -1
            self._broadcast()
            return

        with self._lock:
            if gen != self._generation or stop_ev.is_set():
                stream.abort()
                return
            self._stream = stream

        pause_sec = float(cfg.get("pause_sec", 0.18))
        silence = np.zeros(int(SAMPLE_RATE * max(0.0, pause_sec)), dtype=np.float32)
        first = True
        err_msg: str | None = None

        try:
            while not stop_ev.is_set():
                try:
                    item = audio_q.get(timeout=0.05)
                except queue.Empty:
                    if not prod.is_alive():
                        break
                    continue
                if item is None:
                    break
                b_idx, pcm, err = item
                if err is not None:
                    err_msg = f"Synthesis error: {err}"
                    break
                if pcm is None or stop_ev.is_set():
                    break
                with self._lock:
                    if gen != self._generation or stop_ev.is_set():
                        break
                    self.current_index = b_idx
                    self._last_activity_ts = time.time()
                    if b_idx in self.remaining_indices:
                        pos = self.remaining_indices.index(b_idx)
                        self.remaining_indices = self.remaining_indices[pos:]
                self._broadcast()
                if not first and silence.size > 0:
                    stream.write_pcm(silence)
                first = False
                slice_len = SAMPLE_RATE // 10
                for off in range(0, pcm.shape[0], slice_len):
                    if stop_ev.is_set():
                        break
                    stream.write_pcm(pcm[off : off + slice_len])
            if not stop_ev.is_set() and err_msg is None:
                stream.finish()
            else:
                stream.abort()
        except Exception as exc:
            if not stop_ev.is_set():
                err_msg = f"Playback error: {exc}"
        finally:
            stop_ev.set()
            with self._lock:
                if self._stream is stream:
                    self._stream = None
                stream.abort()
                if gen == self._generation:
                    self.is_playing = False
                    self._last_activity_ts = time.time()
                    if not self.is_paused:
                        self.current_index = -1
                        self.remaining_indices = []
                    if err_msg:
                        self.last_error = err_msg
            prod.join(timeout=1.0)
            self._broadcast()


DAEMON: VoiceDaemon | None = None


class Handler(BaseHTTPRequestHandler):
    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, code: int, obj: dict[str, Any]) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        assert DAEMON is not None
        if self.path in ("/state", "/health"):
            self._send_json(200, DAEMON.get_state(refresh_vv=True))
            return
        if self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self._cors()
            self.end_headers()
            q = DAEMON.subscribe()
            try:
                initial = json.dumps(DAEMON.get_state(refresh_vv=True))
                self.wfile.write(f"data: {initial}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15.0)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                DAEMON.unsubscribe(q)
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        assert DAEMON is not None
        try:
            body = self._read_json()
            if self.path == "/ingest":
                self._send_json(
                    200,
                    DAEMON.ingest(
                        str(body.get("text", "")),
                        title=str(body.get("title", "")),
                        autoplay=body.get("autoplay"),
                    ),
                )
            elif self.path == "/play":
                self._send_json(
                    200,
                    DAEMON.play_indices(
                        indices=body.get("indices"),
                        start_index=body.get("start_index"),
                    ),
                )
            elif self.path == "/pause":
                self._send_json(200, DAEMON.pause())
            elif self.path == "/resume":
                self._send_json(200, DAEMON.resume())
            elif self.path == "/stop":
                self._send_json(200, DAEMON.stop())
            elif self.path == "/config":
                self._send_json(200, DAEMON.update_config(body))
            elif self.path == "/history/select":
                self._send_json(200, DAEMON.select_history(str(body.get("id", ""))))
            elif self.path == "/kokoro/load":
                self._send_json(200, DAEMON.load_kokoro())
            elif self.path == "/kokoro/unload":
                self._send_json(200, DAEMON.unload_kokoro())
            elif self.path == "/voicevox/start":
                ok, err = DAEMON.ensure_voicevox_started()
                st = DAEMON.get_state(refresh_vv=True)
                st["ok"] = ok
                if err:
                    st["lastError"] = err
                self._send_json(200 if ok else 500, st)
            elif self.path == "/voicevox/stop":
                self._send_json(200, DAEMON.stop_voicevox())
            elif self.path == "/shutdown":
                self._send_json(200, DAEMON.request_shutdown(stop_voicevox=bool(body.get("stop_voicevox", True))))
            else:
                self._send_json(404, {"ok": False, "error": "not found"})
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        print(f"[daemon] {format % args}", flush=True)


def main() -> None:
    global DAEMON
    cfg = load_config()
    port = int(cfg.get("port", 8765))
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    print(f"[daemon] starting on 127.0.0.1:{port}...", flush=True)
    DAEMON = VoiceDaemon()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    DAEMON.attach_server(httpd)
    print(
        f"[daemon] ready (lazy kokoro): engine={DAEMON.cfg['engine']}, "
        f"kokoro_loaded={DAEMON._kokoro is not None}, "
        f"voicevox_online={DAEMON._last_voicevox_online}, "
        f"idle={DAEMON.cfg.get('idle_timeout_min')}m/{DAEMON.cfg.get('idle_action')}",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[daemon] shutting down", flush=True)
        DAEMON.stop()
    finally:
        try:
            PID_PATH.unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
