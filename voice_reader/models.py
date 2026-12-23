"""Automatic atomic downloader for Kokoro-82M ONNX model files."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

from typing import Any

MODEL_RELEASE_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
KOKORO_VARIANTS: dict[str, dict[str, Any]] = {
    "fp32": {
        "filename": "kokoro-v1.0.onnx",
        "url": f"{MODEL_RELEASE_BASE}/kokoro-v1.0.onnx",
        "label": "FP32 · 311 MB",
        "size_mb": 311,
    },
    "int8": {
        "filename": "kokoro-v1.0.int8.onnx",
        "url": f"{MODEL_RELEASE_BASE}/kokoro-v1.0.int8.onnx",
        "label": "INT8 · 88 MB",
        "size_mb": 88,
    },
}
VOICES_FILE = ("voices-v1.0.bin", f"{MODEL_RELEASE_BASE}/voices-v1.0.bin")
MODEL_FILES = (
    (KOKORO_VARIANTS["fp32"]["filename"], KOKORO_VARIANTS["fp32"]["url"]),
    VOICES_FILE,
)


def normalize_variant(variant: str | None) -> str:
    return "int8" if (variant or "").strip().lower() == "int8" else "fp32"


def kokoro_model_path(models_dir: Path, variant: str = "fp32") -> Path:
    return models_dir / str(KOKORO_VARIANTS[normalize_variant(variant)]["filename"])


def installed_kokoro_variants(models_dir: Path) -> list[str]:
    return [
        vid
        for vid in KOKORO_VARIANTS
        if (p := kokoro_model_path(models_dir, vid)).exists() and p.stat().st_size > 0
    ]


def _download_file(url: str, dest: Path, progress: bool = True) -> None:
    part = dest.with_suffix(dest.suffix + ".part")
    if progress:
        print(f"Downloading {dest.name} ...", flush=True)

    req = urllib.request.Request(url, headers={"User-Agent": "voice-reader/2.3"})
    with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
        total = int(resp.headers.get("Content-Length", "0") or "0")
        done = 0
        last_pct = -1
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if progress and total > 0:
                pct = int(done * 100 / total)
                if pct >= last_pct + 10 or pct == 100:
                    last_pct = pct
                    mb_done = done / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    print(f"  {dest.name}: {pct:3d}% ({mb_done:.1f}/{mb_tot:.1f} MB)", file=sys.stderr, flush=True)

    part.replace(dest)


def ensure_kokoro_models(models_dir: Path, variant: str = "fp32", progress: bool = True) -> tuple[Path, Path]:
    """Ensure the requested Kokoro ONNX variant and voices-v1.0.bin exist in models_dir."""
    models_dir.mkdir(parents=True, exist_ok=True)
    info = KOKORO_VARIANTS[normalize_variant(variant)]
    files = (
        (str(info["filename"]), str(info["url"])),
        VOICES_FILE,
    )
    paths: list[Path] = []
    for filename, url in files:
        dest = models_dir / filename
        if not dest.exists() or dest.stat().st_size == 0:
            _download_file(url, dest, progress=progress)
        paths.append(dest)
    return paths[0], paths[1]
