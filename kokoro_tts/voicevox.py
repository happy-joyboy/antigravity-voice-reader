"""Lightweight stdlib HTTP client for a local standalone VOICEVOX Engine."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import numpy as np
import soundfile as sf

from .engine import SAMPLE_RATE, _declick

DEFAULT_VOICEVOX_URL = "http://127.0.0.1:50021"


def _resample_linear(samples: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or samples.size == 0:
        return np.ascontiguousarray(samples, dtype=np.float32)
    duration = samples.shape[0] / float(src_sr)
    dst_len = max(1, int(round(duration * dst_sr)))
    x_old = np.linspace(0.0, 1.0, samples.shape[0], dtype=np.float32)
    x_new = np.linspace(0.0, 1.0, dst_len, dtype=np.float32)
    return np.ascontiguousarray(np.interp(x_new, x_old, samples), dtype=np.float32)


class VoicevoxClient:
    """Thin client talking to VOICEVOX Engine's local HTTP API (default port 50021)."""

    def __init__(self, base_url: str = DEFAULT_VOICEVOX_URL, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._speakers_cache: list[dict[str, Any]] | None = None

    def is_online(self, timeout: float = 0.8) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/version", timeout=timeout) as resp:
                return resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def list_speakers(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        if self._speakers_cache is not None and not force_refresh:
            return list(self._speakers_cache)
        req = urllib.request.Request(f"{self.base_url}/speakers", method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        out: list[dict[str, Any]] = []
        for entry in raw:
            char_name = str(entry.get("name", "Speaker"))
            for style in entry.get("styles", []):
                sid = int(style.get("id", 0))
                sname = str(style.get("name", "Normal"))
                out.append(
                    {
                        "id": sid,
                        "character": char_name,
                        "style": sname,
                        "label": f"{char_name} ({sname})",
                    }
                )
        out.sort(key=lambda s: s["id"])
        self._speakers_cache = out
        return list(out)

    def synthesize(
        self,
        text: str,
        speaker_id: int = 3,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        """Synthesize text via VOICEVOX /audio_query -> /synthesis into 24 kHz float32 PCM."""
        q_params = urllib.parse.urlencode({"text": text, "speaker": int(speaker_id)})
        q_req = urllib.request.Request(f"{self.base_url}/audio_query?{q_params}", method="POST")
        with urllib.request.urlopen(q_req, timeout=self.timeout) as resp:
            query = json.loads(resp.read().decode("utf-8"))

        query["speedScale"] = max(0.5, min(2.0, float(speed)))
        query["outputSamplingRate"] = SAMPLE_RATE

        s_params = urllib.parse.urlencode({"speaker": int(speaker_id)})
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
        samples = _resample_linear(samples, int(sr), SAMPLE_RATE)
        return _declick(samples, SAMPLE_RATE), SAMPLE_RATE
