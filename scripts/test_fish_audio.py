"""Validate the selected Fish Audio voice; live requests require explicit approval."""

from __future__ import annotations

import argparse
import os
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.tts.fish_audio import (FishAudioClient, FishAudioError, MODEL_ID, VOICE_ID, configured_api_key)  # noqa: E402

SAMPLES = (
    "Hello there! I'm so happy to meet you!",
    "Isn't today a wonderful day?",
    "What's your favourite thing about winter?",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approve-live", action="store_true",
                        help="Explicitly authorize up to 3 Fish Audio requests for the fixed samples")
    parser.add_argument("--play", action="store_true", help="Play each saved WAV on the Windows default speaker")
    parser.add_argument("--resume", action="store_true", help="Reuse consecutive existing WAVs and synthesize only missing samples")
    parser.add_argument("--out-dir", type=Path, default=ROOT / ".cache" / "fish-audio-validation")
    args = parser.parse_args()
    try:
        load_dotenv(ROOT / ".env")
    except (OSError, UnicodeError):
        print("Unable to read the local .env file.", file=sys.stderr)
        return 1
    print(f"Fish Audio validation: 3 requests maximum, {sum(map(len, SAMPLES))} input characters; "
          f"{sum(len(s.encode('utf-8')) for s in SAMPLES)} UTF-8 bytes. Model: {MODEL_ID}.")
    print(f"API key configured: {'yes' if configured_api_key() else 'no'}")
    if not args.approve_live:
        print("Dry run only. No API requests made. Use --approve-live only after approving this test.")
        return 0
    if args.play and os.name != "nt":
        print("Speaker playback requires Windows; no requests made.", file=sys.stderr)
        return 1
    try:
        client = FishAudioClient(configured_api_key(),
                                 voice_id=os.environ.get("FISH_VOICE_ID", VOICE_ID),
                                 model_id=os.environ.get("FISH_MODEL_ID", MODEL_ID))
        paths = [args.out_dir / f"fish_sample_{i}.wav" for i in range(1, len(SAMPLES) + 1)]
        if any(path.exists() for path in paths) and not args.resume:
            raise FishAudioError("Output WAV already exists; choose a new --out-dir before testing")
        missing_seen = False
        for path in paths:
            if not path.exists():
                missing_seen = True
            elif missing_seen:
                raise FishAudioError("Existing WAVs must form a consecutive prefix to resume")
            else:
                try:
                    with wave.open(str(path), "rb") as existing:
                        if not existing.getnframes():
                            raise wave.Error("empty WAV")
                except (wave.Error, EOFError):
                    raise FishAudioError("Existing output is not a valid WAV; no requests made") from None
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for index, (sample, path) in enumerate(zip(SAMPLES, paths), 1):
            if args.resume and path.exists():
                print(f"Sample {index}: reusing {path.name}; no synthesis request")
            else:
                result = client.synthesize(sample)
                with path.open("xb") as output:
                    output.write(result.wav)
                print(f"Sample {index}: first audio byte={result.first_audio_seconds:.3f}s; "
                      f"generation={result.generation_seconds:.3f}s; audio={result.duration_seconds:.3f}s; "
                      f"peak process RAM={result.peak_ram_mib if result.peak_ram_mib is not None else 'unavailable'} MiB; "
                      f"saved {path.name}")
            if args.play:
                import winsound
                started = time.perf_counter()
                try:
                    winsound.PlaySound(str(path.resolve()), winsound.SND_FILENAME)
                except RuntimeError:
                    raise FishAudioError("Windows speaker playback failed; saved WAV remains available") from None
                print(f"Sample {index}: playback call duration={time.perf_counter() - started:.3f}s")
    except (FishAudioError, OSError) as exc:
        # OS error messages can contain environment details; do not print them.
        message = str(exc) if isinstance(exc, FishAudioError) else "Local output file operation failed"
        print(f"Stopped: {message}", file=sys.stderr)
        return 1
    print("Validation complete. Listen to the WAVs to confirm the selected voice and output physically.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
