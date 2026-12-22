"""Shared gapless BlockPlayer used by both the CLI and daemon."""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from .audio import SAMPLE_RATE, AudioStream, open_audio_stream
from .cleaner import split_micro_chunks

SynthFn = Callable[[str], np.ndarray]
NotifyFn = Callable[[], None]


class BlockPlayer:
    """Thread-safe 1-chunk lookahead player with real pause/resume and WAV export."""

    def __init__(self, on_change: NotifyFn | None = None) -> None:
        self._lock = threading.RLock()
        self._on_change = on_change
        self._generation = 0
        self._stop_event = threading.Event()
        self._stream: AudioStream | None = None
        self._thread: threading.Thread | None = None

        self.current_index: int = -1
        self.paused_index: int = -1
        self.remaining_indices: list[int] = []
        self.is_playing: bool = False
        self.is_paused: bool = False
        self.last_error: str | None = None

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def _abort_stream_locked(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            stream.abort()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "currentIndex": self.current_index,
                "pausedIndex": self.paused_index,
                "isPlaying": self.is_playing,
                "isPaused": self.is_paused,
                "lastError": self.last_error,
            }

    def start(
        self,
        blocks: list[str],
        indices: list[int],
        synth_fn: SynthFn,
        pause_sec: float = 0.18,
        on_block: Callable[[int, int, str], None] | None = None,
    ) -> None:
        valid = [int(i) for i in indices if 0 <= int(i) < len(blocks)]
        if not valid:
            with self._lock:
                self.last_error = "No valid blocks selected."
            self._notify()
            return

        with self._lock:
            self._generation += 1
            gen = self._generation
            self._stop_event.set()
            self._abort_stream_locked()
            stop_ev = threading.Event()
            self._stop_event = stop_ev

            self.remaining_indices = list(valid)
            self.current_index = valid[0]
            self.paused_index = -1
            self.is_paused = False
            self.is_playing = True
            self.last_error = None

            t = threading.Thread(
                target=self._run,
                args=(gen, stop_ev, list(blocks), valid, synth_fn, pause_sec, on_block),
                daemon=True,
            )
            self._thread = t
            t.start()
        self._notify()

    def wait(self) -> None:
        with self._lock:
            t = self._thread
        if t is not None:
            t.join()

    def pause(self) -> None:
        with self._lock:
            if not self.is_playing:
                return
            cur = self.current_index if self.current_index >= 0 else 0
            if cur in self.remaining_indices:
                self.remaining_indices = self.remaining_indices[self.remaining_indices.index(cur) :]
            self.paused_index = cur
            self.is_paused = True
            self.is_playing = False
            self._generation += 1
            self._stop_event.set()
            self._abort_stream_locked()
        self._notify()

    def get_resume_indices(self) -> list[int]:
        with self._lock:
            return list(self.remaining_indices) if self.is_paused else []

    def stop(self, clear_pause: bool = True) -> None:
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
        self._notify()

    def _run(
        self,
        gen: int,
        stop_ev: threading.Event,
        blocks: list[str],
        indices: list[int],
        synth_fn: SynthFn,
        pause_sec: float,
        on_block: Callable[[int, int, str], None] | None,
    ) -> None:
        # (block_idx, is_block_start, pcm, error)
        audio_q: queue.Queue[tuple[int, bool, np.ndarray | None, Exception | None] | None] = queue.Queue(maxsize=2)

        def producer() -> None:
            try:
                for b_idx in indices:
                    if stop_ev.is_set():
                        break
                    micro = split_micro_chunks(blocks[b_idx])
                    for m_idx, chunk in enumerate(micro):
                        if stop_ev.is_set():
                            break
                        try:
                            pcm = synth_fn(chunk)
                        except Exception as exc:
                            audio_q.put((b_idx, m_idx == 0, None, exc))
                            return
                        while not stop_ev.is_set():
                            try:
                                audio_q.put((b_idx, m_idx == 0, pcm, None), timeout=0.05)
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
            self._notify()
            return

        with self._lock:
            if gen != self._generation or stop_ev.is_set():
                stream.abort()
                return
            self._stream = stream

        block_silence = np.zeros(int(SAMPLE_RATE * max(0.0, pause_sec)), dtype=np.float32)
        micro_silence = np.zeros(int(SAMPLE_RATE * 0.05), dtype=np.float32)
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
                b_idx, is_block_start, pcm, err = item
                if err is not None:
                    err_msg = f"Synthesis error: {err}"
                    break
                if pcm is None or stop_ev.is_set():
                    break
                if is_block_start:
                    with self._lock:
                        if gen != self._generation or stop_ev.is_set():
                            break
                        self.current_index = b_idx
                        if b_idx in self.remaining_indices:
                            self.remaining_indices = self.remaining_indices[self.remaining_indices.index(b_idx) :]
                    self._notify()
                    if on_block is not None:
                        on_block(indices.index(b_idx) + 1, len(indices), blocks[b_idx])
                if not first:
                    sil = block_silence if is_block_start else micro_silence
                    if sil.size > 0:
                        stream.write_pcm(sil)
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
                    if not self.is_paused:
                        self.current_index = -1
                        self.remaining_indices = []
                    if err_msg:
                        self.last_error = err_msg
            prod.join(timeout=1.0)
            self._notify()


def save_blocks_wav(blocks: list[str], out_path: str | Path, synth_fn: SynthFn, pause_sec: float = 0.22) -> Path:
    """Synthesize blocks into a single clean 24 kHz WAV file."""
    clean = [b.strip() for b in blocks if b.strip()]
    if not clean:
        raise ValueError("No speakable text after cleaning.")
    silence = np.zeros(int(SAMPLE_RATE * max(0.0, pause_sec)), dtype=np.float32)
    pieces: list[np.ndarray] = []
    for idx, txt in enumerate(clean):
        if idx > 0 and silence.size > 0:
            pieces.append(silence)
        pieces.append(synth_fn(txt))
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(target), np.concatenate(pieces), SAMPLE_RATE)
    return target
