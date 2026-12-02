"""Microphone and WAV-file utilities for local speech recognition."""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from santa.audio.capture import AudioCaptureError, MicrophoneCapture, list_input_devices, resample_mono
from santa.asr.engine import FasterWhisperConfig, FasterWhisperEngine, STTError
from santa.vad.segmenter import SileroOnnxModel, UtteranceSegmenter


@dataclass(frozen=True)
class _QueuedUtterance:
    utterance: object
    queued_at: float


def _pop_fresh(waiting: deque, *, now: float, max_age: float):
    """Return the oldest non-stale queued utterance, dropping expired items."""
    while waiting:
        item = waiting.popleft()
        if now - item.queued_at <= max_age:
            return item
    return None


def _device(value: str | None) -> int | str | None:
    if value is None or not value.strip():
        return None
    return int(value) if value.isdecimal() else value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local microphone capture and Faster Whisper STT")
    commands = parser.add_subparsers(dest="command", required=True)
    default_language = os.environ.get("SANTA_ASR_LANGUAGE", "en")
    if default_language not in {"en", "auto", "ml"}:
        raise ValueError("SANTA_ASR_LANGUAGE must be en, auto, or ml")
    commands.add_parser("list-mics", help="List input devices and host APIs")
    mic = commands.add_parser("test-mic", help="Measure microphone input without saving audio")
    mic.add_argument("--device", help="Input device ID or name")
    mic.add_argument("--duration", type=float, default=3.0)
    transcribe = commands.add_parser("transcribe", help="Transcribe an existing WAV file")
    transcribe.add_argument("wav", type=Path)
    transcribe.add_argument("--language", choices=("auto", "en", "ml"), default=default_language)
    continuous = commands.add_parser("listen", help="Continuously detect and transcribe speech")
    continuous.add_argument("--device", help="Input device ID or name")
    continuous.add_argument("--language", choices=("auto", "en", "ml"), default=default_language)
    continuous.add_argument("--threshold", type=float, default=0.5)
    continuous.add_argument("--pre-roll-ms", type=int, default=300)
    continuous.add_argument("--end-silence-ms", type=int, default=600)
    continuous.add_argument("--min-speech-ms", type=int, default=250)
    continuous.add_argument("--max-utterance-ms", type=int, default=15_000)
    continuous.add_argument("--max-queue-age", type=float, default=8.0,
                             help="Drop queued utterances older than this many seconds")
    benchmark = commands.add_parser("benchmark", help="Repeat inference on a WAV file")
    benchmark.add_argument("wav", type=Path)
    benchmark.add_argument("--runs", type=int, default=3)
    benchmark.add_argument("--language", choices=("auto", "en", "ml"), default=default_language)
    return parser


def _read_wav(path: Path):
    try:
        import soundfile as sf

        audio, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:
        raise ValueError(f"Unable to read WAV file {path}: {exc}") from exc
    import numpy as np

    mono = audio.mean(axis=1, dtype=np.float32)
    return resample_mono(mono, int(sample_rate), 16_000), 16_000


def _show_result(result, label: str = "VISITOR") -> None:
    language = result.language or "unknown"
    probability = (
        f" ({result.language_probability:.2f})" if result.language_probability is not None else ""
    )
    print(f"[{label}]: {result.text or '[no speech recognized]'}")
    print(f"[LANGUAGE]: {language}{probability}")
    print(
        f"[STT LATENCY]: {result.processing_seconds:.2f}s | audio={result.audio_seconds:.2f}s | "
        f"RTF={result.real_time_factor:.3f}"
    )
    if result.cpu_utilization_percent is not None:
        print(f"[CPU UTILIZATION]: {result.cpu_utilization_percent:.1f}% process CPU")
    if result.process_memory_after_bytes is not None:
        print(
            f"[PROCESS RAM]: {result.process_memory_after_bytes / 1024**2:.1f} MiB working set; "
            f"peak {result.process_memory_peak_bytes / 1024**2:.1f} MiB"
            if result.process_memory_peak_bytes is not None
            else f"[PROCESS RAM]: {result.process_memory_after_bytes / 1024**2:.1f} MiB working set"
        )


def _language(value: str) -> str | None:
    return None if value == "auto" else value


