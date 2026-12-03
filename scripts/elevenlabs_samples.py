"""Generate the fixed, budget-capped Santa voice comparison samples."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.dialogue.resources import memory_status  # noqa: E402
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
MIN_ELEVENLABS_FREE_RAM_GIB = 1.0
KOKORO_PREFLIGHT_GIB = 4.0
MODEL_RUNTIME_FLOOR_GIB = 2.5


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate Santa TTS comparison samples")
    parser.add_argument("--provider", choices=("elevenlabs", "kokoro", "compare"),
                        default="elevenlabs", help="TTS provider to exercise (default: elevenlabs)")
    parser.add_argument("--output-device", default="4", help="SoundDevice output ID or name")
    parser.add_argument("--out-dir", type=Path, default=Path("artifacts/elevenlabs_comparison"))
    parser.add_argument("--preflight-only", action="store_true",
                        help="For ElevenLabs/compare, perform read-only account checks without synthesis")
    return parser


def _status(name: str, ok: bool) -> None:
    print(f"[CONFIG] {name}: {'configured' if ok else 'missing'}")


def _check_memory(provider: str) -> float:
    status = memory_status()
    if status is None:
        raise RuntimeError("Cannot read available physical RAM; refusing provider test")
    required = MIN_ELEVENLABS_FREE_RAM_GIB if provider == "elevenlabs" else KOKORO_PREFLIGHT_GIB
    if status.available_gib < required:
        raise RuntimeError(
            f"Provider '{provider}' needs at least {required:.1f} GiB available RAM; "
            f"current available RAM is {status.available_gib:.2f} GiB. No models or TTS requests started."
        )
    print(f"[RAM] available={status.available_gib:.2f}/{status.total_gib:.2f} GiB; "
          f"minimum for {provider}={required:.1f} GiB")
    return status.available_gib


def _check_local_runtime() -> None:
    status = memory_status()
    if status is None or status.available_gib < MODEL_RUNTIME_FLOOR_GIB:
        free = "unknown" if status is None else f"{status.available_gib:.2f}"
        raise RuntimeError(
            f"Local-model runtime safety floor is {MODEL_RUNTIME_FLOOR_GIB:.1f} GiB; "
            f"available RAM is {free} GiB. Stopping local synthesis."
        )


def _output_device(value: str) -> int | str:
    return int(value) if value.strip().isdecimal() else value


def _verify_elevenlabs(engine: ElevenLabsTTSEngine, chars: int) -> bool:
    _status(".env", Path(".env").is_file())
    _status("ELEVENLABS_API_KEY", bool(engine.config.api_key))
    _status("ELEVENLABS_VOICE_ID matches approved voice", engine.config.voice_id == "0Dh7kNo8yRiNwU8UuOH0")
    _status("ELEVENLABS_MODEL_ID matches Flash v2.5", engine.config.model_id == "eleven_flash_v2_5")
    if not (engine.config.voice_id == "0Dh7kNo8yRiNwU8UuOH0"
            and engine.config.model_id == "eleven_flash_v2_5"):
        print("[STOPPED] Configured voice/model do not match the approved comparison")
        return False
    try:
        account = engine.verify_account_and_voice(reserve_characters=chars)
    except ElevenLabsError as exc:
        print(f"[STOPPED] Read-only ElevenLabs preflight failed: {type(exc).__name__}: {exc}")
        print("[TTS REQUESTS] 0")
        return False
    print(
        f"[PREFLIGHT] voice/model compatible; tier={account['tier']}; "
        f"remaining characters={account['remaining_characters']}; overage confirmed disabled; "
        f"metadata requests={account['metadata_requests']} (not TTS requests)"
    )
    return True


def _run_elevenlabs(engine: ElevenLabsTTSEngine, args: argparse.Namespace) -> int:
    chars = sum(map(len, SAMPLES))
    if len(SAMPLES) > MAX_REQUESTS or chars > MAX_CHARACTERS:
        raise RuntimeError("Comparison sample budget exceeds the approved limit")
    if not _verify_elevenlabs(engine, chars):
        return 2
    if args.preflight_only:
        print(f"[BUDGET] {MAX_REQUESTS} TTS requests maximum; {chars}/{MAX_CHARACTERS} input chars reserved")
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    total_chars = 0
    completed = 0
    for index, text in enumerate(SAMPLES, start=1):
        if completed >= MAX_REQUESTS or total_chars + len(text) > MAX_CHARACTERS:
            print("[STOPPED] Approved request/character budget reached")
            break
        try:
            _check_memory(args.provider)
        except RuntimeError as exc:
            print(f"[STOPPED] {exc}; no further TTS request sent")
            break
        wav_path = args.out_dir / f"elevenlabs_santa_{index:02d}.wav"
        started = time.perf_counter()
        try:
            result = engine.speak_streaming(text, output_device=_output_device(args.output_device),
                                            wav_path=wav_path)
        except ElevenLabsError as exc:
            print(f"[STOPPED] Live TTS request {index} failed: {type(exc).__name__}: {exc}")
            break
        except Exception as exc:
            print(f"[STOPPED] Live TTS request {index} failed: {type(exc).__name__}")
            break
        wall = time.perf_counter() - started
        completed += 1
        total_chars += len(text)
        _report_sample(index, len(text), result, engine.last_first_audio_seconds,
                       engine.last_playback_seconds, wall, wav_path)
    _report_budget(engine, completed, total_chars)
    return 0 if completed == len(SAMPLES) else 1


def _run_kokoro(args: argparse.Namespace) -> int:
    # Import the local adapter only in Kokoro or compare mode. The package exports
    # are also lazy so the ElevenLabs-only path never imports this module.
    from santa.tts.kokoro import KokoroTTSEngine

    engine = KokoroTTSEngine()
    load_seconds = engine.load()
    _check_local_runtime()
    print(f"[KOKORO] voice={engine.config.voice}; speed={engine.config.speed:.2f}x; "
          f"model_load={load_seconds:.3f}s")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for index, text in enumerate(SAMPLES, start=1):
        _check_local_runtime()
        started = time.perf_counter()
        result = engine.synthesize(text)
        synth_wall = time.perf_counter() - started
        wav_path = args.out_dir / f"kokoro_santa_{index:02d}.wav"
        engine.save_wav(result, wav_path)
        playback_started = time.perf_counter()
        engine.play(result, output_device=_output_device(args.output_device))
        playback_seconds = time.perf_counter() - playback_started
        _report_sample(index, len(text), result, None, playback_seconds,
                       synth_wall + playback_seconds, wav_path)
    return 0


def _report_sample(index: int, chars: int, result: object, first_audio: float | None,
                   playback: float, wall: float, wav_path: Path) -> None:
    metrics = result.metrics
    current = metrics.process_memory_after_bytes
    peak = metrics.process_memory_peak_bytes
    memory = "n/a" if peak is None else f"peak={peak / 1024**2:.0f} MiB"
    if current is not None:
        memory += f", current={current / 1024**2:.0f} MiB"
    first = "n/a" if first_audio is None else f"{first_audio:.3f}s"
    print(f"[SAMPLE {index}] chars={chars} first-audio={first} "
          f"synthesis={metrics.synthesis_seconds:.3f}s audio={result.audio_seconds:.3f}s "
          f"playback={playback:.3f}s wall={wall:.3f}s memory={memory} wav={wav_path.resolve()}")


def _report_budget(engine: ElevenLabsTTSEngine, completed: int, characters: int) -> None:
    estimate_low, estimate_high = characters * 0.5, characters * 1.0
    print(
        f"[TOTAL] successful TTS requests={completed}; TTS requests sent={engine.request_count}; "
        f"characters sent={engine.characters_sent}; estimated credits={estimate_low:.0f}-{estimate_high:.0f}; "
        f"remaining approved budget={MAX_REQUESTS-engine.request_count} requests, "
        f"{MAX_CHARACTERS-engine.characters_sent} chars; metadata GETs={engine.metadata_request_count}"
    )


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parser().parse_args(argv)
    try:
        _check_memory(args.provider)
    except RuntimeError as exc:
        print(f"[STOPPED] {exc}")
        return 2

    if args.provider == "kokoro":
        return _run_kokoro(args)

    engine = ElevenLabsTTSEngine()
    if args.provider == "elevenlabs":
        return _run_elevenlabs(engine, args)

    # Compare requires sufficient headroom before making any paid requests, then
    # runs the local samples only after the cloud samples finish.
    remote_status = _run_elevenlabs(engine, args)
    if remote_status != 0 or args.preflight_only:
        return remote_status
    return _run_kokoro(args)


if __name__ == "__main__":
    raise SystemExit(main())
