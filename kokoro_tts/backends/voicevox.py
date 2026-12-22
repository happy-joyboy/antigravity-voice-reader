"""Optional VOICEVOX Engine backend (talks to local HTTP API on 127.0.0.1:50021)."""

from __future__ import annotations

import io
import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

from ..audio import SAMPLE_RATE
from ..platform_utils import IS_WINDOWS, detached_popen_kwargs, find_voicevox_bin, get_runtime_dir, terminate_pid
from .base import TTSBackend, declick, resample_linear


class VoicevoxBackend(TTSBackend):
    id = "voicevox"
    name = "VOICEVOX"
    load_label = "Start"
    unload_label = "Stop"

    def __init__(self, app_dir: Path, base_url: str = "http://127.0.0.1:50021", timeout: float = 15.0) -> None:
        self.app_dir = app_dir
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._pid_path = get_runtime_dir() / "voicevox.pid"
        self._log_path = get_runtime_dir() / "voicevox-engine.log"
        self._voices_cache: list[dict[str, str]] = []

    def is_available(self) -> bool:
        return self.is_loaded() or find_voicevox_bin(self.app_dir) is not None

    def is_loaded(self, timeout: float = 0.4) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/version", timeout=timeout) as resp:
                return resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def load(self, wait_seconds: float = 12.0) -> tuple[bool, str | None]:
        if self.is_loaded():
            self.list_voices(force_refresh=True)
            return True, None
        exe = find_voicevox_bin(self.app_dir)
        if exe is None:
            return False, "VOICEVOX binary not found (set VOICEVOX_BIN or place in voicevox_engine/)."
        try:
            with self._log_path.open("a", encoding="utf-8") as logf:
                proc = subprocess.Popen(
                    [str(exe), "--host", "127.0.0.1", "--port", "50021"],
                    cwd=str(exe.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=logf,
                    stderr=logf,
                    **detached_popen_kwargs(),
                )
            self._pid_path.write_text(str(proc.pid), encoding="utf-8")
        except Exception as exc:
            return False, str(exc)

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if self.is_loaded():
                self.list_voices(force_refresh=True)
                return True, None
            time.sleep(0.4)
        return False, "VOICEVOX is still starting — try again in a few seconds."

    def unload(self) -> None:
        if self._pid_path.exists():
            try:
                terminate_pid(int(self._pid_path.read_text(encoding="utf-8").strip()))
            except Exception:
                pass
            self._pid_path.unlink(missing_ok=True)
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/IM", "run.exe", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            for pattern in ("agy-voicevox/engine/.*/run", "voicevox_engine/.*/run"):
                subprocess.run(["pkill", "-TERM", "-f", pattern], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if not self.is_loaded(timeout=0.3):
                break
            time.sleep(0.2)
        if not self.is_loaded(timeout=0.3):
            self._voices_cache = []

    def list_voices(self, force_refresh: bool = False) -> list[dict[str, str]]:
        if self._voices_cache and not force_refresh:
            return list(self._voices_cache)
        if not self.is_loaded():
            return []
        try:
            with urllib.request.urlopen(f"{self.base_url}/speakers", timeout=self.timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []
        out: list[dict[str, str]] = []
        for entry in raw:
            char_name = str(entry.get("name", "Speaker"))
            for style in entry.get("styles", []):
                sid = int(style.get("id", 0))
                sname = str(style.get("name", "Normal"))
                out.append({"id": str(sid), "label": f"{char_name} — {sname}", "group": char_name})
        out.sort(key=lambda s: int(s["id"]))
        self._voices_cache = out
        return list(out)

    def synthesize(self, text: str, voice: str = "3", speed: float = 1.0) -> np.ndarray:
        if not self.is_loaded():
            raise RuntimeError("VOICEVOX is offline — click Start in Settings.")
        speaker_id = int(voice)
        q_params = urllib.parse.urlencode({"text": text, "speaker": speaker_id})
        q_req = urllib.request.Request(f"{self.base_url}/audio_query?{q_params}", method="POST")
        with urllib.request.urlopen(q_req, timeout=self.timeout) as resp:
            query = json.loads(resp.read().decode("utf-8"))
        query["speedScale"] = max(0.5, min(2.0, float(speed)))
        query["outputSamplingRate"] = SAMPLE_RATE

        s_params = urllib.parse.urlencode({"speaker": speaker_id})
        s_req = urllib.request.Request(
            f"{self.base_url}/synthesis?{s_params}",
            data=json.dumps(query).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(s_req, timeout=max(self.timeout, 30.0)) as resp:
            wav_bytes = resp.read()
        samples, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        return declick(resample_linear(samples, int(sr), SAMPLE_RATE))
