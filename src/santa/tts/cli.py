"""Command-line entry point for local Kokoro speech synthesis."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Sequence

from santa.config import load_dotenv

from .engine import SynthesisResult
from .kokoro import KokoroTTSEngine, TTSError, TTSConfig, _parse_device

DEFAULT_COMPARISON_VOICES = ("am_santa", "am_michael", "bm_george")
DEFAULT_COMPARISON_SPEEDS = (0.85, 1.0, 1.15)
SAMPLE_DIALOGUE = (
    "Ho, ho, ho! Merry Christmas! Welcome, my little friend. "
    "Tell me, what would you like for Christmas?"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synthesize and play speech locally with Kokoro-82M."
    )
    parser.add_argument("text", nargs="*", help="English text Santa should speak")
    parser.add_argument("--voice", default=None, help="Kokoro voice ID (default: am_santa)")
    parser.add_argument("--speed", type=float, default=None, help="Speaking speed, 0.5-2.0")
    parser.add_argument("--device", default=None, help="SoundDevice output ID or name")
    parser.add_argument("--output", type=Path, help="Also save combined speech to this WAV path")
    parser.add_argument(
        "--sentence-files",
        action="store_true",
        help="With --output, also save each generated sentence as a separate WAV",
    )
    parser.add_argument(
        "--no-play", action="store_true", help="Generate WAV output without speaker playback"
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Generate every requested voice/speed combination into an output folder",
    )
    parser.add_argument(
        "--voices",
        nargs="+",
        default=list(DEFAULT_COMPARISON_VOICES),
        help="Voices for --compare (default: am_santa am_michael bm_george)",
    )
    parser.add_argument(
        "--speeds",
        nargs="+",
        type=float,
        default=list(DEFAULT_COMPARISON_SPEEDS),
        help="Speeds for --compare (default: 0.85 1.0 1.15)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("artifacts/voice_comparison"),
        help="WAV/report directory for --compare",
    )
    return parser


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_") or "sample"


def _report_result(result: SynthesisResult) -> dict[str, object]:
    metrics = asdict(result.metrics)
    return {
        "voice": result.voice,
        "chunks": len(result.chunks),
        **metrics,
    }


def _print_metrics(result: SynthesisResult) -> None:
    metrics = result.metrics
    before = metrics.process_memory_before_bytes
    after = metrics.process_memory_after_bytes
    peak = metrics.process_memory_peak_bytes
    if before is None or after is None:
        memory_text = "memory unavailable"
    else:
        delta = (after - before) / (1024**2)
        peak_text = f", process peak {peak / (1024**2):.1f} MiB" if peak else ""
        memory_text = f"working set {after / (1024**2):.1f} MiB ({delta:+.1f} MiB){peak_text}"
    print(
        f"voice={result.voice} chunks={len(result.chunks)} "
        f"model_load={metrics.model_load_seconds:.2f}s "
        f"synthesis={metrics.synthesis_seconds:.2f}s "
        f"audio={metrics.audio_seconds:.2f}s "
        f"RTF={metrics.real_time_factor:.3f} ({memory_text})"
    )


def _compare(engine: KokoroTTSEngine, text: str, args: argparse.Namespace) -> int:
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, object]] = []
    for voice in args.voices:
        for speed in args.speeds:
            result = engine.synthesize(text, voice=voice, speed=speed)
            stem = f"{_safe_name(voice)}_speed_{speed:g}"
            path = engine.save_wav(result, args.out_dir / f"{stem}.wav")
            _print_metrics(result)
            print(f"  WAV: {path}")
            record = _report_result(result)
            record["speed"] = speed
            record["wav"] = str(path)
            report.append(record)

    report_path = args.out_dir / "comparison_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Comparison report: {report_path.resolve()}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv()
    args = _parser().parse_args(argv)
    text = " ".join(args.text).strip()
    if not text and not args.compare:
        _parser().error("text is required unless --compare is selected")
    if not text:
        text = SAMPLE_DIALOGUE
    try:
        config = TTSConfig.from_environment()
        engine = KokoroTTSEngine(config)
        if args.compare:
            return _compare(engine, text or SAMPLE_DIALOGUE, args)
        if args.sentence_files and args.output is None:
            raise ValueError("--sentence-files requires --output")
        if args.no_play and args.output is None:
            raise ValueError("--no-play requires --output so generated speech is saved")
        if args.no_play:
            result = engine.synthesize(text, voice=args.voice, speed=args.speed)
        else:
            result = engine.speak(
                text,
                voice=args.voice,
                speed=args.speed,
                output_device=_parse_device(args.device),
            )
        if args.output:
            output_path = engine.save_wav(result, args.output)
            print(f"WAV: {output_path}")
            if args.sentence_files:
                paths = engine.save_sentence_wavs(result, output_path.parent, output_path.stem)
                print("Sentence WAVs: " + ", ".join(str(path) for path in paths))
        _print_metrics(result)
        return 0
    except (TTSError, ValueError, OSError) as exc:
        print(f"santa-tts: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
