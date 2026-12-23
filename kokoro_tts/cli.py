"""Thin cross-platform CLI & warm REPL built on pluggable backends and BlockPlayer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .backends import TTSBackend, create_backends
from .cleaner import clean_and_split, parse_block_selection
from .config import load_config
from .models import ensure_kokoro_models
from .platform_utils import get_app_dir
from .player import BlockPlayer, save_blocks_wav


def _print_voices(backend: TTSBackend) -> None:
    voices = backend.list_voices()
    print(f"{backend.name} ({len(voices)} voices):")
    groups: dict[str, list[str]] = {}
    for v in voices:
        groups.setdefault(v["group"], []).append(f"{v['id']} ({v['label']})" if v["label"] != v["id"] else v["id"])
    for grp, items in groups.items():
        print(f"\n  {grp} ({len(items)}):")
        print("    " + ", ".join(items[:30]) + (" ..." if len(items) > 30 else ""))


def _print_blocks(blocks: list[str]) -> None:
    for i, b in enumerate(blocks, 1):
        print(f"[{i}] {b}")


def _read_input_text(args: argparse.Namespace) -> str:
    if args.file:
        return Path(args.file).read_text(encoding="utf-8")
    if args.text:
        return " ".join(args.text)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def _run_repl(
    backend: TTSBackend,
    voice: str,
    speed: float,
    skip_code: bool,
    pause_sec: float,
    replacements: dict[str, str] | None = None,
    skip_parens: bool = True,
    skip_tables: bool = True,
    strip_patterns: list[str] | None = None,
) -> int:
    player = BlockPlayer()
    blocks: list[str] = []
    print(f"{backend.name} warm REPL. Commands: /voice <id>, /speed <n>, /load <file>, /blocks, /play <spec>, /stop, /list, /quit")
    try:
        while True:
            try:
                line = input(f"{backend.id}> ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line in ("/quit", "/exit", "/q"):
                break
            if line == "/stop":
                player.stop()
                print("Stopped.")
                continue
            if line == "/list":
                _print_voices(backend)
                continue
            if line == "/blocks":
                _print_blocks(blocks)
                continue
            if line.startswith("/voice "):
                voice = line[7:].strip()
                print(f"Voice -> {voice}")
                continue
            if line.startswith("/speed "):
                speed = max(0.5, min(2.0, float(line[7:].strip())))
                print(f"Speed -> {speed}")
                continue
            if line.startswith("/load "):
                path = Path(line[6:].strip()).expanduser()
                if not path.exists():
                    print(f"[error] file not found: {path}")
                    continue
                blocks = clean_and_split(
                    path.read_text(encoding="utf-8"),
                    skip_code_blocks=skip_code,
                    skip_parentheses=skip_parens,
                    skip_tables=skip_tables,
                    replacements=replacements,
                    strip_patterns=strip_patterns,
                )
                _print_blocks(blocks)
                continue
            if line.startswith("/play"):
                spec = line[5:].strip() or "all"
                idxs = parse_block_selection(spec, len(blocks))
                player.start(blocks, idxs, lambda t: backend.synthesize(t, voice=voice, speed=speed), pause_sec=pause_sec)
                continue
            blocks = clean_and_split(
                line,
                skip_code_blocks=skip_code,
                skip_parentheses=skip_parens,
                skip_tables=skip_tables,
                replacements=replacements,
                strip_patterns=strip_patterns,
            )
            if blocks:
                player.start(
                    blocks,
                    list(range(len(blocks))),
                    lambda t: backend.synthesize(t, voice=voice, speed=speed),
                    pause_sec=pause_sec,
                    on_block=lambda i, n, txt: print(f"  [{i}/{n}] {txt[:80]}", flush=True),
                )
    except KeyboardInterrupt:
        print()
    finally:
        player.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    app_dir = get_app_dir()
    cfg = load_config(app_dir / "config.json")
    backends = create_backends(app_dir, cfg)

    parser = argparse.ArgumentParser(prog="say", description="Voice Reader CLI (pluggable local TTS backends).")
    parser.add_argument("text", nargs="*", help="Text to speak (or use --file or stdin).")
    parser.add_argument("-b", "--backend", choices=list(backends), default=cfg["backend"])
    parser.add_argument("-v", "--voice", help="Voice ID, @preset, or Kokoro blend (e.g. af_heart:0.6+jf_alpha:0.4).")
    parser.add_argument("-s", "--speed", type=float, default=float(cfg.get("speed", 1.0)))
    parser.add_argument("--pause", type=float, default=float(cfg.get("pause_sec", 0.18)))
    parser.add_argument("-f", "--file", help="Read text/markdown from a file.")
    parser.add_argument("--keep-code", action="store_true", help="Do not skip fenced code blocks.")
    parser.add_argument("--keep-parens", action="store_true", help="Do not skip text inside parentheses.")
    parser.add_argument("--keep-tables", action="store_true", help="Do not skip markdown or tab-separated tables.")
    parser.add_argument("--blocks", action="store_true", help="Print numbered blocks.")
    parser.add_argument("--only", help="Speak only selected 1-based blocks, e.g. '1,3-5'.")
    parser.add_argument("--from", dest="from_block", type=int, help="Speak starting from 1-based block N.")
    parser.add_argument("-o", "--out", help="Write audio to a WAV file instead of playing.")
    parser.add_argument("--list", action="store_true", help="List voices for the selected backend.")
    parser.add_argument("--demo", action="store_true", help="Play a short Kokoro 3-voice showcase.")
    parser.add_argument("--repl", action="store_true", help="Start warm interactive REPL mode.")
    parser.add_argument("--download-models", action="store_true", help="Download Kokoro-82M model files.")
    parser.add_argument("--kokoro-model", choices=("fp32", "int8"), default=None, help="Select Kokoro ONNX variant (fp32 or int8).")
    args = parser.parse_args(argv)

    if args.download_models:
        variant = args.kokoro_model or str(cfg.get("kokoro_variant", "fp32"))
        p1, p2 = ensure_kokoro_models(app_dir / "models", variant=variant)
        print(f"Models ready ({variant}):\n  {p1}\n  {p2}")
        return 0

    if args.kokoro_model and "kokoro" in backends and hasattr(backends["kokoro"], "set_variant"):
        backends["kokoro"].set_variant(args.kokoro_model)

    backend = backends[args.backend]
    voice = args.voice or str(cfg.get("voices", {}).get(backend.id, "af_bella"))

    if args.list:
        _print_voices(backend)
        return 0
    if args.demo:
        kk = backends["kokoro"]
        player = BlockPlayer()
        for v, line in (
            ("af_bella", "Hi! This is Bella on Kokoro standalone, streaming smoothly with zero gaps."),
            ("af_heart", "And this is Heart, warm and natural right out of the box."),
            ("bm_george", "Finally, here is George with British English pronunciation."),
        ):
            print(f"[{v}] {line}", flush=True)
            player.start([line], [0], lambda t, vv=v: kk.synthesize(t, voice=vv, speed=args.speed), pause_sec=args.pause)
            player.wait()
        return 0
    skip_parens = False if args.keep_parens else bool(cfg.get("skip_parentheses", True))
    skip_tables = False if args.keep_tables else bool(cfg.get("skip_tables", True))
    strip_patterns = cfg.get("strip_patterns") or None
    if args.repl:
        return _run_repl(
            backend,
            voice,
            args.speed,
            not args.keep_code,
            args.pause,
            cfg.get("replacements") or None,
            skip_parens=skip_parens,
            skip_tables=skip_tables,
            strip_patterns=strip_patterns,
        )

    raw = _read_input_text(args)
    if not raw.strip():
        parser.print_help()
        return 1
    blocks = clean_and_split(
        raw,
        skip_code_blocks=not args.keep_code,
        skip_parentheses=skip_parens,
        skip_tables=skip_tables,
        replacements=cfg.get("replacements") or None,
        strip_patterns=strip_patterns,
    )
    if not blocks:
        print("No speakable text after cleaning.", file=sys.stderr)
        return 1
    if args.blocks:
        _print_blocks(blocks)
        if not args.only and args.from_block is None and not args.out:
            return 0

    if args.only:
        idxs = parse_block_selection(args.only, len(blocks))
    elif args.from_block is not None:
        idxs = parse_block_selection(f"{args.from_block}-", len(blocks))
    else:
        idxs = list(range(len(blocks)))
    if not idxs:
        print("No blocks matched your selection.", file=sys.stderr)
        return 1

    if args.out:
        out = save_blocks_wav([blocks[i] for i in idxs], args.out, lambda t: backend.synthesize(t, voice=voice, speed=args.speed), args.pause)
        print(f"Saved {len(idxs)} block(s) -> {out}")
        return 0

    player = BlockPlayer()
    player.start(
        blocks,
        idxs,
        lambda t: backend.synthesize(t, voice=voice, speed=args.speed),
        pause_sec=args.pause,
        on_block=lambda i, n, txt: print(f"[{i}/{n}] {txt}", flush=True) if n > 1 else None,
    )
    player.wait()
    if player.last_error:
        print(f"[error] {player.last_error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