def _listen(args: argparse.Namespace, engine: FasterWhisperEngine) -> int:
    if args.max_queue_age <= 0:
        raise ValueError("max-queue-age must be positive")
    engine.load()
    print(f"[MODEL READY] load={engine.model_load_seconds:.2f}s; CPU INT8")
    if engine.model_memory_after_bytes is not None:
        print(
            f"[MODEL RAM]: {engine.model_memory_after_bytes / 1024**2:.1f} MiB working set; "
            f"peak {engine.model_memory_peak_bytes / 1024**2:.1f} MiB"
        )
    vad = SileroOnnxModel()
    segmenter = UtteranceSegmenter(
        vad,
        threshold=args.threshold,
        pre_roll_ms=args.pre_roll_ms,
        silence_ms=args.end_silence_ms,
        min_speech_ms=args.min_speech_ms,
        max_utterance_ms=args.max_utterance_ms,
    )
    capture = MicrophoneCapture(device=_device(args.device))
    pending: Future | None = None
    waiting = deque(maxlen=2)
    print("[LISTENING] Press Ctrl+C to stop.")
    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="santa-stt") as worker:
            with capture:
                while True:
                    try:
                        block = capture.read(timeout=0.25)
                    except TimeoutError:
                        block = ()
                    if pending is not None and pending.done():
                        try:
                            result, latency, truncated = pending.result()
                            if result.rejected_reason:
                                print(f"[AUDIO REJECTED]: {result.rejected_reason}")
                            elif not result.text:
                                print("[NO TRANSCRIPT]: no usable speech recognized")
                            else:
                                _show_result(result)
                                print(f"[ENDPOINT LATENCY]: {latency:.2f}s")
                                if truncated:
                                    print("[NOTICE]: utterance reached the configured duration limit")
                        except Exception as exc:
                            print(f"[STT ERROR]: {exc}", file=sys.stderr)
                        pending = None
                        print("[LISTENING]")
                    if pending is None and waiting:
                        queued = _pop_fresh(
                            waiting, now=time.perf_counter(), max_age=args.max_queue_age
                        )
                        if queued is None:
                            print("[NOTICE]: stale queued utterance dropped")
                        else:
                            utterance = queued.utterance
                            print("[TRANSCRIBING]")
                            pending = worker.submit(
                                lambda item=utterance: (
                                    engine.transcribe(item.audio, language=_language(args.language)),
                                    item.endpoint_latency_seconds,
                                    item.truncated,
                                )
                            )
                    starts = segmenter.speech_start_count
                    utterances = segmenter.process(block)
                    if segmenter.speech_start_count > starts:
                        print("[SPEECH DETECTED]")
                    for utterance in utterances:
                        if pending is None and not waiting:
                            print("[TRANSCRIBING]")
                            pending = worker.submit(
                                lambda item=utterance: (
                                    engine.transcribe(item.audio, language=_language(args.language)),
                                    item.endpoint_latency_seconds,
                                    item.truncated,
                                )
                            )
                        elif len(waiting) < waiting.maxlen:
                            waiting.append(_QueuedUtterance(utterance, time.perf_counter()))
                        else:
                            # Make the loss visible instead of silently evicting the oldest item.
                            print("[NOTICE]: transcription backlog full; this utterance was dropped")
    except KeyboardInterrupt:
        print("\n[STOPPED]")
    finally:
        capture.stop()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "list-mics":
            devices = list_input_devices()
            if not devices:
                print("No microphone input devices found.")
            for item in devices:
                print(
                    f"{item.index}: {item.name} | {item.host_api} | channels={item.channels} | "
                    f"default={item.default_sample_rate:g} Hz | "
                    f"supported mono rates={','.join(map(str, item.supported_sample_rates)) or 'unknown'}"
                )
            return 0
        if args.command == "test-mic":
            if args.duration <= 0:
                raise ValueError("duration must be positive")
            import numpy as np

            capture = MicrophoneCapture(device=_device(args.device))
            with capture:
                started = time.perf_counter()
                last_report = started
                total_squares = 0.0
                total_samples = 0
                overall_peak = 0.0
                window_squares = 0.0
                window_samples = 0
                window_peak = 0.0
                print("Speak normally near the microphone; audio is analyzed in memory and not saved.")
                while time.perf_counter() - started < args.duration:
                    try:
                        block = capture.read(timeout=0.25)
                    except TimeoutError:
                        continue
                    block_squares = float(np.dot(block, block))
                    total_squares += block_squares
                    total_samples += int(block.size)
                    window_squares += block_squares
                    window_samples += int(block.size)
                    if block.size:
                        block_peak = float(np.max(np.abs(block)))
                        overall_peak = max(overall_peak, block_peak)
                        window_peak = max(window_peak, block_peak)
                    now = time.perf_counter()
                    if now - last_report >= 0.25:
                        rms = float(np.sqrt(window_squares / window_samples)) if window_samples else 0.0
                        print(f"\r[LIVE MIC] RMS={rms:.5f} peak={window_peak:.5f}   ", end="", flush=True)
                        window_squares = 0.0
                        window_samples = 0
                        window_peak = 0.0
                        last_report = now
                print()
            audio_seconds = total_samples / 16_000
            rms = float(np.sqrt(total_squares / total_samples)) if total_samples else 0.0
            print(
                f"Captured {audio_seconds:.2f}s at 16000 Hz; RMS={rms:.5f}; peak={overall_peak:.5f}; "
                f"source rate={capture.source_rate} Hz; dropped blocks={capture.dropped_blocks}"
            )
            return 0
        engine = FasterWhisperEngine(FasterWhisperConfig.from_environment())
        if args.command == "listen":
            return _listen(args, engine)
        audio, sample_rate = _read_wav(args.wav)
        if args.command == "transcribe":
            _show_result(engine.transcribe(audio, language=_language(args.language), sample_rate=sample_rate))
            print(f"[MODEL LOAD]: {engine.model_load_seconds:.2f}s")
            return 0
        if args.runs <= 0:
            raise ValueError("runs must be positive")
        engine.load()
        print(f"Model load: {engine.model_load_seconds:.2f}s")
        for index in range(args.runs):
            result = engine.transcribe(audio, language=_language(args.language), sample_rate=sample_rate)
            print(f"Run {index + 1}: ", end="")
            _show_result(result)
        return 0
    except (AudioCaptureError, STTError, ValueError, OSError, RuntimeError) as exc:
        print(f"santa-stt: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
