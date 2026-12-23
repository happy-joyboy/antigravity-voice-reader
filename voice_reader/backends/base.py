"""Base contract for pluggable TTS backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np

from ..audio import SAMPLE_RATE


def declick(samples: np.ndarray, sr: int = SAMPLE_RATE, fade_ms: float = 10.0) -> np.ndarray:
    """Apply a short cosine fade-in/out to eliminate clicks at chunk boundaries."""
    out = np.asarray(samples, dtype=np.float32).reshape(-1)
    n = out.shape[0]
    fade_len = min(int(sr * fade_ms / 1000.0), n // 2)
    if fade_len > 1:
        t = np.linspace(0.0, np.pi, fade_len, dtype=np.float32)
        fade_in = 0.5 * (1.0 - np.cos(t))
        out = out.copy()
        out[:fade_len] *= fade_in
        out[-fade_len:] *= fade_in[::-1]
    return np.ascontiguousarray(out, dtype=np.float32)


def resample_linear(samples: np.ndarray, src_sr: int, dst_sr: int = SAMPLE_RATE) -> np.ndarray:
    """Lightweight linear resampler so every backend emits 24 kHz float32 PCM."""
    if src_sr == dst_sr or samples.size == 0:
        return np.ascontiguousarray(samples, dtype=np.float32)
    duration = samples.shape[0] / float(src_sr)
    dst_len = max(1, int(round(duration * dst_sr)))
    x_old = np.linspace(0.0, 1.0, samples.shape[0], dtype=np.float32)
    x_new = np.linspace(0.0, 1.0, dst_len, dtype=np.float32)
    return np.ascontiguousarray(np.interp(x_new, x_old, samples), dtype=np.float32)


class TTSBackend(ABC):
    """Implement this class in one file under voice_reader/backends/ to add a new TTS engine."""

    id: str
    name: str
    load_label: str = "Load"
    unload_label: str = "Unload"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the model files or engine binary exist on this machine."""

    @abstractmethod
    def is_loaded(self) -> bool:
        """Return True if currently loaded in memory / running."""

    @abstractmethod
    def load(self) -> tuple[bool, str | None]:
        """Load the model or start the external engine. Returns (ok, error_message)."""

    @abstractmethod
    def unload(self) -> None:
        """Free RAM or stop the external engine."""

    @abstractmethod
    def list_voices(self) -> list[dict[str, str]]:
        """Return voice dicts: {'id': str, 'label': str, 'group': str}."""

    @abstractmethod
    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        """Synthesize text into declicked 24 kHz mono float32 PCM."""

    def extra_settings(self) -> list[dict[str, Any]]:
        """Optional declarative settings schema rendered automatically by the UI.

        Supported field types: 'slider', 'select', 'chips', 'toggle', 'text'.
        Values persist under config['backend_options'][self.id].
        """
        return []

    def apply_options(self, options: dict[str, Any]) -> None:
        """Apply persisted or live options from config['backend_options'][self.id]."""

    def status(self) -> dict[str, Any]:
        loaded = self.is_loaded()
        voices = self.list_voices()
        return {
            "id": self.id,
            "name": self.name,
            "available": self.is_available(),
            "loaded": loaded,
            "loadLabel": self.load_label,
            "unloadLabel": self.unload_label,
            "voices": voices,
            "voiceCount": len(voices),
            "settings": self.extra_settings(),
        }
