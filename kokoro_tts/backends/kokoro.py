"""Kokoro-82M ONNX backend with lazy load, 54 voices, blending, and 9-language routing."""

from __future__ import annotations

import gc
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np
from kokoro_onnx import Kokoro

from ..models import (
    KOKORO_VARIANTS,
    ensure_kokoro_models,
    installed_kokoro_variants,
    kokoro_model_path,
    normalize_variant,
)
from .base import TTSBackend, declick, resample_linear

_CJK_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")

VOICE_PRESETS: dict[str, str] = {
    "@warm": "af_heart:0.6+af_bella:0.4",
    "@narrator": "bm_george:0.7+am_michael:0.3",
    "@bright": "af_sky:0.5+af_nova:0.5",
    "@anime_en": "af_heart:0.55+jf_alpha:0.45",
}

_PREFIX_LANG: dict[str, str] = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "cmn",
}

_GROUP_LABELS: dict[str, str] = {
    "j": "Japanese",
    "a": "English (US)",
    "b": "English (UK)",
    "z": "Chinese",
    "e": "Spanish",
    "f": "French",
    "i": "Italian",
    "p": "Portuguese",
    "h": "Hindi",
}


def _format_label(vid: str) -> str:
    parts = vid.split("_")
    gender = "F" if parts[0].endswith("f") else "M" if parts[0].endswith("m") else ""
    name = " ".join(parts[1:]).title() or vid
    return f"{name} ({gender}) — {vid}" if gender else vid


class KokoroBackend(TTSBackend):
    id = "kokoro"
    name = "Kokoro-82M"
    load_label = "Load"
    unload_label = "Unload"

    def __init__(self, models_dir: Path, variant: str = "fp32", auto_download: bool = True) -> None:
        self.models_dir = models_dir
        self._variant = normalize_variant(variant)
        self._loaded_variant: str | None = None
        self.auto_download = auto_download
        self._lock = threading.Lock()
        self._kokoro: Kokoro | None = None
        self._voice_names: list[str] = self._read_voice_names()

    def set_variant(self, variant: str) -> None:
        v = normalize_variant(variant)
        with self._lock:
            if v != self._variant:
                self._variant = v
                if self._kokoro is not None and self._loaded_variant != v:
                    self._kokoro = None
                    self._loaded_variant = None
                    gc.collect()

    def _read_voice_names(self) -> list[str]:
        voices_bin = self.models_dir / "voices-v1.0.bin"
        if not voices_bin.exists():
            return []
        try:
            with np.load(str(voices_bin)) as data:
                return sorted(data.files)
        except Exception:
            return []

    def is_available(self) -> bool:
        model_path = kokoro_model_path(self.models_dir, self._variant)
        voices_path = self.models_dir / "voices-v1.0.bin"
        return (
            model_path.exists()
            and model_path.stat().st_size > 0
            and voices_path.exists()
            and voices_path.stat().st_size > 0
        )

    def is_loaded(self) -> bool:
        return self._kokoro is not None

    def load(self) -> tuple[bool, str | None]:
        with self._lock:
            if self._kokoro is not None and self._loaded_variant == self._variant:
                return True, None
            if self._kokoro is not None:
                self._kokoro = None
                self._loaded_variant = None
                gc.collect()
            try:
                onnx_path = kokoro_model_path(self.models_dir, self._variant)
                voices_path = self.models_dir / "voices-v1.0.bin"
                if not self.is_available():
                    if not self.auto_download:
                        return False, f"Kokoro {self._variant.upper()} model missing in {self.models_dir}"
                    onnx_path, voices_path = ensure_kokoro_models(self.models_dir, variant=self._variant)
                self._kokoro = Kokoro(str(onnx_path), str(voices_path))
                self._loaded_variant = self._variant
                self._voice_names = sorted(self._kokoro.get_voices())
                return True, None
            except Exception as exc:
                return False, str(exc)

    def unload(self) -> None:
        with self._lock:
            if self._kokoro is not None:
                self._kokoro = None
                self._loaded_variant = None
                gc.collect()

    def status(self) -> dict[str, Any]:
        st = super().status()
        installed = set(installed_kokoro_variants(self.models_dir))
        st.update(
            {
                "canDownload": self.auto_download,
                "variant": self._variant,
                "loadedVariant": self._loaded_variant,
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
            }
        )
        return st

    def list_voices(self) -> list[dict[str, str]]:
        out = [{"id": p, "label": p, "group": "Blend Presets"} for p in VOICE_PRESETS]
        names = self._voice_names or self._read_voice_names()
        for prefix in ("j", "a", "b", "z", "e", "f", "i", "p", "h"):
            group = _GROUP_LABELS[prefix]
            for vid in names:
                if vid.startswith(prefix):
                    out.append({"id": vid, "label": _format_label(vid), "group": group})
        used = {v["id"] for v in out}
        for vid in names:
            if vid not in used:
                out.append({"id": vid, "label": vid, "group": "Other"})
        return out

    def _resolve_style(self, kokoro: Kokoro, spec: str) -> tuple[str | np.ndarray, str]:
        expr = VOICE_PRESETS.get((spec or "af_bella").strip(), (spec or "af_bella").strip())
        if "+" not in expr and ":" not in expr:
            if expr not in self._voice_names:
                raise ValueError(f"Unknown Kokoro voice '{expr}'.")
            return expr, expr

        terms: list[tuple[str, float]] = []
        for raw in expr.split("+"):
            raw = raw.strip()
            if not raw:
                continue
            name, weight = (raw.split(":", 1)[0].strip(), float(raw.split(":", 1)[1])) if ":" in raw else (raw, 1.0)
            if name not in self._voice_names:
                raise ValueError(f"Unknown voice '{name}' in blend '{expr}'.")
            if weight <= 0:
                raise ValueError(f"Weight must be > 0 for '{name}'.")
            terms.append((name, weight))
        if not terms:
            raise ValueError(f"Empty blend '{spec}'.")

        total = sum(w for _, w in terms)
        blended: np.ndarray | None = None
        for name, w in terms:
            vec = np.asarray(kokoro.get_voice_style(name), dtype=np.float32) * (w / total)
            blended = vec if blended is None else blended + vec
        assert blended is not None
        primary = max(terms, key=lambda t: t[1])[0]
        return np.ascontiguousarray(blended, dtype=np.float32), primary

    def pick_lang(self, text: str, primary_voice: str, lang: str = "auto") -> str:
        ov = (lang or "auto").strip().lower()
        if ov and ov != "auto":
            return ov
        if _CJK_RE.search(text):
            return "cmn" if primary_voice.startswith("z") else "ja"
        mapped = _PREFIX_LANG.get(primary_voice[:1].lower(), "en-us")
        return "en-us" if mapped in ("ja", "cmn") else mapped

    def synthesize(self, text: str, voice: str = "af_bella", speed: float = 1.0, lang: str = "auto") -> np.ndarray:
        ok, err = self.load()
        if not ok or self._kokoro is None:
            raise RuntimeError(err or "Failed to load Kokoro-82M.")
        with self._lock:
            style, primary = self._resolve_style(self._kokoro, voice)
            chosen_lang = self.pick_lang(text, primary, lang)
            try:
                samples, sr = self._kokoro.create(text, voice=style, speed=float(speed), lang=chosen_lang)
            except Exception:
                if chosen_lang == "en-us":
                    raise
                samples, sr = self._kokoro.create(text, voice=style, speed=float(speed), lang="en-us")
        return declick(resample_linear(samples, int(sr)))
