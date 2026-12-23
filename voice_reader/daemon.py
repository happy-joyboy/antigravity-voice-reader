"""Slim HTTP + SSE daemon coordinating pluggable TTS backends and BlockPlayer."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .backends import TTSBackend, create_backends
from .cleaner import clean_and_split
from .config import apply_config_patch, load_config, save_config
from .platform_utils import get_app_dir, get_runtime_dir
from .player import BlockPlayer

BASE_DIR = get_app_dir()
CONFIG_PATH = BASE_DIR / "config.json"
PID_PATH = get_runtime_dir() / "daemon.pid"
MAX_HISTORY = 10


class VoiceDaemon:
    def __init__(self, backends: dict[str, TTSBackend] | None = None) -> None:
        self._lock = threading.RLock()
        self._httpd: ThreadingHTTPServer | None = None
        self.cfg = load_config(CONFIG_PATH)
        self.backends = backends if backends is not None else create_backends(BASE_DIR, self.cfg)
        if self.cfg["backend"] not in self.backends:
            self.cfg["backend"] = next(iter(self.backends))

        self.player = BlockPlayer(on_change=self._on_player_change)
        self._last_activity_ts = time.time()
        self._shutting_down = False
        self.blocks: list[str] = []
        self.active_title: str = ""
        self.history: list[dict[str, Any]] = []
        self.last_error: str | None = None

        self._subs_lock = threading.Lock()
        self._subscribers: list[queue.Queue[str]] = []

        threading.Thread(target=self._idle_watchdog, daemon=True).start()

    def attach_server(self, httpd: ThreadingHTTPServer) -> None:
        self._httpd = httpd

    def _touch(self) -> None:
        with self._lock:
            self._last_activity_ts = time.time()

    def _on_player_change(self) -> None:
        self._touch()
        self._broadcast()

    def _idle_watchdog(self) -> None:
        while not self._shutting_down:
            time.sleep(15.0)
            if self._shutting_down:
                return
            with self._lock:
                timeout_min = int(self.cfg.get("idle_timeout_min", 0) or 0)
                action = str(self.cfg.get("idle_action", "unload"))
                playing = self.player.is_playing
                last_ts = self._last_activity_ts
            if timeout_min <= 0 or playing:
                continue
            if (time.time() - last_ts) >= timeout_min * 60:
                if action == "shutdown":
                    print(f"[daemon] idle {timeout_min}m -> shutting down", flush=True)
                    self.request_shutdown()
                    return
                if any(b.is_loaded() for b in self.backends.values()):
                    print(f"[daemon] idle {timeout_min}m -> unloading backends", flush=True)
                    for b in self.backends.values():
                        b.unload()
                    self._touch()
                    self._broadcast()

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
        payload = json.dumps(self.get_state())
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
                self._subscribers.remove(q)

    def get_state(self) -> dict[str, Any]:
        snap = self.player.snapshot()
        with self._lock:
            timeout_min = int(self.cfg.get("idle_timeout_min", 0) or 0)
            idle_left = None
            if timeout_min > 0 and not snap["isPlaying"]:
                idle_left = max(0, int(timeout_min * 60 - (time.time() - self._last_activity_ts)))
            return {
                "ok": True,
                "daemonOnline": True,
                "idleSecondsLeft": idle_left,
                "config": dict(self.cfg),
                "backends": [b.status() for b in self.backends.values()],
                "blocks": list(self.blocks),
                "activeTitle": self.active_title,
                "history": [
                    {"id": h["id"], "title": h["title"], "preview": h["preview"], "count": len(h["blocks"]), "ts": h["ts"]}
                    for h in self.history
                ],
                "currentIndex": snap["currentIndex"],
                "pausedIndex": snap["pausedIndex"],
                "isPlaying": snap["isPlaying"],
                "isPaused": snap["isPaused"],
                "lastError": self.last_error or snap["lastError"],
            }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        self._touch()
        with self._lock:
            prev_variant = self.cfg.get("kokoro_variant", "fp32")
            prev_st_steps = self.cfg.get("supertonic_steps", 8)
            prev_st_lang = self.cfg.get("supertonic_lang", "auto")
            self.cfg = apply_config_patch(self.cfg, patch, valid_backends=set(self.backends))
            save_config(CONFIG_PATH, self.cfg)
            self.last_error = None
            new_variant = self.cfg.get("kokoro_variant", "fp32")
            new_st_steps = self.cfg.get("supertonic_steps", 8)
            new_st_lang = self.cfg.get("supertonic_lang", "auto")
            active_backend = self.cfg.get("backend")
        if new_variant != prev_variant:
            if self.player.is_playing and active_backend == "kokoro":
                self.player.stop()
            kk = self.backends.get("kokoro")
            if kk is not None and hasattr(kk, "set_variant"):
                kk.set_variant(str(new_variant))
        if new_st_steps != prev_st_steps or new_st_lang != prev_st_lang:
            st_bk = self.backends.get("supertonic")
            if st_bk is not None and hasattr(st_bk, "set_params"):
                st_bk.set_params(steps=int(new_st_steps), lang=str(new_st_lang))
        if isinstance(patch.get("backend_options"), dict):
            all_opts = self.cfg.get("backend_options") or {}
            for bid in patch["backend_options"]:
                bk = self.backends.get(str(bid))
                opts = all_opts.get(str(bid))
                if bk is not None and isinstance(opts, dict):
                    bk.apply_options(opts)
        self._broadcast()
        return self.get_state()

    def backend_action(self, backend_id: str, action: str) -> tuple[bool, dict[str, Any]]:
        self._touch()
        backend = self.backends.get(backend_id)
        if backend is None:
            self.last_error = f"Unknown backend: {backend_id}"
            self._broadcast()
            return False, self.get_state()

        if action == "load":
            ok, err = backend.load()
            self.last_error = None if ok else (err or f"Failed to load {backend.name}")
            self._broadcast()
            return ok, self.get_state()
        if action == "unload":
            if self.player.is_playing and self.cfg.get("backend") == backend_id:
                self.player.stop()
            backend.unload()
            self.last_error = None
            self._broadcast()
            return True, self.get_state()

        self.last_error = f"Unknown action: {action}"
        self._broadcast()
        return False, self.get_state()

    def ingest(self, text: str, title: str = "", autoplay: bool | None = None) -> dict[str, Any]:
        self._touch()
        blocks = clean_and_split(
            text,
            skip_code_blocks=bool(self.cfg.get("skip_code_blocks", True)),
            skip_parentheses=bool(self.cfg.get("skip_parentheses", True)),
            skip_tables=bool(self.cfg.get("skip_tables", True)),
            replacements=self.cfg.get("replacements") or None,
            strip_patterns=self.cfg.get("strip_patterns") or None,
        )
        if not blocks:
            return self.get_state()
        should_play = bool(self.cfg.get("auto_read", False)) if autoplay is None else bool(autoplay)
        label = title.strip() or (blocks[0][:42] + ("…" if len(blocks[0]) > 42 else ""))
        entry = {"id": uuid.uuid4().hex[:8], "title": label, "preview": blocks[0][:100], "blocks": blocks, "ts": int(time.time())}
        with self._lock:
            self.blocks = blocks
            self.active_title = label
            self.history = [entry, *self.history][:MAX_HISTORY]
            self.last_error = None
        if should_play:
            return self.play(indices=list(range(len(blocks))))
        self.player.stop()
        self._broadcast()
        return self.get_state()

    def select_history(self, entry_id: str) -> dict[str, Any]:
        self._touch()
        with self._lock:
            found = next((h for h in self.history if h["id"] == entry_id), None)
            if found is None:
                self.last_error = "History item not found."
                return self.get_state()
            self.blocks = list(found["blocks"])
            self.active_title = found["title"]
            self.last_error = None
        self.player.stop()
        self._broadcast()
        return self.get_state()

    def play(self, indices: list[int] | None = None, start_index: int | None = None) -> dict[str, Any]:
        self._touch()
        with self._lock:
            if not self.blocks:
                self.last_error = "No blocks loaded."
                self._broadcast()
                return self.get_state()
            blocks = list(self.blocks)
            cfg = dict(self.cfg)
            backend = self.backends[cfg["backend"]]
            voice = str(cfg.get("voices", {}).get(backend.id, ""))
            speed = float(cfg.get("speed", 1.0))
            pause_sec = float(cfg.get("pause_sec", 0.18))
            self.last_error = None

        if indices is not None:
            target = [int(i) for i in indices]
        elif start_index is not None:
            target = list(range(max(0, int(start_index)), len(blocks)))
        else:
            target = list(range(len(blocks)))

        self.player.start(
            blocks,
            target,
            synth_fn=lambda txt: backend.synthesize(txt, voice=voice, speed=speed),
            pause_sec=pause_sec,
        )
        return self.get_state()

    def pause(self) -> dict[str, Any]:
        self.player.pause()
        return self.get_state()

    def resume(self) -> dict[str, Any]:
        target = self.player.get_resume_indices()
        return self.play(indices=target) if target else self.get_state()

    def stop(self) -> dict[str, Any]:
        self.player.stop()
        return self.get_state()

    def clear_blocks(self) -> dict[str, Any]:
        self._touch()
        self.player.stop()
        with self._lock:
            self.blocks = []
            self.active_title = ""
            self.last_error = None
        self._broadcast()
        return self.get_state()

    def request_shutdown(self) -> dict[str, Any]:
        with self._lock:
            self._shutting_down = True
        self.player.stop()
        for b in self.backends.values():
            b.unload()
        PID_PATH.unlink(missing_ok=True)
        if self._httpd is not None:
            threading.Thread(target=lambda: (time.sleep(0.2), self._httpd.shutdown()), daemon=True).start()
        return {
            "ok": True,
            "daemonOnline": False,
            "idleSecondsLeft": None,
            "config": dict(self.cfg),
            "backends": [b.status() for b in self.backends.values()],
            "blocks": list(self.blocks),
            "activeTitle": self.active_title,
            "history": [],
            "currentIndex": -1,
            "pausedIndex": -1,
            "isPlaying": False,
            "isPaused": False,
            "lastError": None,
        }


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
        n = int(self.headers.get("Content-Length", "0") or "0")
        return json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        assert DAEMON is not None
        if self.path in ("/state", "/health"):
            self._send_json(200, DAEMON.get_state())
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
                self.wfile.write(f"data: {json.dumps(DAEMON.get_state())}\n\n".encode("utf-8"))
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
                self._send_json(200, DAEMON.ingest(str(body.get("text", "")), str(body.get("title", "")), body.get("autoplay")))
            elif self.path == "/play":
                self._send_json(200, DAEMON.play(body.get("indices"), body.get("start_index")))
            elif self.path == "/pause":
                self._send_json(200, DAEMON.pause())
            elif self.path == "/resume":
                self._send_json(200, DAEMON.resume())
            elif self.path == "/stop":
                self._send_json(200, DAEMON.stop())
            elif self.path == "/clear":
                self._send_json(200, DAEMON.clear_blocks())
            elif self.path == "/config":
                self._send_json(200, DAEMON.update_config(body))
            elif self.path == "/history/select":
                self._send_json(200, DAEMON.select_history(str(body.get("id", ""))))
            elif self.path == "/backend":
                ok, st = DAEMON.backend_action(str(body.get("backend", "")), str(body.get("action", "")))
                st["ok"] = ok
                self._send_json(200 if ok else 500, st)
            elif self.path == "/shutdown":
                self._send_json(200, DAEMON.request_shutdown())
            else:
                self._send_json(404, {"ok": False, "error": "not found"})
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        print(f"[daemon] {format % args}", flush=True)


def main() -> None:
    global DAEMON
    cfg = load_config(CONFIG_PATH)
    port = int(cfg.get("port", 8765))
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    DAEMON = VoiceDaemon()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    DAEMON.attach_server(httpd)
    print(f"[daemon] ready on 127.0.0.1:{port} (backends={list(DAEMON.backends)}, active={DAEMON.cfg['backend']})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        DAEMON.stop()
    finally:
        PID_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
