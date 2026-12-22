"""Kokoro-82M standalone engine with voice blending, language routing, and cross-platform streaming."""

from __future__ import annotations

import queue
import re
import threading
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

from .audio import SAMPLE_RATE, AudioStream, open_audio_stream
from .models import ensure_kokoro_models
from .platform_utils import get_app_dir

_CJK_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")

VOICE_PRESETS: dict[str, str] = {
    "@anime_en": "af_heart:0.55+jf_alpha:0.45",
    "@warm": "af_heart:0.6+af_bella:0.4",
    "@narrator": "bm_george:0.7+am_michael:0.3",
    "@bright": "af_sky:0.5+af_nova:0.5",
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

LANGUAGE_LABELS: dict[str, str] = {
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


def _declick(samples: np.ndarray, sr: int = SAMPLE_RATE, fade_ms: float = 10.0) -> np.ndarray:
    """Apply a short cosine fade-in/out to eliminate clicks at chunk boundaries."""
    out = np.asarray(samples, dtype=np.float32).reshape(-1)
    n = out.shape[0]
    fade_len = min(int(sr * fade_ms / 1000.0), n // 2)
    if fade_len > 1:
        t = np.linspace(0.0, np.pi, fade_len, dtype=np.float32)
        fade_in = 0.5 * (1.0 - np.cos(t))
        fade_out = fade_in[::-1]
        out = out.copy()
        out[:fade_len] *= fade_in
        out[-fade_len:] *= fade_out
    return np.ascontiguousarray(out, dtype=np.float32)


class KokoroEngine:
    """Clean, thread-safe Kokoro-82M wrapper with voice blending and gapless PCM streaming."""

    def __init__(self, models_dir: str | Path | None = None, auto_download: bool = True) -> None:
        if models_dir is None:
            models_dir = get_app_dir() / "models"
        self.models_dir = Path(models_dir)
        onnx_path = self.models_dir / "kokoro-v1.0.onnx"
        voices_path = self.models_dir / "voices-v1.0.bin"
        if not onnx_path.exists() or not voices_path.exists():
            if auto_download:
                onnx_path, voices_path = ensure_kokoro_models(self.models_dir)
            else:
                raise FileNotFoundError(
                    f"Kokoro model files not found in {self.models_dir}. Run 'say --download-models'."
                )
        self._kokoro = Kokoro(str(onnx_path), str(voices_path))
        self._voices: list[str] = sorted(self._kokoro.get_voices())
        self._voice_set = set(self._voices)
        self._synth_lock = threading.Lock()
        self._player_lock = threading.Lock()
        self._stream: AudioStream | None = None
        self._stop_event = threading.Event()

    def list_voices(self) -> list[str]:
        return list(self._voices)

    def grouped_voices(self) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}
        order = ["j", "a", "b", "z", "e", "f", "i", "p", "h"]
        for p in order:
            label = LANGUAGE_LABELS[p]
            members = [v for v in self._voices if v.startswith(p)]
            if members:
                groups[label] = members
        used = {v for lst in groups.values() for v in lst}
        rest = [v for v in self._voices if v not in used]
        if rest:
            groups["Other"] = rest
        return groups

    def resolve_voice_spec(self, spec: str) -> str:
        s = (spec or "af_heart").strip()
        return VOICE_PRESETS.get(s, s)

    def resolve_voice_style(self, spec: str) -> tuple[str | np.ndarray, str]:
        """Resolve a voice name, @preset, or weighted blend 'a:0.6+b:0.4'."""
        expr = self.resolve_voice_spec(spec)
        if "+" not in expr and ":" not in expr:
            if expr not in self._voice_set:
                raise ValueError(f"Unknown voice '{expr}'. Run with --list to see all {len(self._voices)} voices.")
            return expr, expr

        terms: list[tuple[str, float]] = []
        for raw in expr.split("+"):
            raw = raw.strip()
            if not raw:
                continue
            if ":" in raw:
                name, weight_s = raw.split(":", 1)
                name = name.strip()
                weight = float(weight_s.strip())
            else:
                name, weight = raw, 1.0
            if name not in self._voice_set:
                raise ValueError(f"Unknown voice '{name}' in blend '{expr}'.")
            if weight <= 0:
                raise ValueError(f"Weight must be > 0 for voice '{name}'.")
            terms.append((name, weight))

        if not terms:
            raise ValueError(f"Empty voice blend specification: '{spec}'.")

        total_w = sum(w for _, w in terms)
        blended: np.ndarray | None = None
        for name, w in terms:
            vec = np.asarray(self._kokoro.get_voice_style(name), dtype=np.float32) * (w / total_w)
            blended = vec if blended is None else (blended + vec)
        assert blended is not None
        primary_name = max(terms, key=lambda t: t[1])[0]
        return np.ascontiguousarray(blended, dtype=np.float32), primary_name

    def pick_lang(self, text: str, primary_voice: str, lang_override: str = "auto") -> str:
        ov = (lang_override or "auto").strip().lower()
        if ov and ov != "auto":
            return ov
        if _CJK_RE.search(text):
            return "cmn" if primary_voice.startswith("z") else "ja"
        prefix = primary_voice[:1].lower()
        mapped = _PREFIX_LANG.get(prefix, "en-us")
        if mapped in ("ja", "cmn") and not _CJK_RE.search(text):
            return "en-us"
        return mapped

    def synthesize(
        self,
        text: str,
        voice: str = "af_heart",
        speed: float = 1.0,
        lang: str = "auto",
    ) -> tuple[np.ndarray, int]:
        """Synthesize a single block into declicked float32 PCM."""
        style, primary_name = self.resolve_voice_style(voice)
        chosen_lang = self.pick_lang(text, primary_name, lang)
        with self._synth_lock:
            try:
                samples, sr = self._kokoro.create(
                    text,
                    voice=style,
                    speed=float(speed),
                    lang=chosen_lang,
                )
            except Exception:
                if chosen_lang != "en-us":
                    samples, sr = self._kokoro.create(
                        text,
                        voice=style,
                        speed=float(speed),
                        lang="en-us",
                    )
                else:
                    raise
        return _declick(samples, sr), int(sr)

    def stop(self) -> None:
        """Immediately stop any active playback stream."""
        self._stop_event.set()
        with self._player_lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            stream.abort()

    def play_blocks(
        self,
        blocks: list[str],
        voice: str = "af_heart",
        speed: float = 1.0,
        lang: str = "auto",
        pause_sec: float = 0.18,
        on_block: Callable[[int, int, str], None] | None = None,
    ) -> None:
        """Stream blocks gaplessly through a single cross-platform PCM stream."""
        clean_blocks = [b.strip() for b in blocks if b.strip()]
        if not clean_blocks:
            return

        self.stop()
        self._stop_event.clear()

        audio_q: queue.Queue[tuple[int, np.ndarray | None, Exception | None] | None] = queue.Queue(maxsize=1)

        def producer() -> None:
            try:
                for idx, txt in enumerate(clean_blocks):
                    if self._stop_event.is_set():
                        break
                    try:
                        pcm, _ = self.synthesize(txt, voice=voice, speed=speed, lang=lang)
                    except Exception as exc:
                        audio_q.put((idx, None, exc))
                        return
                    while not self._stop_event.is_set():
                        try:
                            audio_q.put((idx, pcm, None), timeout=0.05)
                            break
                        except queue.Full:
                            continue
            finally:
                while not self._stop_event.is_set():
                    try:
                        audio_q.put(None, timeout=0.05)
                        break
                    except queue.Full:
                        continue

        prod_thread = threading.Thread(target=producer, daemon=True)
        prod_thread.start()

        stream = open_audio_stream(SAMPLE_RATE)
        with self._player_lock:
            if self._stop_event.is_set():
                stream.abort()
                return
            self._stream = stream

        silence = np.zeros(int(SAMPLE_RATE * max(0.0, pause_sec)), dtype=np.float32)
        first = True
        try:
            while not self._stop_event.is_set():
                try:
                    item = audio_q.get(timeout=0.05)
                except queue.Empty:
                    if not prod_thread.is_alive():
                        break
                    continue
                if item is None:
                    break
                idx, pcm, err = item
                if err is not None:
                    raise err
                if pcm is None or self._stop_event.is_set():
                    break
                if on_block is not None:
                    on_block(idx + 1, len(clean_blocks), clean_blocks[idx])
                if not first and silence.size > 0:
                    stream.write_pcm(silence)
                first = False
                slice_len = SAMPLE_RATE // 10
                for off in range(0, pcm.shape[0], slice_len):
                    if self._stop_event.is_set():
                        break
                    stream.write_pcm(pcm[off : off + slice_len])
            if not self._stop_event.is_set():
                stream.finish()
            else:
                stream.abort()
        finally:
            self._stop_event.set()
            with self._player_lock:
                if self._stream is stream:
                    self._stream = None
            stream.abort()
            prod_thread.join(timeout=1.0)

    def save_wav(
        self,
        blocks: list[str],
        out_path: str | Path,
        voice: str = "af_heart",
        speed: float = 1.0,
        lang: str = "auto",
        pause_sec: float = 0.22,
    ) -> Path:
        """Synthesize blocks into a single clean WAV file."""
        clean_blocks = [b.strip() for b in blocks if b.strip()]
        if not clean_blocks:
            raise ValueError("No speakable text after cleaning.")
        silence = np.zeros(int(SAMPLE_RATE * max(0.0, pause_sec)), dtype=np.float32)
        pieces: list[np.ndarray] = []
        for idx, txt in enumerate(clean_blocks):
            pcm, _ = self.synthesize(txt, voice=voice, speed=speed, lang=lang)
            if idx > 0 and silence.size > 0:
                pieces.append(silence)
            pieces.append(pcm)
        merged = np.concatenate(pieces)
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(target), merged, SAMPLE_RATE)
        return target
