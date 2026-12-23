"""Pluggable TTS backend registry. Add a new engine in one file and register it here."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import TTSBackend
from .kokoro import KokoroBackend
from .supertonic import SupertonicBackend
from .voicevox import VoicevoxBackend


def create_backends(app_dir: Path, cfg: dict[str, Any]) -> dict[str, TTSBackend]:
    """Instantiate all registered TTS backends."""
    vv_url = str(cfg.get("voicevox_url", "http://127.0.0.1:50021"))
    return {
        "kokoro": KokoroBackend(app_dir / "models", variant=str(cfg.get("kokoro_variant", "fp32"))),
        "supertonic": SupertonicBackend(
            app_dir,
            steps=int(cfg.get("supertonic_steps", 8)),
            lang=str(cfg.get("supertonic_lang", "auto")),
        ),
        "voicevox": VoicevoxBackend(app_dir, base_url=vv_url),
    }


__all__ = ["TTSBackend", "KokoroBackend", "SupertonicBackend", "VoicevoxBackend", "create_backends"]
