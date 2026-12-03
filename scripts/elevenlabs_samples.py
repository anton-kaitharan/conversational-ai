"""Make at most five approved ElevenLabs comparison requests and save WAVs."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.tts.elevenlabs import ElevenLabsError, ElevenLabsTTSEngine  # noqa: E402


SAMPLES = (
    "Ho, ho, ho! Merry Christmas, my friend!",
    "Welcome to my little Christmas workshop!",
    "What would you like for Christmas this year?",
    "Remember, kindness is the greatest gift of all.",
    "Ho, ho, ho! Have a magical Christmas!",
)
MAX_REQUESTS = 5
MAX_CHARACTERS = 500


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate the approved ElevenLabs Santa comparison samples")
    parser.add_argument("--output-device", default="4", help="SoundDevice output ID or name")
    parser.add_argument("--out-dir", type=Path, default=Path("artifacts/elevenlabs_comparison"))
    parser.add_argument("--preflight-only", action="store_true",
                        help="Validate account overage, voice and model with read-only API calls only")
    return parser


def _status(name: str, ok: bool) -> None:
    print(f"[CONFIG] {name}: {'configured' if ok else 'missing'}")


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parser().parse_args(argv)
    engine = ElevenLabsTTSEngine()
    chars = sum(len(text) for text in SAMPLES)
    if len(SAMPLES) > MAX_REQUESTS or chars > MAX_CHARACTERS:
        raise RuntimeError("Comparison sample budget exceeds the approved limit")
    _status(".env", (Path(".env").is_file()))
    _status("ELEVENLABS_API_KEY", bool(engine.config.api_key))
    _status("ELEVENLABS_VOICE_ID matches the selected voice", engine.config.voice_id == "0Dh7kNo8yRiNwU8UuOH0")
    _status("ELEVENLABS_MODEL_ID matches Flash v2.5", engine.config.model_id == "eleven_flash_v2_5")
    _status("TTS_PROVIDER is auto", os.environ.get("TTS_PROVIDER") == "auto")
    _status("KOKORO_VOICE is am_santa", os.environ.get("KOKORO_VOICE") == "am_santa")
    _status("KOKORO_SPEED is 1.0", os.environ.get("KOKORO_SPEED") == "1.0")
    if not all((os.environ.get("TTS_PROVIDER") == "auto",
                engine.config.voice_id == "0Dh7kNo8yRiNwU8UuOH0",
                engine.config.model_id == "eleven_flash_v2_5")):
        print("[STOPPED] .env provider/voice/model settings do not match the requested comparison configuration")
        return 2
    try:
        account = engine.verify_account_and_voice(reserve_characters=chars)
    except ElevenLabsError as exc:
        # The adapter intentionally exposes only a sanitized class/status, never HTTP bodies or keys.
        print(f"[STOPPED] Read-only ElevenLabs preflight failed: {type(exc).__name__}: {exc}")
        print("[TTS REQUESTS] 0")
        return 2
    print(
        f"[PREFLIGHT] voice/model compatible; tier={account['tier']}; "
        f"remaining characters={account['remaining_characters']}; overage confirmed disabled; "
        f"metadata requests={account['metadata_requests']} (not TTS requests)"
    )
    if args.preflight_only:
        print(f"[BUDGET] {len(SAMPLES)} TTS requests maximum; {chars}/{MAX_CHARACTERS} input chars reserved")
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    total_chars = 0
    completed = 0
    for index, text in enumerate(SAMPLES, start=1):
        if completed >= MAX_REQUESTS or total_chars + len(text) > MAX_CHARACTERS:
            print("[STOPPED] Approved request/character budget reached")
            break
        wav_path = args.out_dir / f"elevenlabs_santa_{index:02d}.wav"
        started = time.perf_counter()
        try:
            output_device = (int(args.output_device) if args.output_device.strip().isdecimal()
                             else args.output_device)
            result = engine.speak_streaming(text, output_device=output_device, wav_path=wav_path)
        except ElevenLabsError as exc:
            print(f"[STOPPED] Live TTS request {index} failed: {type(exc).__name__}: {exc}")
            break
        except Exception as exc:
            print(f"[STOPPED] Live TTS request {index} failed: {type(exc).__name__}")
            break
        total = time.perf_counter() - started
        completed += 1
        total_chars += len(text)
        mem_before = result.metrics.process_memory_before_bytes
        mem_after = result.metrics.process_memory_after_bytes
        mem_peak = result.metrics.process_memory_peak_bytes
        mem = "n/a" if mem_after is None else f"{mem_after / 1024**2:.0f} MiB current"
        if mem_peak is not None:
            mem += f", {mem_peak / 1024**2:.0f} MiB peak"
        if mem_before is not None and mem_after is not None:
            mem += f", delta {(mem_after - mem_before) / 1024**2:+.0f} MiB"
        print(
            f"[SAMPLE {index}] chars={len(text)} first-audio={engine.last_first_audio_seconds:.3f}s "
            f"total-synthesis={result.metrics.synthesis_seconds:.3f}s wall={total:.3f}s "
            f"audio={result.audio_seconds:.3f}s playback={engine.last_playback_seconds:.3f}s "
            f"memory={mem} wav={wav_path.resolve()}"
        )
    estimate_low = total_chars * 0.5
    estimate_high = total_chars * 1.0
    print(
        f"[TOTAL] successful TTS requests={completed}; TTS requests sent={engine.request_count}; "
        f"characters billed by request input (estimated)={engine.characters_sent}; "
        f"estimated credits={estimate_low:.0f}-{estimate_high:.0f}; "
        f"remaining approved budget={MAX_REQUESTS-engine.request_count} requests, "
        f"{MAX_CHARACTERS-engine.characters_sent} chars; metadata GETs={engine.metadata_request_count}"
    )
    return 0 if completed == len(SAMPLES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
