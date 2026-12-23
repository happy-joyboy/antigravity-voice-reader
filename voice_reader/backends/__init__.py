"""Pluggable TTS backend registry + zero-edit drop-in custom_backends/ auto-loader."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from .base import TTSBackend
from .kokoro import KokoroBackend
from .supertonic import SupertonicBackend
from .voicevox import VoicevoxBackend


def discover_custom_backends(app_dir: Path, cfg: dict[str, Any]) -> dict[str, TTSBackend]:
    """Auto-load drop-in TTSBackend modules from <app_dir>/custom_backends/*.py."""
    custom_dir = app_dir / "custom_backends"
    if not custom_dir.is_dir():
        return {}
    found: dict[str, TTSBackend] = {}
    for py_file in sorted(custom_dir.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        mod_name = f"voice_reader_custom_{py_file.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, py_file)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)

            instances: list[TTSBackend] = []
            factory = getattr(mod, "create_backend", None)
            if callable(factory):
                res = factory(app_dir, cfg)
                if isinstance(res, TTSBackend):
                    instances.append(res)
                elif isinstance(res, (list, tuple)):
                    instances.extend(x for x in res if isinstance(x, TTSBackend))
            else:
                for _, obj in inspect.getmembers(mod, inspect.isclass):
                    if obj.__module__ != mod.__name__:
                        continue
                    if issubclass(obj, TTSBackend) and not inspect.isabstract(obj):
                        try:
                            instances.append(obj(app_dir, cfg))
                        except TypeError:
                            instances.append(obj())
            for inst in instances:
                found[inst.id] = inst
        except Exception as exc:
            print(f"[backends] failed to load custom backend {py_file.name}: {exc}", file=sys.stderr, flush=True)
    return found


def create_backends(app_dir: Path, cfg: dict[str, Any]) -> dict[str, TTSBackend]:
    """Instantiate built-in and drop-in custom TTS backends, applying saved options."""
    vv_url = str(cfg.get("voicevox_url", "http://127.0.0.1:50021"))
    backends: dict[str, TTSBackend] = {
        "kokoro": KokoroBackend(app_dir / "models", variant=str(cfg.get("kokoro_variant", "fp32"))),
        "supertonic": SupertonicBackend(
            app_dir,
            steps=int(cfg.get("supertonic_steps", 8)),
            lang=str(cfg.get("supertonic_lang", "auto")),
        ),
        "voicevox": VoicevoxBackend(app_dir, base_url=vv_url),
    }
    backends.update(discover_custom_backends(app_dir, cfg))

    all_opts = cfg.get("backend_options") or {}
    if isinstance(all_opts, dict):
        for bid, bk in backends.items():
            opts = all_opts.get(bid)
            if isinstance(opts, dict) and opts:
                bk.apply_options(opts)
    return backends


__all__ = [
    "TTSBackend",
    "KokoroBackend",
    "SupertonicBackend",
    "VoicevoxBackend",
    "create_backends",
    "discover_custom_backends",
]
