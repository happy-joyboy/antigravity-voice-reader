#!/usr/bin/env python3
"""Cross-platform installer for Voice Reader (Linux, macOS, Windows)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
REPO_DIR = Path(__file__).resolve().parent
PLUGIN_SRC = REPO_DIR / "plugin"
PLUGIN_DST = Path.home() / ".gemini" / "config" / "plugins" / "voice-reader"
VENV_DIR = REPO_DIR / ".venv"


def venv_python() -> Path:
    return VENV_DIR / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def setup_venv() -> None:
    if shutil.which("uv"):
        if not VENV_DIR.exists():
            subprocess.check_call(["uv", "venv", str(VENV_DIR)], cwd=str(REPO_DIR))
        subprocess.check_call(
            ["uv", "pip", "install", "--python", str(venv_python()), "-e", str(REPO_DIR)],
            cwd=str(REPO_DIR),
        )
    else:
        if not VENV_DIR.exists():
            subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)], cwd=str(REPO_DIR))
        subprocess.check_call([str(venv_python()), "-m", "pip", "install", "-e", str(REPO_DIR)], cwd=str(REPO_DIR))


def download_models(model_choice: str = "fp32") -> None:
    py = venv_python() if venv_python().exists() else Path(sys.executable)
    variants = ["fp32", "int8"] if model_choice == "both" else [model_choice]
    for variant in variants:
        subprocess.check_call(
            [
                str(py),
                "-c",
                f"import sys; sys.path.insert(0, {str(REPO_DIR)!r}); from pathlib import Path; from voice_reader.models import ensure_kokoro_models; ensure_kokoro_models(Path({str(REPO_DIR / 'models')!r}), variant={variant!r})",
            ],
            cwd=str(REPO_DIR),
        )
    if model_choice == "int8":
        sys.path.insert(0, str(REPO_DIR))
        from voice_reader.config import apply_config_patch, load_config, save_config

        cfg_path = REPO_DIR / "config.json"
        save_config(cfg_path, apply_config_patch(load_config(cfg_path), {"kokoro_variant": "int8"}))


def install_plugin() -> None:
    PLUGIN_DST.mkdir(parents=True, exist_ok=True)
    for rel in ("plugin.json", "mcp_server.py"):
        shutil.copy2(PLUGIN_SRC / rel, PLUGIN_DST / rel)
    for sub in ("assets", "ui"):
        dst_sub = PLUGIN_DST / sub
        dst_sub.mkdir(parents=True, exist_ok=True)
        for src in (PLUGIN_SRC / sub).iterdir():
            if src.is_file():
                shutil.copy2(src, dst_sub / src.name)

    py_str = str(venv_python() if venv_python().exists() else Path(sys.executable))
    hook_script = str(REPO_DIR / "voice_reader" / "hook_stop.py")

    mcp_cfg = {
        "mcpServers": {
            "voice_reader": {
                "command": py_str,
                "args": ["${PLUGIN_ROOT}/mcp_server.py"],
                "env": {"VOICE_READER_HOME": str(REPO_DIR)},
            }
        }
    }
    (PLUGIN_DST / "mcp_config.json").write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")

    hook_cmd = f'"{py_str}" "{hook_script}"' if IS_WINDOWS else f"'{py_str}' '{hook_script}'"
    hooks_cfg = {
        "voice-reader": {
            "Stop": [
                {
                    "type": "command",
                    "command": hook_cmd,
                    "timeout": 8,
                }
            ]
        }
    }
    (PLUGIN_DST / "hooks.json").write_text(json.dumps(hooks_cfg, indent=2) + "\n", encoding="utf-8")
    print(f"Installed plugin -> {PLUGIN_DST}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Voice Reader locally for Antigravity.")
    parser.add_argument("--skip-install", action="store_true", help="Skip creating venv and pip install.")
    parser.add_argument("--skip-models", action="store_true", help="Skip downloading Kokoro-82M models.")
    parser.add_argument(
        "--kokoro-model",
        choices=("fp32", "int8", "both"),
        default="fp32",
        help="Kokoro ONNX model precision to download (fp32=311MB, int8=88MB, both).",
    )
    args = parser.parse_args()

    if not args.skip_install:
        setup_venv()
    if not args.skip_models:
        download_models(args.kokoro_model)
    install_plugin()
    print("Done! Open Voice Reader from Antigravity's Side Pane '+' menu or left sidebar.")
    print("Note: if updating an existing install, toggle Voice Reader Off -> On in Antigravity Plugins (or restart Antigravity) to reload new MCP tools.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
