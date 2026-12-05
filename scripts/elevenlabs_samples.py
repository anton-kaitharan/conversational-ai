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
from santa.tts.request_budget import (  # noqa: E402
    MAX_CHARACTERS, MAX_REQUESTS, TTSBudgetError, budget_path as _budget_path,
    additional_allowance_path as _additional_allowance_path,
    allowance_status as _allowance_status, attempted_sample_indices as _attempted_sample_indices,
    budget_snapshot as _budget_snapshot, read_budget as _read_budget,
    remaining_budget as _remaining_budget, reserve_request as _reserve_request,
)


SAMPLES = (
    "Ho, ho, ho! Merry Christmas, my friend!",
    "Welcome to my little Christmas workshop!",
    "What would you like for Christmas this year?",
    "Remember, kindness is the greatest gift of all.",
    "Ho, ho, ho! Have a magical Christmas!",
)
MIN_ELEVENLABS_FREE_RAM_GIB = 1.0
KOKORO_PREFLIGHT_GIB = 4.0
MODEL_RUNTIME_FLOOR_GIB = 2.5
APPROVED_VOICE_ID = "CivwhXfyLTl6dlBy5smk"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate Santa TTS comparison samples")
    parser.add_argument("--provider", choices=("elevenlabs", "kokoro", "compare"),
                        default="elevenlabs", help="TTS provider to exercise (default: elevenlabs)")
    parser.add_argument("--output-device", default="4", help="SoundDevice output ID or name")
    parser.add_argument("--out-dir", type=Path, default=Path("artifacts/elevenlabs_comparison"))
    parser.add_argument("--preflight-only", action="store_true",
                        help="For ElevenLabs/compare, perform read-only account checks without synthesis")
    parser.add_argument("--single-sample", action="store_true",
                        help="Test only the approved first Santa sentence (one request, 39 characters)")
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


def _reserve_budget(path: Path, text: str, sample_index: int) -> dict[str, object]:
    return _reserve_request(text, sample_index=sample_index, path=path)


def _remaining_samples(state: dict[str, object], single_sample: bool,
                       path: Path | None = None) -> list[tuple[int, str]]:
    attempted = _attempted_sample_indices(path)
    candidates = [(index, text) for index, text in enumerate(SAMPLES, 1)
                  if index not in attempted and (not single_sample or index == 1)]
    requests_left, characters_left = _remaining_budget(path)
    selected: list[tuple[int, str]] = []
    for item in candidates:
        if len(selected) >= requests_left or sum(len(text) for _, text in selected) + len(item[1]) > characters_left:
            if single_sample:
                return []
            break
        selected.append(item)
    return selected


def _print_budget(state: dict[str, object], path: Path | None = None) -> None:
    snapshot = _allowance_status(path)
    historical = snapshot["historical"]
    current = snapshot["current"]
    print(f"[HISTORICAL ALLOWANCE] {historical['consumed_requests']}/{historical['authorized_requests']} requests, "
          f"{historical['consumed_characters']}/{historical['authorized_characters']} chars")
    print(f"[CURRENT ADDITIONAL] status={current['status']}; "
          f"{current['consumed_requests']}/{current['authorized_requests']} requests, "
          f"{current['consumed_characters']}/{current['authorized_characters']} chars")
    print(f"[COMBINED APPLICATION] {snapshot['requests_consumed']}/{snapshot['authorized_requests']} requests, "
          f"{snapshot['characters_consumed']}/{snapshot['authorized_characters']} chars")


def _verify_elevenlabs(engine: ElevenLabsTTSEngine, chars: int) -> bool:
    _status(".env", Path(".env").is_file())
    _status("ELEVENLABS_API_KEY", bool(engine.config.api_key))
    _status("ELEVENLABS_VOICE_ID matches approved voice", engine.config.voice_id == APPROVED_VOICE_ID)
    _status("ELEVENLABS_MODEL_ID matches Flash v2.5", engine.config.model_id == "eleven_flash_v2_5")
    if not (engine.config.voice_id == APPROVED_VOICE_ID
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
    budget_path = _budget_path()
    state = _budget_snapshot(budget_path)
    _print_budget(state, budget_path)
    planned = _remaining_samples(state, args.single_sample, budget_path)
    planned_chars = sum(len(text) for _, text in planned)
    if not planned:
        print("[STOPPED] No unused sample fits within the cumulative approved budget")
        return 2
    if not _verify_elevenlabs(engine, planned_chars):
        return 2
    if args.preflight_only:
        allowance = _allowance_status(budget_path)
        print(f"[BUDGET] This run may send {len(planned)} request(s), {planned_chars} chars; "
              f"combined approved cap {allowance['authorized_requests']} requests/"
              f"{allowance['authorized_characters']} chars")
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    completed = 0
    for index, text in planned:
        try:
            _check_memory(args.provider)
        except RuntimeError as exc:
            print(f"[STOPPED] {exc}; no further TTS request sent")
            break
        try:
            state = _reserve_budget(budget_path, text, index)
        except RuntimeError as exc:
            print(f"[STOPPED] {exc}")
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
        _report_sample(index, len(text), result, engine.last_first_audio_seconds,
                       engine.last_playback_seconds, wall, wav_path)
    state = _budget_snapshot(budget_path)
    _print_budget(state, budget_path)
    print(f"[THIS RUN] successful TTS requests={completed}; attempted by client={engine.request_count}; "
          f"metadata GETs={engine.metadata_request_count}")
    return 0 if completed == len(planned) else 1


def _run_kokoro(args: argparse.Namespace,
                selected_samples: list[tuple[int, str]] | None = None) -> int:
    # Import the local adapter only in Kokoro or compare mode. The package exports
    # are also lazy so the ElevenLabs-only path never imports this module.
    from santa.tts.kokoro import KokoroTTSEngine

    engine = KokoroTTSEngine()
    load_seconds = engine.load()
    _check_local_runtime()
    print(f"[KOKORO] voice={engine.config.voice}; speed={engine.config.speed:.2f}x; "
          f"model_load={load_seconds:.3f}s")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    samples = selected_samples if selected_samples is not None else (
        [(1, SAMPLES[0])] if args.single_sample else list(enumerate(SAMPLES, 1))
    )
    for index, text in samples:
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
