"""Validate Groq speech recognition. Network access requires explicit budget approval."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv
from santa.stt.groq import (Budget, GroqSTT, GroqSTTConfig, GroqSTTError, audio_seconds,
                            billed_seconds, estimated_cost, read_wav)
from santa.stt.process_memory import peak_working_set_mib

PHRASES = ("Hello Olaf, how are you?", "What is your favourite thing about winter?",
           "Can you tell me a funny story?")
FISH = ROOT / ".cache" / "fish-audio-validation"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--wav", type=Path, action="append", help="PCM WAV path, repeat for multiple files")
    source.add_argument("--fish-samples", action="store_true", help="Use the three existing Fish WAVs (default)")
    source.add_argument("--mic", action="store_true", help="Record the three prompted phrases in memory")
    source.add_argument("--calibrate", action="store_true", help="Local noise/speech measurement, no network")
    source.add_argument("--list-devices", action="store_true", help="List input devices without opening a stream")
    p.add_argument("--device", type=int, help="Input device index from --list-devices")
    p.add_argument("--gain", type=float, default=1.0, help="Microphone gain, 0.1–4.0")
    p.add_argument("--duration", type=float, default=5.0, help="Seconds per microphone phrase, 1–30")
    p.add_argument("--approve-live", action="store_true", help="Authorize the displayed Groq uploads for this run")
    p.add_argument("--max-requests", type=int)
    p.add_argument("--max-audio-seconds", type=float)
    p.add_argument("--max-billable-seconds", type=int)
    return p


def microphone(seconds: float, device: int | None, gain: float):
    from santa.audio.manual_capture import record_microphone
    result = record_microphone(seconds, device, gain)
    print(f"Raw RMS {result.raw_rms:.6f}; gained RMS {result.rms:.6f}; "
          f"peak {result.peak:.4f}; clipping {result.clipping_percent:.2f}%; "
          f"input {result.source_rate} Hz / {result.channels} channel(s)")
    if result.channel_rms:
        print(f"Channel RMS {result.channel_rms}; mono retention {result.mono_retention:.3f}")
    return result


def main() -> int:
    args = parser().parse_args()
    active_budget = None
    try:
        if args.list_devices:
            from santa.audio.capture import list_input_devices
            for dev in list_input_devices():
                print(f"{dev.index}: {dev.name} ({dev.host_api}), rates {dev.supported_sample_rates}")
            return 0
        if not math.isfinite(args.duration) or not 1 <= args.duration <= 30 or not 0.1 <= args.gain <= 4:
            raise GroqSTTError("Duration must be 1–30 seconds and gain 0.1–4.0")
        if args.calibrate:
            from santa.audio.calibration import calibration_levels
            input("Remain silent for the noise measurement. Press Enter to start: ")
            noise = microphone(args.duration, args.device, args.gain)
            input("Speak normally during the next measurement. Press Enter to start: ")
            speech = microphone(args.duration, args.device, args.gain)
            separation, gain, threshold = calibration_levels(noise.raw_rms, speech.raw_rms)
            print(f"Speech/noise separation {separation:.1f} dB.")
            if speech.raw_rms < 0.003:
                print("Speech is weak. Check the selected microphone and its input level.")
            if noise.raw_rms > 0.005:
                print("Background noise is high. Reduce nearby noise before raising gain.")
            if noise.clipping_percent or speech.clipping_percent:
                print("Clipping detected. Lower input level or gain.")
            if min(noise.mono_retention, speech.mono_retention) < 0.5:
                print("Mono mixing attenuates this input. Check microphone channel routing.")
            if len(speech.channel_rms) > 1 and min(speech.channel_rms) < max(speech.channel_rms) * 0.1:
                print("Input channels are imbalanced. Check receiver routing.")
            if separation >= 10 and not noise.clipping_percent and not speech.clipping_percent:
                print(f"Suggested gain {gain:.2f}; local VAD RMS threshold {threshold:.5f}.")
            else:
                print("Weak separation or clipping. Check the device and repeat calibration.")
            print("Calibration complete. Settings were not changed; review levels before choosing gain.")
            return 0

        files = args.wav or [FISH / f"fish_sample_{i}.wav" for i in range(1, 4)]
        audio = [] if args.mic else [read_wav(path) for path in files]
        durations = [round(args.duration * 16000) / 16000] * len(PHRASES) if args.mic else [
            audio_seconds(wav) for wav in audio]
        billable = sum(billed_seconds(seconds) for seconds in durations)
        print(f"Planned uploads: {len(durations)}; audio {sum(durations):.3f}s; "
              f"estimated billable {billable}s; estimated cost ${estimated_cost(billable):.7f} USD.")
        print("Audio is transmitted to Groq. Transcripts are printed only to this terminal.")
        if not args.approve_live:
            print("Dry run only. No API requests or microphone recordings made.")
            return 0
        if any(v is None for v in (args.max_requests, args.max_audio_seconds, args.max_billable_seconds)):
            raise GroqSTTError("Live approval requires all three explicit --max-* budget limits")
        budget = Budget(args.max_requests, args.max_audio_seconds, args.max_billable_seconds)
        # Check the entire plan before sending any audio.
        for seconds in durations:
            budget.reserve(seconds)
        budget = Budget(args.max_requests, args.max_audio_seconds, args.max_billable_seconds)
        load_dotenv(ROOT / ".env")
        client = GroqSTT(GroqSTTConfig.from_environment(), budget)
        active_budget = budget
        for index, seconds in enumerate(durations):
            if args.mic:
                input(f'Sample {index + 1}: say "{PHRASES[index]}". Press Enter to record: ')
                wav = microphone(args.duration, args.device, args.gain).wav
            else:
                wav = audio[index]
            result = client.transcribe(wav)
            print(f"Sample {index + 1}: {result.text}")
            print(f"Audio {result.audio_seconds:.3f}s; request {result.latency_seconds:.3f}s; "
                  f"billable {result.billable_seconds}s; peak RAM {peak_working_set_mib()} MiB.")
        return 0
    except (GroqSTTError, OSError, UnicodeError, TimeoutError, ValueError) as exc:
        # Local file and capture errors may contain private paths or device details.
        message = str(exc) if isinstance(exc, GroqSTTError) else "Local audio or configuration error"
        print(f"Stopped: {message}. No automatic retries.", file=sys.stderr)
        return 1
    except (ImportError, RuntimeError):
        print("Stopped: microphone dependencies or device unavailable.", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 1
    finally:
        if active_budget is not None:
            print(f"Attempts {active_budget.requests}; audio {active_budget.audio_used:.3f}s; "
                  f"estimated billable {active_budget.billable_used}s; "
                  f"estimated cost ${estimated_cost(active_budget.billable_used):.7f} USD.")
        print(f"Process peak RAM: {peak_working_set_mib()} MiB.")


if __name__ == "__main__":
    raise SystemExit(main())
