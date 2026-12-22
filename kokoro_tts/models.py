"""Automatic atomic downloader for Kokoro-82M ONNX model files."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

MODEL_RELEASE_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
MODEL_FILES = (
    ("kokoro-v1.0.onnx", f"{MODEL_RELEASE_BASE}/kokoro-v1.0.onnx"),
    ("voices-v1.0.bin", f"{MODEL_RELEASE_BASE}/voices-v1.0.bin"),
)


def _download_file(url: str, dest: Path, progress: bool = True) -> None:
    part = dest.with_suffix(dest.suffix + ".part")
    if progress:
        print(f"Downloading {dest.name} ...", flush=True)

    req = urllib.request.Request(url, headers={"User-Agent": "voice-reader/2.1"})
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


def ensure_kokoro_models(models_dir: Path, progress: bool = True) -> tuple[Path, Path]:
    """Ensure kokoro-v1.0.onnx and voices-v1.0.bin exist in models_dir."""
    models_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for filename, url in MODEL_FILES:
        dest = models_dir / filename
        if not dest.exists() or dest.stat().st_size == 0:
            _download_file(url, dest, progress=progress)
        paths.append(dest)
    return paths[0], paths[1]
