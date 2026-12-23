"""Supertonic 3 ONNX backend (31 languages incl. Arabic, zero PyTorch, on-demand download)."""

from __future__ import annotations

import gc
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np

from .base import TTSBackend, declick, resample_linear

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_KANA_RE = re.compile(r"[\u3040-\u30FF]")
_HANGUL_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_GREEK_RE = re.compile(r"[\u0370-\u03FF]")

_BUILTIN_VOICES: tuple[tuple[str, str, str], ...] = (
    ("F1", "Female 1 — F1", "Built-in (Female)"),
    ("F2", "Female 2 — F2", "Built-in (Female)"),
    ("F3", "Female 3 — F3", "Built-in (Female)"),
    ("F4", "Female 4 — F4", "Built-in (Female)"),
    ("F5", "Female 5 — F5", "Built-in (Female)"),
    ("M1", "Male 1 — M1", "Built-in (Male)"),
    ("M2", "Male 2 — M2", "Built-in (Male)"),
    ("M3", "Male 3 — M3", "Built-in (Male)"),
    ("M4", "Male 4 — M4", "Built-in (Male)"),
    ("M5", "Male 5 — M5", "Built-in (Male)"),
)
_BUILTIN_IDS = {vid for vid, _, _ in _BUILTIN_VOICES}
_REQUIRED_ONNX = (
    "duration_predictor.onnx",
    "text_encoder.onnx",
    "vector_estimator.onnx",
    "vocoder.onnx",
)

SUPERTONIC_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("auto", "Auto-detect (script)"),
    ("en", "English — en"),
    ("ar", "Arabic — ar"),
    ("ja", "Japanese — ja"),
    ("ko", "Korean — ko"),
    ("fr", "French — fr"),
    ("es", "Spanish — es"),
    ("de", "German — de"),
    ("it", "Italian — it"),
    ("pt", "Portuguese — pt"),
    ("nl", "Dutch — nl"),
    ("pl", "Polish — pl"),
    ("tr", "Turkish — tr"),
    ("ru", "Russian — ru"),
    ("uk", "Ukrainian — uk"),
    ("hi", "Hindi — hi"),
    ("vi", "Vietnamese — vi"),
    ("id", "Indonesian — id"),
    ("sv", "Swedish — sv"),
    ("da", "Danish — da"),
    ("fi", "Finnish — fi"),
    ("cs", "Czech — cs"),
    ("sk", "Slovak — sk"),
    ("ro", "Romanian — ro"),
    ("hu", "Hungarian — hu"),
    ("bg", "Bulgarian — bg"),
    ("hr", "Croatian — hr"),
    ("sl", "Slovenian — sl"),
    ("el", "Greek — el"),
    ("et", "Estonian — et"),
    ("lt", "Lithuanian — lt"),
    ("lv", "Latvian — lv"),
    ("na", "Language-agnostic — na"),
)
VALID_SUPERTONIC_LANGS = {code for code, _ in SUPERTONIC_LANGUAGES}


def default_supertonic_cache_dir() -> Path:
    return Path.home() / ".cache" / "supertonic3"


