# Custom Backends (`custom_backends/`)

Drop any `.py` file implementing `TTSBackend` into this folder — **Voice Reader** auto-discovers it on startup with **zero edits to core files** and **no Node.js UI rebuild**.

## Minimal Template (`custom_backends/my_engine.py`)

```python
from __future__ import annotations
import os
import numpy as np
from voice_reader.backends.base import TTSBackend, declick, resample_linear

class MyEngine(TTSBackend):
    id = "my_engine"
    name = "My Engine"

    def __init__(self) -> None:
        self._model = "default-v1"
        self._stability = 0.5

    def is_available(self) -> bool:
        # For cloud APIs, check an env var (never store API keys in config.json)
        return bool(os.environ.get("MY_ENGINE_API_KEY"))

    def is_loaded(self) -> bool:
        return self.is_available()

    def load(self) -> tuple[bool, str | None]:
        return (True, None) if self.is_available() else (False, "Set MY_ENGINE_API_KEY env var.")

    def unload(self) -> None:
        pass

    def list_voices(self) -> list[dict[str, str]]:
        return [{"id": "default", "label": "Default Voice", "group": "My Engine"}]

    # Optional: Settings UI renders these automatically!
    def extra_settings(self) -> list[dict]:
        return [
            {"key": "model", "label": "Model", "type": "chips", "value": self._model,
             "options": [{"value": "default-v1", "label": "v1"}, {"value": "turbo-v2", "label": "Turbo"}]},
            {"key": "stability", "label": "Stability", "type": "slider",
             "min": 0.0, "max": 1.0, "step": 0.05, "value": self._stability},
        ]

    def apply_options(self, options: dict) -> None:
        if "model" in options:
            self._model = str(options["model"])
        if "stability" in options:
            self._stability = float(options["stability"])

    def synthesize(self, text: str, voice: str = "default", speed: float = 1.0) -> np.ndarray:
        pcm, src_sr = ...  # mono float32 numpy array
        return declick(resample_linear(pcm, src_sr))
```

Supported `extra_settings()` field types: `slider`, `select`, `chips`, `toggle`, `text`.
Values persist automatically under `config.json` → `"backend_options"["<id>"]`.
