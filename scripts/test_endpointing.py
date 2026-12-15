"""Local-only energy endpoint validation. Never uploads or writes audio."""

from __future__ import annotations

import argparse
import array
import io
import math
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from santa.audio.endpoint import EnergyEndpoint, EndpointConfig
from santa.stt.process_memory import peak_working_set_mib


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mic", action="store_true", help="Run local microphone detection")
    mode.add_argument("--wav", type=Path, help="Run on an existing PCM16 WAV")
    mode.add_argument("--list-devices", action="store_true")
    parser.add_argument("--device", type=int)
    parser.add_argument("--gain", type=float, default=1.0)
    parser.add_argument("--min-rms", type=float)
    parser.add_argument("--profile", choices=("baseline", "conservative"), default="baseline")
    parser.add_argument("--duration", type=float, default=20)
    args = parser.parse_args()
    start_wall, start_cpu = time.perf_counter(), time.process_time()
    try:
        if args.list_devices:
            from santa.audio.capture import list_input_devices
            for device in list_input_devices():
                print(f"{device.index}: {device.name} ({device.host_api}), rates {device.supported_sample_rates}")
            return 0
        if not math.isfinite(args.duration) or not 1 <= args.duration <= 300:
            raise ValueError("Duration must be between 1 and 300 seconds")
        if args.profile == "conservative":
            config = EndpointConfig(min_rms=args.min_rms if args.min_rms is not None else 0.005,
                                    pre_roll_ms=500, min_speech_ms=400, trailing_ms=800)
        else:
            config = EndpointConfig(min_rms=args.min_rms if args.min_rms is not None else 0.0036)
        print(f"Profile {args.profile}, minimum RMS {config.min_rms:.4f}, "
              f"pre-roll {config.pre_roll_ms} ms, speech minimum {config.min_speech_ms} ms, "
              f"trailing {config.trailing_ms} ms.")
        detector = EnergyEndpoint(config)
        n = detector.frame_samples
        results = []
        if args.mic:
            from santa.audio.capture import MicrophoneCapture
            with MicrophoneCapture(device=args.device, target_rate=16000, gain=args.gain) as mic:
                pending = array.array("f")
                deadline = time.monotonic() + args.duration
                next_level = time.monotonic() + 1
                max_rms = max_peak = 0.0
                print(f"Microphone ready: source {mic.source_rate} Hz, {mic.channels} channel(s), "
                      f"mono processing at {config.sample_rate} Hz, gain {args.gain}.")
                print("Listening locally. Speak normally; no audio is uploaded or saved.")
                while time.monotonic() < deadline:
                    try:
                        block, _raw, diagnostics = mic.read_with_diagnostics(timeout=0.5)
                    except TimeoutError:
                        continue
                    max_rms = max(max_rms, float(diagnostics["rms_after_gain"]))
                    max_peak = max(max_peak, float(diagnostics["peak_after_gain"]))
                    if time.monotonic() >= next_level:
                        print(f"Input level: max block RMS {max_rms:.6f}, peak {max_peak:.4f}, "
                              f"dropped blocks {mic.dropped_blocks}", flush=True)
                        next_level = time.monotonic() + 1
                        max_rms = max_peak = 0.0
                    pending.extend(block)
                    while len(pending) >= n:
                        frame = pending[:n]
                        del pending[:n]
                        result = detector.feed(frame)
                        if result:
                            print(f"Detected speech {result.speech_ms} ms, audio {result.duration_ms} ms, "
                                  f"endpoint {result.reason}, RMS {result.rms:.5f}, peak {result.peak:.4f}, "
                                  f"clipping {result.clipping_percent:.3f}%, dropped blocks {mic.dropped_blocks}, "
                                  f"noise {result.noise_rms:.6f}, start threshold {result.start_threshold:.6f}, "
                                  f"end threshold {result.end_threshold:.6f}", flush=True)
                            results.append((result.speech_ms, result.duration_ms, result.reason))
        elif args.wav:
            from santa.stt.groq import read_wav
            with wave.open(io.BytesIO(read_wav(args.wav)), "rb") as wav:
                while True:
                    data = wav.readframes(n)
                    if len(data) != n * 2:
                        break
                    pcm = array.array("h")
                    pcm.frombytes(data)
                    if sys.byteorder != "little":
                        pcm.byteswap()
                    result = detector.feed(x / 32768 for x in pcm)
                    if result:
                        results.append((result.speech_ms, result.duration_ms, result.reason))
            # The WAV may end without trailing silence.
            for _ in range(config.trailing_ms // config.frame_ms):
                result = detector.feed([0.0] * n)
                if result:
                    results.append((result.speech_ms, result.duration_ms, result.reason))
            print(f"Prerecorded WAV: {len(results)} finalized utterance(s).")
        else:
            # Deterministic silence, a short spike, speech, and trailing silence.
            false = 0
            for amp, frames in ((0.0002, 50), (0.08, 2), (0.0002, 40),
                                (0.04, 30), (0.0002, 30)):
                for _ in range(frames):
                    result = detector.feed([amp] * n)
                    if result:
                        results.append((result.speech_ms, result.duration_ms, result.reason))
                        if amp != 0.0002 or len(results) > 1:
                            false += 1
            print(f"Synthetic: {len(results)} finalized utterance(s); false activations: {false}.")
            print(f"Configured endpoint delay: {config.trailing_ms} ms of quiet, plus frame scheduling.")
        elapsed = time.perf_counter() - start_wall
        print(f"Frames {n} samples; pre-roll {config.pre_roll_ms} ms; max utterance {config.max_utterance_ms} ms.")
        print(f"Process CPU time {time.process_time()-start_cpu:.3f} s; wall {elapsed:.3f} s; "
              f"peak RAM {peak_working_set_mib()} MiB.")
        return 0
    except (OSError, ValueError, RuntimeError, ImportError):
        print("Local audio validation failed. Check the selected device, gain and audio dependencies.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