class SupertonicBackend(TTSBackend):
    """Lightweight 99M-param multilingual ONNX TTS (31 languages, 44.1 kHz -> 24 kHz)."""

    id = "supertonic"
    name = "Supertonic 3"
    load_label = "Load"
    unload_label = "Unload"

    def __init__(
        self,
        app_dir: Path | None = None,
        cache_dir: Path | None = None,
        auto_download: bool = True,
        steps: int = 8,
        lang: str = "auto",
    ) -> None:
        self.app_dir = app_dir
        self.cache_dir = cache_dir if cache_dir is not None else default_supertonic_cache_dir()
        self.auto_download = auto_download
        self._steps = max(1, min(32, int(steps)))
        norm_lang = (lang or "auto").strip().lower()
        self._lang = norm_lang if norm_lang in VALID_SUPERTONIC_LANGS else "auto"
        self._lock = threading.Lock()
        self._tts: Any = None
        self._style_cache: dict[str, Any] = {}

    def set_params(self, steps: int | None = None, lang: str | None = None) -> None:
        with self._lock:
            if steps is not None:
                self._steps = max(1, min(32, int(steps)))
            if lang is not None:
                norm_lang = lang.strip().lower()
                if norm_lang in VALID_SUPERTONIC_LANGS:
                    self._lang = norm_lang

    def is_available(self) -> bool:
        onnx_dir = self.cache_dir / "onnx"
        if not onnx_dir.is_dir():
            return False
        return all((onnx_dir / name).exists() and (onnx_dir / name).stat().st_size > 0 for name in _REQUIRED_ONNX)

    def is_loaded(self) -> bool:
        return self._tts is not None

    def load(self) -> tuple[bool, str | None]:
        with self._lock:
            if self._tts is not None:
                return True, None
            if not self.is_available() and not self.auto_download:
                return False, f"Supertonic 3 model missing in {self.cache_dir}"
            try:
                from supertonic import TTS

                self._tts = TTS(
                    model="supertonic-3",
                    model_dir=self.cache_dir if self.cache_dir != default_supertonic_cache_dir() else None,
                    auto_download=self.auto_download,
                )
                self._style_cache.clear()
                return True, None
            except Exception as exc:
                return False, str(exc)

    def unload(self) -> None:
        with self._lock:
            if self._tts is not None:
                self._tts = None
                self._style_cache.clear()
                gc.collect()

    def _custom_style_dirs(self) -> list[Path]:
        dirs = [self.cache_dir / "voice_styles"]
        if self.app_dir is not None:
            dirs.append(self.app_dir / "models" / "supertonic_voices")
        return dirs

    def list_voices(self) -> list[dict[str, str]]:
        out = [{"id": vid, "label": label, "group": grp} for vid, label, grp in _BUILTIN_VOICES]
        seen = set(_BUILTIN_IDS)
        for d in self._custom_style_dirs():
            if not d.is_dir():
                continue
            for fp in sorted(d.glob("*.json")):
                stem = fp.stem
                if stem in seen:
                    continue
                seen.add(stem)
                out.append({"id": str(fp), "label": stem.replace("_", " ").title(), "group": "Custom Voices"})
        return out

    def pick_lang(self, text: str, override: str | None = None) -> str:
        ov = (override if override is not None else self._lang).strip().lower()
        if ov and ov != "auto" and ov in VALID_SUPERTONIC_LANGS:
            return ov
        if _ARABIC_RE.search(text):
            return "ar"
        if _KANA_RE.search(text):
            return "ja"
        if _HANGUL_RE.search(text):
            return "ko"
        if _CYRILLIC_RE.search(text):
            return "ru"
        if _DEVANAGARI_RE.search(text):
            return "hi"
        if _GREEK_RE.search(text):
            return "el"
        return "en"

    def _get_style(self, tts: Any, voice: str) -> Any:
        key = (voice or "F1").strip() or "F1"
        if key in self._style_cache:
            return self._style_cache[key]
        if key in _BUILTIN_IDS:
            style = tts.get_voice_style(voice_name=key)
        else:
            p = Path(key).expanduser()
            if p.is_file():
                style = tts.get_voice_style_from_path(p)
            else:
                style = tts.get_voice_style(voice_name="F1")
        self._style_cache[key] = style
        return style

    def synthesize(self, text: str, voice: str = "F1", speed: float = 1.0) -> np.ndarray:
        ok, err = self.load()
        if not ok or self._tts is None:
            raise RuntimeError(err or "Failed to load Supertonic 3.")
        with self._lock:
            style = self._get_style(self._tts, voice)
            lang = self.pick_lang(text)
            clamped_speed = max(0.7, min(2.0, float(speed)))
            wav, _ = self._tts.synthesize(
                text=text,
                voice_style=style,
                total_steps=self._steps,
                speed=clamped_speed,
                lang=lang,
            )
            src_sr = int(getattr(self._tts, "sample_rate", 44100))
        pcm = np.asarray(wav, dtype=np.float32).reshape(-1)
        return declick(resample_linear(pcm, src_sr))

    def status(self) -> dict[str, Any]:
        st = super().status()
        st["canDownload"] = self.auto_download
        st["steps"] = self._steps
        st["lang"] = self._lang
        st["languages"] = [{"id": code, "label": label} for code, label in SUPERTONIC_LANGUAGES]
        return st
