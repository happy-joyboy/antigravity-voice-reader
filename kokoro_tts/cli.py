"""Standalone cross-platform CLI and warm interactive REPL for Kokoro-82M + VOICEVOX."""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

import numpy as np
import soundfile as sf

from .audio import SAMPLE_RATE, open_audio_stream
from .cleaner import clean_and_split, parse_block_selection
from .engine import VOICE_PRESETS, KokoroEngine
from .models import ensure_kokoro_models
from .platform_utils import get_app_dir
from .voicevox import VoicevoxClient


def _print_voices(engine: KokoroEngine) -> None:
    print(f"Kokoro-82M voices ({len(engine.list_voices())} total):\n")
    for label, members in engine.grouped_voices().items():
        print(f"  {label} ({len(members)}):")
        print("    " + ", ".join(members))
    print("\nBuilt-in blend presets:")
    for name, expr in VOICE_PRESETS.items():
        print(f"  {name:12s} -> {expr}")


def _print_speakers(vv: VoicevoxClient) -> int:
    if not vv.is_online():
        print("VOICEVOX Engine is offline on http://127.0.0.1:50021", file=sys.stderr)
        return 1
    speakers = vv.list_speakers(force_refresh=True)
    print(f"VOICEVOX speakers ({len(speakers)} styles):")
    for s in speakers:
        print(f"  {s['id']:3d}  {s['label']}")
    return 0


def _print_blocks(blocks: list[str]) -> None:
    if not blocks:
        print("(no speakable blocks)")
        return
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


