"""Single source of truth for Voice Reader configuration (with legacy key migration)."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "auto_read": False,
    "backend": "kokoro",
    "kokoro_variant": "fp32",
    "supertonic_steps": 8,
    "supertonic_lang": "auto",
    "voices": {
        "kokoro": "af_bella",
        "supertonic": "F1",
        "voicevox": "3",
    },
    "speed": 1.0,
    "skip_code_blocks": True,
    "skip_parentheses": True,
    "skip_tables": True,
    "pause_sec": 0.18,
    "port": 8765,
    "voicevox_url": "http://127.0.0.1:50021",
    "idle_timeout_min": 15,
    "idle_action": "unload",
    "show_mini_art": True,
    "show_compose_box": False,
    "replacements": {},
    "strip_patterns": [],
    "backend_options": {},
}


def migrate_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize legacy keys (engine, kokoro_voice, voicevox_speaker) into the new schema."""
    cfg = deepcopy(DEFAULT_CONFIG)
    voices = dict(cfg["voices"])

    if isinstance(raw.get("voices"), dict):
        for k, v in raw["voices"].items():
            if v is not None:
                voices[str(k)] = str(v)

    if raw.get("kokoro_voice"):
        voices["kokoro"] = str(raw["kokoro_voice"])
    if raw.get("voicevox_speaker") is not None:
        voices["voicevox"] = str(raw["voicevox_speaker"])

    for key in ("auto_read", "speed", "skip_code_blocks", "skip_parentheses", "skip_tables", "pause_sec", "port", "voicevox_url", "idle_timeout_min", "idle_action", "show_mini_art", "show_compose_box"):
        if key in raw and raw[key] is not None:
            cfg[key] = raw[key]

    if raw.get("backend"):
        cfg["backend"] = str(raw["backend"])
    elif raw.get("engine"):
        cfg["backend"] = str(raw["engine"])

    if raw.get("kokoro_variant") in ("fp32", "int8"):
        cfg["kokoro_variant"] = str(raw["kokoro_variant"])
    if raw.get("supertonic_steps") is not None:
        try:
            cfg["supertonic_steps"] = max(1, min(32, int(raw["supertonic_steps"])))
        except (TypeError, ValueError):
            pass
    if raw.get("supertonic_lang"):
        cfg["supertonic_lang"] = str(raw["supertonic_lang"]).strip().lower()

    if isinstance(raw.get("replacements"), dict):
        cfg["replacements"] = {str(k): str(v) for k, v in raw["replacements"].items()}
    if isinstance(raw.get("strip_patterns"), list):
        cfg["strip_patterns"] = [str(p) for p in raw["strip_patterns"] if p]
    if isinstance(raw.get("backend_options"), dict):
        cfg["backend_options"] = {
            str(bid): dict(opts) for bid, opts in raw["backend_options"].items() if isinstance(opts, dict)
        }
    cfg["voices"] = voices
    return cfg


def load_config(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return migrate_config(raw)
        except Exception:
            pass
    return deepcopy(DEFAULT_CONFIG)


def save_config(path: Path, cfg: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def apply_config_patch(cfg: dict[str, Any], patch: dict[str, Any], valid_backends: set[str] | None = None) -> dict[str, Any]:
    """Apply validated partial updates to a config dict without mutating the original."""
    out = deepcopy(cfg)
    voices = dict(out.get("voices") or {})

    if "auto_read" in patch and patch["auto_read"] is not None:
        out["auto_read"] = bool(patch["auto_read"])
    if "backend" in patch and patch["backend"]:
        cand = str(patch["backend"])
        if valid_backends is None or cand in valid_backends:
            out["backend"] = cand
    if "kokoro_variant" in patch and patch["kokoro_variant"] in ("fp32", "int8"):
        out["kokoro_variant"] = str(patch["kokoro_variant"])
    if "supertonic_steps" in patch and patch["supertonic_steps"] is not None:
        out["supertonic_steps"] = max(1, min(32, int(patch["supertonic_steps"])))
    if "supertonic_lang" in patch and patch["supertonic_lang"]:
        out["supertonic_lang"] = str(patch["supertonic_lang"]).strip().lower()
    if "voice" in patch and patch["voice"]:
        target = str(patch.get("backend") or out.get("backend", "kokoro"))
        voices[target] = str(patch["voice"])
    if "voices" in patch and isinstance(patch["voices"], dict):
        for k, v in patch["voices"].items():
            if v is not None:
                voices[str(k)] = str(v)
    if "speed" in patch and patch["speed"] is not None:
        out["speed"] = max(0.5, min(2.0, float(patch["speed"])))
    if "skip_code_blocks" in patch and patch["skip_code_blocks"] is not None:
        out["skip_code_blocks"] = bool(patch["skip_code_blocks"])
    if "skip_parentheses" in patch and patch["skip_parentheses"] is not None:
        out["skip_parentheses"] = bool(patch["skip_parentheses"])
    if "skip_tables" in patch and patch["skip_tables"] is not None:
        out["skip_tables"] = bool(patch["skip_tables"])
    if "pause_sec" in patch and patch["pause_sec"] is not None:
        out["pause_sec"] = max(0.0, min(1.5, float(patch["pause_sec"])))
    if "idle_timeout_min" in patch and patch["idle_timeout_min"] is not None:
        out["idle_timeout_min"] = max(0, min(240, int(patch["idle_timeout_min"])))
    if "idle_action" in patch and patch["idle_action"] in ("unload", "shutdown"):
        out["idle_action"] = str(patch["idle_action"])
    if "show_mini_art" in patch and patch["show_mini_art"] is not None:
        out["show_mini_art"] = bool(patch["show_mini_art"])
    if "show_compose_box" in patch and patch["show_compose_box"] is not None:
        out["show_compose_box"] = bool(patch["show_compose_box"])
    if "replacements" in patch and isinstance(patch["replacements"], dict):
        out["replacements"] = {str(k): str(v) for k, v in patch["replacements"].items()}
    if "strip_patterns" in patch and isinstance(patch["strip_patterns"], list):
        out["strip_patterns"] = [str(p) for p in patch["strip_patterns"] if p]
    if "backend_options" in patch and isinstance(patch["backend_options"], dict):
        merged = {str(k): dict(v) for k, v in (out.get("backend_options") or {}).items() if isinstance(v, dict)}
        for bid, opts in patch["backend_options"].items():
            if isinstance(opts, dict):
                cur = dict(merged.get(str(bid), {}))
                cur.update(opts)
                merged[str(bid)] = cur
        out["backend_options"] = merged

    out["voices"] = voices
    return out
