"""Inspect and play an existing cached synthetic Fish WAV locally."""

import argparse
import io
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=int)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--wav", type=Path, default=ROOT / ".cache" / "fish-audio-validation" / "fish_sample_1.wav")
    args = parser.parse_args()
    try:
        import numpy as np
        import sounddevice as sd
        import soundfile as sf
        if args.list_devices:
            hostapis = sd.query_hostapis()
            for index, device in enumerate(sd.query_devices()):
                if device["max_output_channels"]:
                    print(f"{index}: {device['name']} ({hostapis[device['hostapi']]['name']})")
            return 0
        raw = args.wav.read_bytes()
        info = sf.info(io.BytesIO(raw))
        samples, rate = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
        if len(samples) == 0:
            raise ValueError("Empty WAV")
        peak = float(np.max(np.abs(samples)))
        clipping = float(np.count_nonzero(np.abs(samples) >= 0.999) * 100 / samples.size)
        print(f"Format {info.format}, subtype {info.subtype}, rate {rate} Hz, channels {samples.shape[1]}, "
              f"duration {len(samples)/rate:.3f}s, peak {peak:.4f}, clipping {clipping:.3f}%.")
        print("Decoded to float32. The application requests the WAV rate; host audio may resample.")
        if args.inspect:
            return 0
        if args.device is None:
            raise ValueError("Specify --device")
        sd.check_output_settings(device=args.device, channels=samples.shape[1], samplerate=rate, dtype="float32")
        from santa.audio.cloud_runtime import SoundDevicePlayback
        player = SoundDevicePlayback(args.device)
        started = time.monotonic()
        player.play(raw, cancel=threading.Event())
        print(f"Playback completed in {time.monotonic()-started:.3f}s, underruns {player.underruns}.")
        return 0
    except (OSError, ValueError, RuntimeError, ImportError):
        print("Playback diagnostic failed. Check the WAV and selected output device.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Playback interrupted.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