def _run_repl(engine: KokoroEngine, voice: str, speed: float, lang: str, skip_code: bool) -> int:
    blocks: list[str] = []
    play_thread: threading.Thread | None = None

    def stop_active() -> None:
        nonlocal play_thread
        engine.stop()
        if play_thread and play_thread.is_alive():
            play_thread.join(timeout=1.0)
        play_thread = None

    def start_play(target_blocks: list[str]) -> None:
        nonlocal play_thread
        stop_active()

        def worker() -> None:
            try:
                engine.play_blocks(
                    target_blocks,
                    voice=voice,
                    speed=speed,
                    lang=lang,
                    on_block=lambda i, n, txt: print(f"  [{i}/{n}] {txt[:90]}", flush=True),
                )
            except Exception as exc:
                print(f"[error] {exc}", file=sys.stderr, flush=True)

        play_thread = threading.Thread(target=worker, daemon=True)
        play_thread.start()

    print(
        "Kokoro warm REPL ready. Commands: /voice <v>, /speed <n>, /lang <c>, "
        "/load <file>, /blocks, /play <all|1,3-5|2->, /stop, /list, /quit"
    )
    print(f"Active: voice={voice}, speed={speed}, lang={lang}, skip_code={skip_code}")

    try:
        while True:
            try:
                line = input("kokoro> ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line in ("/quit", "/exit", "/q"):
                break
            if line == "/stop":
                stop_active()
                print("Stopped.")
                continue
            if line == "/list":
                _print_voices(engine)
                continue
            if line == "/blocks":
                _print_blocks(blocks)
                continue
            if line.startswith("/voice "):
                cand = line[7:].strip()
                try:
                    engine.resolve_voice_style(cand)
                    voice = cand
                    print(f"Voice -> {voice}")
                except Exception as exc:
                    print(f"[error] {exc}")
                continue
            if line.startswith("/speed "):
                try:
                    speed = max(0.5, min(2.0, float(line[7:].strip())))
                    print(f"Speed -> {speed}")
                except ValueError:
                    print("[error] invalid speed number")
                continue
            if line.startswith("/lang "):
                lang = line[6:].strip() or "auto"
                print(f"Lang -> {lang}")
                continue
            if line.startswith("/load "):
                path = Path(line[6:].strip()).expanduser()
                if not path.exists():
                    print(f"[error] file not found: {path}")
                    continue
                blocks = clean_and_split(path.read_text(encoding="utf-8"), skip_code_blocks=skip_code)
                print(f"Loaded {len(blocks)} blocks from {path}:")
                _print_blocks(blocks)
                continue
            if line.startswith("/play"):
                spec = line[5:].strip() or "all"
                if not blocks:
                    print("No blocks loaded yet.")
                    continue
                try:
                    idxs = parse_block_selection(spec, len(blocks))
                except ValueError:
                    print("[error] bad block spec (use e.g. all, 1,3-5, or 2-)")
                    continue
                chosen = [blocks[i] for i in idxs]
                if not chosen:
                    print("No matching blocks.")
                    continue
                start_play(chosen)
                continue

            blocks = clean_and_split(line, skip_code_blocks=skip_code)
            if blocks:
                start_play(blocks)
    except KeyboardInterrupt:
        print()
    finally:
        stop_active()
    return 0


def _run_demo(engine: KokoroEngine, speed: float) -> int:
    samples = [
        ("af_bella", "auto", "Hi! This is Bella on Kokoro standalone, streaming smoothly with zero gaps."),
        ("af_heart", "auto", "And this is Heart, warm and natural right out of the box."),
        ("bm_george", "auto", "Finally, here is George with British English pronunciation."),
    ]
    for voice, lang, line in samples:
        print(f"[{voice}] {line}", flush=True)
        engine.play_blocks([line], voice=voice, speed=speed, lang=lang)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="say", description="Cross-platform Kokoro-82M + VOICEVOX TTS CLI.")
    parser.add_argument("text", nargs="*", help="Text to speak (or use --file or stdin).")
    parser.add_argument("-e", "--engine", choices=["kokoro", "voicevox"], default="kokoro")
    parser.add_argument("--speaker", type=int, default=3, help="VOICEVOX speaker ID (default: 3 = Zundamon).")
    parser.add_argument("--speakers", action="store_true", help="List all VOICEVOX characters and style IDs.")
    parser.add_argument("-f", "--file", help="Read text/markdown from a file.")
    parser.add_argument("-v", "--voice", default="af_bella", help="Kokoro voice, @preset, or blend.")
    parser.add_argument("-s", "--speed", type=float, default=1.0, help="Speech speed (default: 1.0).")
    parser.add_argument("-l", "--lang", default="auto", help="Language code override (default: auto).")
    parser.add_argument("--keep-code", action="store_true", help="Do not skip fenced code blocks.")
    parser.add_argument("--blocks", action="store_true", help="Print numbered blocks.")
    parser.add_argument("--only", help="Speak only selected 1-based blocks, e.g. '1,3-5'.")
    parser.add_argument("--from", dest="from_block", type=int, help="Speak starting from 1-based block N.")
    parser.add_argument("-o", "--out", help="Write audio to a WAV file instead of playing.")
    parser.add_argument("--pause", type=float, default=0.18, help="Silence between blocks in seconds.")
    parser.add_argument("--list", action="store_true", help="List all 54 Kokoro voices and presets.")
    parser.add_argument("--demo", action="store_true", help="Play a short 3-voice showcase.")
    parser.add_argument("--repl", action="store_true", help="Start warm interactive REPL mode.")
    parser.add_argument("--download-models", action="store_true", help="Download Kokoro-82M model files if missing.")
    args = parser.parse_args(argv)

    if args.download_models:
        onnx_p, voices_p = ensure_kokoro_models(get_app_dir() / "models")
        print(f"Models ready:\n  {onnx_p}\n  {voices_p}")
        return 0

    if args.speakers:
        return _print_speakers(VoicevoxClient())

    if args.engine == "voicevox":
        raw_text = _read_input_text(args)
        if not raw_text.strip():
            parser.print_help()
            return 1
        blocks = clean_and_split(raw_text, skip_code_blocks=not args.keep_code)
        vv = VoicevoxClient()
        if not vv.is_online():
            print("VOICEVOX Engine is offline on http://127.0.0.1:50021", file=sys.stderr)
            return 1
        if args.out:
            pieces = [vv.synthesize(b, speaker_id=args.speaker, speed=args.speed)[0] for b in blocks]
            sf.write(args.out, np.concatenate(pieces), SAMPLE_RATE)
            print(f"Saved -> {args.out}")
            return 0
        stream = open_audio_stream(SAMPLE_RATE)
        silence = np.zeros(int(SAMPLE_RATE * max(0.0, args.pause)), dtype=np.float32)
        try:
            for i, b in enumerate(blocks):
                if i > 0 and silence.size > 0:
                    stream.write_pcm(silence)
                pcm, _ = vv.synthesize(b, speaker_id=args.speaker, speed=args.speed)
                stream.write_pcm(pcm)
            stream.finish()
        except Exception:
            stream.abort()
            raise
        return 0

    engine = KokoroEngine()
    if args.list:
        _print_voices(engine)
        return 0
    if args.demo:
        return _run_demo(engine, speed=args.speed)
    if args.repl:
        return _run_repl(engine, voice=args.voice, speed=args.speed, lang=args.lang, skip_code=not args.keep_code)

    raw_text = _read_input_text(args)
    if not raw_text.strip():
        parser.print_help()
        return 1

    blocks = clean_and_split(raw_text, skip_code_blocks=not args.keep_code)
    if not blocks:
        print("No speakable text after cleaning.", file=sys.stderr)
        return 1
    if args.blocks:
        _print_blocks(blocks)
        if not args.only and args.from_block is None and not args.out:
            return 0

    if args.only:
        selected = [blocks[i] for i in parse_block_selection(args.only, len(blocks))]
    elif args.from_block is not None:
        selected = [blocks[i] for i in parse_block_selection(f"{args.from_block}-", len(blocks))]
    else:
        selected = blocks

    if not selected:
        print("No blocks matched your selection.", file=sys.stderr)
        return 1
    if args.out:
        out = engine.save_wav(selected, args.out, voice=args.voice, speed=args.speed, lang=args.lang, pause_sec=args.pause)
        print(f"Saved {len(selected)} block(s) -> {out}")
        return 0

    engine.play_blocks(
        selected,
        voice=args.voice,
        speed=args.speed,
        lang=args.lang,
        pause_sec=args.pause,
        on_block=lambda i, n, txt: print(f"[{i}/{n}] {txt}", flush=True) if n > 1 else None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
