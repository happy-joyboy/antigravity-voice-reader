import numpy as np
import soundfile as sf
from pathlib import Path

from kokoro_tts.backends.base import TTSBackend
from kokoro_tts.config import apply_config_patch, migrate_config
from kokoro_tts.player import save_blocks_wav


class DummyBackend(TTSBackend):
    id = "dummy"
    name = "Dummy TTS"

    def __init__(self) -> None:
        self._loaded = False

    def is_available(self) -> bool:
        return True

    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> tuple[bool, str | None]:
        self._loaded = True
        return True, None

    def unload(self) -> None:
        self._loaded = False

    def list_voices(self) -> list[dict[str, str]]:
        return [{"id": "d1", "label": "Dummy One", "group": "Test"}]

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        return np.zeros(2400, dtype=np.float32)


def test_config_migration_and_patch():
    legacy = {"engine": "voicevox", "kokoro_voice": "af_heart", "voicevox_speaker": 7, "speed": 1.2}
    cfg = migrate_config(legacy)
    assert cfg["backend"] == "voicevox"
    assert cfg["voices"]["kokoro"] == "af_heart"
    assert cfg["voices"]["voicevox"] == "7"
    assert cfg["speed"] == 1.2

    updated = apply_config_patch(cfg, {"backend": "kokoro", "voice": "bm_george"}, valid_backends={"kokoro", "voicevox"})
    assert updated["backend"] == "kokoro"
    assert updated["voices"]["kokoro"] == "bm_george"
    assert updated["voices"]["voicevox"] == "7"


def test_dummy_backend_contract_and_wav_export(tmp_path: Path):
    bk = DummyBackend()
    assert not bk.is_loaded()
    assert bk.load() == (True, None)
    assert bk.is_loaded()
    st = bk.status()
    assert st["id"] == "dummy" and st["voiceCount"] == 1

    out = save_blocks_wav(["one", "two"], tmp_path / "out.wav", lambda t: bk.synthesize(t, "d1"), pause_sec=0.1)
    info = sf.info(str(out))
    assert info.samplerate == 24000
    assert info.duration > 0.25
    bk.unload()
    assert not bk.is_loaded()
