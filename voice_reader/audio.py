"""Cross-platform gapless raw PCM audio streaming (PipeWire/Pulse/ALSA on Linux, sounddevice elsewhere)."""

from __future__ import annotations

import shutil
import subprocess
from typing import Protocol

import numpy as np

from .platform_utils import IS_WINDOWS

SAMPLE_RATE = 24000


class AudioStream(Protocol):
    def write_pcm(self, pcm: np.ndarray) -> None: ...
    def finish(self) -> None: ...
    def abort(self) -> None: ...


def linux_stream_command(sample_rate: int = SAMPLE_RATE) -> list[str] | None:
    if shutil.which("pw-cat"):
        return [
            "pw-cat",
            "--playback",
            "--raw",
            "--latency",
            "30ms",
            "--rate",
            str(sample_rate),
            "--channels",
            "1",
            "--format",
            "f32",
            "-",
        ]
    if shutil.which("pacat"):
        return [
            "pacat",
            "--playback",
            "--raw",
            f"--rate={sample_rate}",
            "--channels=1",
            "--format=float32le",
        ]
    if shutil.which("aplay"):
        return [
            "aplay",
            "-q",
            "-t",
            "raw",
            "-f",
            "FLOAT_LE",
            "-r",
            str(sample_rate),
            "-c",
            "1",
        ]
    return None


class _SubprocessStream:
    def __init__(self, cmd: list[str]) -> None:
        self.cmd = cmd
        self._aborted = False
        self._closed = False
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    def write_pcm(self, pcm: np.ndarray) -> None:
        if self._aborted or self._closed or self.proc.stdin is None:
            return
        arr = np.ascontiguousarray(pcm, dtype=np.float32)
        self.proc.stdin.write(arr.tobytes())
        self.proc.stdin.flush()

    def finish(self) -> None:
        if self._closed or self._aborted:
            return
        self._closed = True
        if self.proc.stdin and not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
        stderr_out = self.proc.stderr.read() if self.proc.stderr else b""
        rc = self.proc.wait(timeout=30)
        if rc != 0:
            detail = stderr_out.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Audio player ({self.cmd[0]}) exited {rc}: {detail or 'no stderr'}")

    def abort(self) -> None:
        if self._aborted:
            return
        self._aborted = True
        if self.proc.stdin and not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=0.5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


class _SoundDeviceStream:
    def __init__(self, sample_rate: int = SAMPLE_RATE) -> None:
        import sounddevice as sd

        self._closed = False
        self._stream = sd.OutputStream(samplerate=sample_rate, channels=1, dtype="float32")
        self._stream.start()

    def write_pcm(self, pcm: np.ndarray) -> None:
        if self._closed:
            return
        arr = np.ascontiguousarray(pcm, dtype=np.float32).reshape(-1, 1)
        self._stream.write(arr)

    def finish(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stream.stop()
        finally:
            self._stream.close()

    def abort(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stream.abort()
        finally:
            self._stream.close()


def open_audio_stream(sample_rate: int = SAMPLE_RATE) -> AudioStream:
    """Open the best persistent float32 mono PCM stream for the current OS."""
    if not IS_WINDOWS:
        cmd = linux_stream_command(sample_rate)
        if cmd is not None:
            return _SubprocessStream(cmd)
    try:
        return _SoundDeviceStream(sample_rate)
    except ImportError as exc:
        raise RuntimeError(
            "No audio backend available. Install PipeWire/PulseAudio (Linux) or 'pip install sounddevice' (Windows/macOS)."
        ) from exc
