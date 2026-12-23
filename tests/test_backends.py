import numpy as np
import soundfile as sf
from pathlib import Path

from voice_reader.backends.base import TTSBackend
from voice_reader.backends.kokoro import KokoroBackend
from voice_reader.backends.supertonic import SupertonicBackend
from voice_reader.config import apply_config_patch, migrate_config
from voice_reader.models import installed_kokoro_variants, kokoro_model_path, normalize_variant
from voice_reader.player import save_blocks_wav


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
    assert updated["kokoro_variant"] == "fp32"

    v_int8 = apply_config_patch(updated, {"kokoro_variant": "int8"})
    assert v_int8["kokoro_variant"] == "int8"
    v_bad = apply_config_patch(v_int8, {"kokoro_variant": "bogus"})
    assert v_bad["kokoro_variant"] == "int8"
    assert migrate_config({"kokoro_variant": "int8"})["kokoro_variant"] == "int8"

    migrated = migrate_config({"strip_patterns": [r"\[\d+\]", ""]})
    assert migrated["strip_patterns"] == [r"\[\d+\]"]
    patched = apply_config_patch(migrated, {"strip_patterns": [r"\b\d{2}:\d{2}\b"]})
    assert patched["strip_patterns"] == [r"\b\d{2}:\d{2}\b"]

    st_cfg = apply_config_patch(patched, {"supertonic_steps": 99, "supertonic_lang": "AR"})
    assert st_cfg["supertonic_steps"] == 32
    assert st_cfg["supertonic_lang"] == "ar"


def test_kokoro_variants_and_backend_status(tmp_path: Path):
    assert normalize_variant("INT8") == "int8"
    assert normalize_variant("unknown") == "fp32"
    assert kokoro_model_path(tmp_path, "fp32").name == "kokoro-v1.0.onnx"
    assert kokoro_model_path(tmp_path, "int8").name == "kokoro-v1.0.int8.onnx"

    (tmp_path / "voices-v1.0.bin").write_bytes(b"v")
    (tmp_path / "kokoro-v1.0.int8.onnx").write_bytes(b"m")
    assert installed_kokoro_variants(tmp_path) == ["int8"]

    bk = KokoroBackend(tmp_path, variant="fp32", auto_download=True)
    assert not bk.is_available()
    st = bk.status()
    assert st["variant"] == "fp32"
    assert st["canDownload"] is True
    assert st["installedVariants"] == ["int8"]

    bk.set_variant("int8")
    assert bk.is_available()
    assert bk.status()["variant"] == "int8"


def test_supertonic_backend_lang_and_status(tmp_path: Path):
    cache_dir = tmp_path / "st_cache"
    custom_dir = tmp_path / "models" / "supertonic_voices"
    custom_dir.mkdir(parents=True)
    (custom_dir / "my_clone.json").write_text("{}", encoding="utf-8")

    bk = SupertonicBackend(app_dir=tmp_path, cache_dir=cache_dir, auto_download=True)
    assert not bk.is_available()
    assert not bk.is_loaded()
    st = bk.status()
    assert st["id"] == "supertonic"
    assert st["canDownload"] is True
    assert st["voiceCount"] == 11  # 10 built-in + 1 custom .json
    assert any(v["group"] == "Custom Voices" and v["label"] == "My Clone" for v in st["voices"])

    assert bk.pick_lang("مرحبا بالعالم") == "ar"
    assert bk.pick_lang("こんにちは") == "ja"
    assert bk.pick_lang("안녕하세요") == "ko"
    assert bk.pick_lang("Привет мир") == "ru"
    assert bk.pick_lang("Hello world") == "en"
    assert st["steps"] == 8 and st["lang"] == "auto"
    assert len(st["languages"]) >= 32
    bk.set_params(steps=12, lang="fr")
    assert bk.status()["steps"] == 12
    assert bk.pick_lang("Hello world") == "fr"
    assert bk.pick_lang("مرحبا", override="auto") == "ar"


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


def test_daemon_clear_blocks():
    from voice_reader.daemon import VoiceDaemon

    d = VoiceDaemon(backends={"dummy": DummyBackend()})
    d.ingest("First sentence. Second sentence.", title="Test", autoplay=False)
    assert len(d.blocks) >= 1 and d.active_title == "Test"
    st = d.clear_blocks()
    assert st["blocks"] == []
    assert st["activeTitle"] == ""
    assert not st["isPlaying"]


def test_custom_backend_autodiscovery_and_options(tmp_path: Path):
    from voice_reader.backends import create_backends
    from voice_reader.daemon import VoiceDaemon

    cdir = tmp_path / "custom_backends"
    cdir.mkdir()
    (cdir / "my_plug.py").write_text(
        """
import numpy as np
from voice_reader.backends.base import TTSBackend

class PlugBackend(TTSBackend):
    id = "plug"
    name = "Plug TTS"
    def __init__(self):
        self.gain = 0.5
    def is_available(self): return True
    def is_loaded(self): return True
    def load(self): return True, None
    def unload(self): pass
    def list_voices(self): return [{"id": "v1", "label": "Voice 1", "group": "Plug"}]
    def extra_settings(self):
        return [{"key": "gain", "label": "Gain", "type": "slider", "min": 0, "max": 1, "step": 0.1, "value": self.gain}]
    def apply_options(self, options):
        if "gain" in options:
            self.gain = float(options["gain"])
    def synthesize(self, text, voice="v1", speed=1.0):
        return np.zeros(1200, dtype=np.float32)
""",
        encoding="utf-8",
    )

    cfg = {"backend": "plug", "backend_options": {"plug": {"gain": 0.8}}}
    bks = create_backends(tmp_path, cfg)
    assert "plug" in bks
    assert bks["plug"].status()["settings"][0]["value"] == 0.8

    d = VoiceDaemon(backends={"plug": bks["plug"]})
    d.update_config({"backend_options": {"plug": {"gain": 0.2}}})
    assert bks["plug"].status()["settings"][0]["value"] == 0.2
