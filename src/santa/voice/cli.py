"""Offline-first half-duplex voice loop for conversational Santa."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from ctypes import wintypes
from typing import Sequence

from santa.audio.capture import AudioCaptureError, list_input_devices
from santa.config import load_dotenv
from santa.dialogue.conversation import ConversationConfig, ConversationSession, SantaConversation
from santa.dialogue.engine import CancellationToken, GenerationCancelled, LLMConfig, LLMError, OllamaEngine
from santa.dialogue.resources import memory_status, require_memory
from santa.voice.pipeline import VoiceConversationPipeline, VoicePipelineError
from santa.voice.acknowledgements import AcknowledgementPlayer
from santa.voice.state import ConversationState, InvalidStateTransition
from santa.voice.workers import SequentialStageRunner, StageWorkerError
from santa.tts.request_budget import budget_path as remote_test_budget_path

PERFORMANCE_MIN_RAM_GIB = 6.5
PERFORMANCE_MIN_FREE_VRAM_MIB = 2560
SEQUENTIAL_QWEN_MIN_RAM_GIB = 3.5
STARTUP_EVENT_STAGES = {
    "creating_worker": "creating_speech_detection_worker",
    "worker_process_started": "worker_process_started",
    "worker_started": "worker_bootstrap_complete",
    "importing_vad_dependencies": "importing_vad_dependencies",
    "vad_dependencies_imported": "vad_dependencies_imported",
    "importing_onnxruntime": "importing_onnxruntime",
    "onnxruntime_imported": "onnxruntime_imported",
    "loading_cached_vad_model": "loading_cached_vad_model",
    "initializing_onnx_session": "initializing_onnx_session",
    "onnx_session_ready": "onnx_session_ready",
    "checking_vad_inference": "checking_vad_inference",
    "speech_detection_ready": "speech_detection_ready",
    "opening_microphone": "opening_microphone",
    "receiving_first_audio_block": "receiving_first_audio_block",
    "first_audio_block_received": "first_audio_block_received",
}


@dataclass(frozen=True)
class _LLMMetrics:
    total_seconds: float
    model_load_seconds: float | None
    first_token_seconds: float | None
    first_sentence_seconds: float | None
    generation_tokens_per_second: float | None
    min_available_ram_gib: float | None
    peak_vram_used_mib: int | None
    total_vram_mib: int | None


def _llm_config_for_execution(base: LLMConfig, *, performance_mode: bool) -> LLMConfig:
    """Keep Ollama's Qwen runner warm only in explicitly guarded performance mode."""
    return LLMConfig(
        endpoint=base.endpoint,
        model=base.model,
        context_size=base.context_size,
        max_generated_tokens=base.max_generated_tokens,
        temperature=base.temperature,
        timeout_seconds=base.timeout_seconds,
        keep_alive="5m" if performance_mode else "0",
    )


def _device(value: str | None) -> int | str | None:
    if not value or not value.strip():
        return None
    value = value.strip()
    return int(value) if value.isdecimal() else value


def _select_performance_mode(
    requested: str, tts_provider: str, available_ram_gib: float, gpu: tuple[int, int] | None,
) -> bool:
    """Keep Qwen resident only when both conservative RAM and VRAM headroom are met."""
    if requested == "performance" and tts_provider == "kokoro":
        raise ValueError("performance mode keeps Qwen resident for remote TTS; use auto or sequential with Kokoro")
    free_vram_mib = (gpu[1] - gpu[0]) if gpu else 0
    safe = (available_ram_gib >= PERFORMANCE_MIN_RAM_GIB
            and free_vram_mib >= PERFORMANCE_MIN_FREE_VRAM_MIB)
    if requested == "performance" and not safe:
        raise RuntimeError(
            f"performance mode requires at least {PERFORMANCE_MIN_RAM_GIB:.1f} GiB free RAM and "
            f"{PERFORMANCE_MIN_FREE_VRAM_MIB:,} MiB free VRAM; "
            f"current values are {available_ram_gib:.2f} GiB and {free_vram_mib} MiB"
        )
    return requested == "performance" or (
        requested == "auto" and tts_provider != "kokoro" and safe
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run local half-duplex Santa voice conversation")
    parser.add_argument("--input-device", default=os.environ.get("SANTA_AUDIO_INPUT_DEVICE"),
                        help="Microphone device ID or name")
    parser.add_argument("--output-device", default=os.environ.get("SANTA_AUDIO_OUTPUT_DEVICE"),
                        help="Speaker device ID or name")
    parser.add_argument("--language", choices=("en", "auto"),
                        default=os.environ.get("SANTA_ASR_LANGUAGE", "en"))
    parser.add_argument("--tts-provider", choices=("auto", "elevenlabs", "kokoro"),
                        default=os.environ.get("TTS_PROVIDER", "auto"),
                        help=("auto=ElevenLabs then Kokoro; elevenlabs=exclusive remote (never Kokoro); "
                              "kokoro=exclusive local"))
    parser.add_argument("--execution-mode", choices=("auto", "performance", "sequential"),
                        default=os.environ.get("SANTA_EXECUTION_MODE", "auto"),
                        help="auto selects resident Qwen only with 6.5 GiB RAM and 2560 MiB VRAM free")
    parser.add_argument("--wav", type=Path, help="Process one prerecorded WAV through VAD and the full pipeline")
    parser.add_argument("--once", action="store_true", help="Process one utterance then stop")
    parser.add_argument("--playback-tail", type=float,
                        default=float(os.environ.get("SANTA_AUDIO_PLAYBACK_TAIL_SECONDS", "0.4")),
                        help="Quiet wait after playback before reopening the microphone")
    parser.add_argument("--acknowledgements", action=argparse.BooleanOptionalAction,
                        default=os.environ.get("SANTA_ACKNOWLEDGEMENTS", "0").lower() in {"1", "true", "yes"},
                        help="Play a cached local acknowledgement on every third valid utterance")
    parser.add_argument("--mock-tts", action="store_true",
                        help="Stream silent mock PCM through the selected audio output; no network or ML TTS")
    parser.add_argument("--list-devices", action="store_true", help="List available microphones and speakers")
    parser.add_argument("--control-events", action="store_true", help=argparse.SUPPRESS)
    return parser


def _list_devices() -> int:
    print("Microphones:")
    try:
        for device in list_input_devices():
            print(f"  {device.index}: {device.name} ({device.host_api}); rates={device.supported_sample_rates}")
    except AudioCaptureError as exc:
        print(f"  unavailable: {exc}", file=sys.stderr)
    try:
        import sounddevice as sd
        print("Speakers:")
        host_apis = sd.query_hostapis()
        for index, device in enumerate(sd.query_devices()):
            if int(device["max_output_channels"]) > 0:
                host = host_apis[int(device["hostapi"])]["name"]
                print(f"  {index}: {device['name']} ({host}); default_rate={device['default_samplerate']}")
    except Exception as exc:
        print(f"Speakers unavailable: {exc}", file=sys.stderr)
    return 0


def _state_printer(state: ConversationState) -> None:
    print(f"[{state.value}]")


def _emit_control_event(enabled: bool, event_type: str, **values: object) -> None:
    if enabled:
        print("SANTA_EVENT " + json.dumps({"type": event_type, **values}, ensure_ascii=False),
              file=sys.stderr, flush=True)


def _generate(conversation: SantaConversation, text: str) -> tuple[str, _LLMMetrics]:
    require_memory(3.5)
    started = time.perf_counter()
    first_sentence: float | None = None
    parts: list[str] = []
    llm_model_load: float | None = None
    first_token: float | None = None
    token_rate: float | None = None
    cancellation = CancellationToken()
    monitor_stop = Event()
    memory_cancelled = Event()
    from santa.dialogue.resources import memory_status
    initial_memory = memory_status()
    minimum_ram: list[float] = [initial_memory.available_gib] if initial_memory else []
    gpu_samples: list[tuple[int, int]] = []
    initial_gpu = _gpu_memory_snapshot()
    if initial_gpu:
        gpu_samples.append(initial_gpu)
    last_gpu_sample = [time.perf_counter()]

    def monitor() -> None:
        while not monitor_stop.wait(0.2):
            try:
                from santa.dialogue.resources import memory_status
                status = memory_status()
                if status is None:
                    continue
                minimum_ram.append(status.available_gib)
                if status.available_gib < 2.5:
                    memory_cancelled.set()
                    cancellation.cancel()
                    return
                now = time.perf_counter()
                if now - last_gpu_sample[0] >= 1.0:
                    gpu = _gpu_memory_snapshot()
                    if gpu:
                        gpu_samples.append(gpu)
                    last_gpu_sample[0] = now
            except Exception:
                continue

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    print("[SANTA]: ", end="", flush=True)
    try:
        for event in conversation.stream_turn(text, cancellation=cancellation):
            if event.cancelled and not memory_cancelled.is_set():
                raise GenerationCancelled("Conversation was cancelled by reset or shutdown")
            if event.text:
                first_sentence = first_sentence or event.first_sentence_seconds or time.perf_counter() - started
                print(event.text, end=" ", flush=True)
                parts.append(event.text)
            if event.metrics is not None:
                llm_total = event.metrics.total_seconds
                llm_model_load = event.metrics.model_load_seconds
                first_token = event.metrics.first_token_seconds
                token_rate = event.metrics.generation_tokens_per_second
    finally:
        monitor_stop.set()
        monitor_thread.join(timeout=1.0)
    final_gpu = _gpu_memory_snapshot()
    if final_gpu:
        gpu_samples.append(final_gpu)
    print()
    if cancellation.cancelled:
        if memory_cancelled.is_set():
            raise LLMError("Available RAM fell below 2.5 GiB during Qwen inference; the request was cancelled")
        raise GenerationCancelled("Conversation was cancelled by reset or shutdown")
    response = " ".join(parts).strip()
    if not response:
        raise LLMError("Local conversation returned no safe response")
    return response, _LLMMetrics(
        total_seconds=locals().get("llm_total", time.perf_counter() - started),
        model_load_seconds=llm_model_load,
        first_token_seconds=first_token,
        first_sentence_seconds=first_sentence,
        generation_tokens_per_second=token_rate,
        min_available_ram_gib=min(minimum_ram) if minimum_ram else None,
        peak_vram_used_mib=max((used for used, _ in gpu_samples), default=None),
        total_vram_mib=max((total for _, total in gpu_samples), default=None),
    )


def _gpu_memory_snapshot() -> tuple[int, int] | None:
    """Read the first NVIDIA device's memory counters without adding dependencies."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2.0, check=True,
        )
        first = result.stdout.splitlines()[0]
        used, total = (int(value.strip()) for value in first.split(",", 1))
        return used, total
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def _command_listener(commands: queue.Queue[str], stop_requested: Event) -> None:
    while True:
        try:
            command = input("Type /reset to clear visitor memory, or /quit to stop: ").strip().lower()
        except (EOFError, OSError):
            return
        if command in {"/reset", "/quit"}:
            commands.put(command)
            if command == "/quit":
                stop_requested.set()
                return


class _ControlPipeReader:
    """Poll the dashboard's Windows stdin pipe without a competing reader thread."""

    def __init__(self, fd: int | None = None) -> None:
        self._fd = sys.stdin.fileno() if fd is None else fd
        self._pending = bytearray()
        self._commands: list[str] = []
        self._kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
        self._kernel.PeekNamedPipe.argtypes = (
            wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
            ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
        )
        self._kernel.PeekNamedPipe.restype = wintypes.BOOL

    def read_command(self) -> str | None:
        if self._commands:
            return self._commands.pop(0)
        available = wintypes.DWORD()
        handle = wintypes.HANDLE(__import__("msvcrt").get_osfhandle(self._fd))
        if not self._kernel.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
            # Closed dashboard stdin behaves as a graceful quit request.
            if ctypes.get_last_error() in {6, 109, 232}:
                return "/quit"
            return None
        if not available.value:
            return None
        try:
            self._pending.extend(os.read(self._fd, min(int(available.value), 4096)))
        except (OSError, BlockingIOError):
            return None
        self._parse_pending()
        return self._commands.pop(0) if self._commands else None

    def _parse_pending(self) -> None:
        while b"\n" in self._pending:
            raw, _, remainder = self._pending.partition(b"\n")
            self._pending = bytearray(remainder)
            command = raw.decode("utf-8", errors="ignore").strip().lower()
            if command in {"/reset", "/quit"}:
                self._commands.append(command)


def _print_metrics(metrics) -> None:
    def duration(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}s"

    print(
        "[TIMING] "
        f"endpoint={metrics.endpoint_seconds:.2f}s vad-load={metrics.vad_load_seconds:.2f}s "
        f"asr-load={metrics.asr_load_seconds:.2f}s asr={metrics.transcription_seconds:.2f}s "
        f"llm-load={metrics.llm_model_load_seconds} llm={metrics.llm_seconds:.2f}s "
        f"llm-first-token={duration(metrics.llm_first_token_seconds)} "
        f"first-safe-sentence={duration(metrics.llm_first_sentence_seconds)} "
        f"llm-tokens/s={metrics.llm_generation_tokens_per_second} "
        f"tts-load={metrics.tts_load_seconds:.2f}s synth={metrics.synthesis_seconds:.2f}s "
        f"playback={metrics.playback_seconds:.2f}s audio={metrics.audio_seconds:.2f}s "
        f"tts-provider={metrics.tts_provider} first-audio={duration(metrics.tts_first_audio_seconds)} "
        f"audio-api-submit={duration(metrics.audio_api_submit_seconds)} "
        f"audio-api-call={duration(metrics.audio_api_call_seconds)} "
        f"playback-complete={duration(metrics.playback_completion_seconds)} "
        f"speech-end-to-audio-api-submit={duration(metrics.end_to_end_to_audio_api_submit_seconds)} "
        f"ack-playback={duration(metrics.acknowledgement_seconds)} "
        f"ack-overlap-LLM={duration(metrics.acknowledgement_overlap_with_llm_seconds)} "
        f"ack-wait-after-LLM={duration(metrics.acknowledgement_wait_after_llm_seconds)} "
        f"api-requests={metrics.tts_api_request_count} characters-sent={metrics.tts_characters_sent} "
        f"fallback={metrics.tts_fallback_reason or 'no'} "
        f"tts-worker-startup={duration(metrics.tts_worker_startup_seconds)} "
        f"tts-worker-overhead={duration(metrics.tts_worker_overhead_seconds)} "
        f"tts-worker-roundtrip={duration(metrics.tts_worker_roundtrip_seconds)} "
        f"tts-imports={duration(metrics.tts_import_seconds)} "
        f"kokoro-dependency-imports={duration(metrics.tts_dependency_import_seconds)} "
        f"kokoro-pipeline-setup={duration(metrics.tts_pipeline_setup_seconds)} "
        f"tts-synthesis-call={duration(metrics.tts_synthesis_call_seconds)} "
        f"RTF={metrics.real_time_factor:.3f} turn={metrics.total_seconds:.2f}s "
        f"min-free-RAM={metrics.min_available_ram_gib if metrics.min_available_ram_gib is not None else 'n/a'} GiB"
    )
    for name, value in (("VAD", metrics.vad_process_peak_bytes),
                        ("ASR", metrics.asr_process_peak_bytes),
                        ("TTS", metrics.tts_process_peak_bytes)):
        if value:
            print(f"[PROCESS RAM] {name} worker peak={value / 1024**2:.0f} MiB working set")
    ram = memory_status()
    if ram:
        print(f"[SYSTEM] RAM available now={ram.available_gib:.2f}/{ram.total_gib:.2f} GiB; "
              f"turn minimum={metrics.min_available_ram_gib if metrics.min_available_ram_gib is not None else 'n/a'} GiB")
    gpu_now = _gpu_memory_snapshot()
    if gpu_now:
        peak = (f"sampled peak during Qwen={metrics.peak_vram_used_mib}/"
                f"{metrics.total_vram_mib} MiB; ") if metrics.peak_vram_used_mib is not None else ""
        print(f"[SYSTEM] VRAM {peak}now={gpu_now[0]}/{gpu_now[1]} MiB")
    else:
        print("[SYSTEM] VRAM unavailable (nvidia-smi not found or no supported NVIDIA device)")


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv()
    args = _parser().parse_args(argv)
    if args.list_devices:
        return _list_devices()
    if args.playback_tail < 0:
        raise ValueError("playback-tail must be zero or greater")
    if args.once and args.wav is None:
        raise ValueError("--once requires --wav; live mode runs until Ctrl+C or /quit")
    if args.wav is not None and not args.wav.is_file():
        raise ValueError(f"WAV file does not exist: {args.wav}")

    startup_started = time.perf_counter()
    commands: queue.Queue[str] = queue.Queue()
    stop_requested = Event()
    command_reader_started = Event()
    control_pipe = _ControlPipeReader() if args.control_events and os.name == "nt" else None

    def start_command_reader() -> None:
        if not args.once and not args.control_events and not command_reader_started.is_set():
            command_reader_started.set()
            threading.Thread(target=_command_listener, args=(commands, stop_requested),
                             daemon=True, name="santa-control-reader").start()
    _emit_control_event(args.control_events, "startup_stage", stage="checking_system_resources",
                        elapsed_seconds=time.perf_counter() - startup_started)

    initial_memory = memory_status()
    if initial_memory is None:
        raise RuntimeError("Cannot read available RAM; refusing to select a voice execution mode")
    selected_provider = "auto" if args.mock_tts else args.tts_provider
    performance_mode = _select_performance_mode(
        args.execution_mode, selected_provider, initial_memory.available_gib, _gpu_memory_snapshot()
    )
    if performance_mode:
        require_memory(PERFORMANCE_MIN_RAM_GIB)  # unchanged conservative combined preflight
    else:
        require_memory(SEQUENTIAL_QWEN_MIN_RAM_GIB)  # sequential Qwen stage preflight
    engine_config = _llm_config_for_execution(
        LLMConfig.from_environment(), performance_mode=performance_mode
    )
    engine = OllamaEngine(engine_config)
    try:
        _emit_control_event(args.control_events, "startup_stage", stage="checking_local_qwen",
                            elapsed_seconds=time.perf_counter() - startup_started)
        if not engine.check_model_available():
            print(f"Local Ollama model {engine_config.model!r} is not installed", file=sys.stderr)
            return 2
    except LLMError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if stop_requested.is_set():
        return 0
    if control_pipe and control_pipe.read_command() == "/quit":
        return 0

    session = ConversationSession(ConversationConfig.from_environment(
        context_size=engine_config.context_size,
        max_generated_tokens=engine_config.max_generated_tokens,
    ))
    conversation = SantaConversation(engine, session=session)
    runner = SequentialStageRunner(
        input_device=_device(args.input_device),
        output_device=_device(args.output_device),
        language=None if args.language == "auto" else args.language,
        tts_provider=args.tts_provider if not args.mock_tts else "kokoro",
        request_budget_path=(None if args.mock_tts or args.tts_provider == "kokoro"
                             else remote_test_budget_path()),
        preflight_remote=(not args.mock_tts and args.tts_provider != "kokoro"),
        before_local_fallback=engine.unload if performance_mode else None,
        service_unavailable_wav=(Path(os.environ["SANTA_TTS_UNAVAILABLE_WAV"])
                                  if os.environ.get("SANTA_TTS_UNAVAILABLE_WAV") else None),
        input_gain=float(os.environ.get("SANTA_AUDIO_INPUT_GAIN", "1.0")),
        vad_threshold=float(os.environ.get("SANTA_VAD_THRESHOLD", "0.5")),
        vad_silence_ms=int(os.environ.get("SANTA_VAD_SILENCE_MS", "600")),
        vad_min_speech_ms=int(os.environ.get("SANTA_VAD_MIN_SPEECH_MS", "250")),
        vad_max_utterance_ms=int(os.environ.get("SANTA_VAD_MAX_UTTERANCE_MS", "15000")),
    )
    ack_dir = Path(os.environ.get(
        "SANTA_ACKNOWLEDGEMENT_DIR", str(Path(__file__).resolve().parents[3] / ".cache" / "acknowledgements")
    ))
    acknowledgement_player = AcknowledgementPlayer(
        ack_dir, output_device=_device(args.output_device),
        every_n_valid_turns=int(os.environ.get("SANTA_ACKNOWLEDGEMENT_INTERVAL", "3")),
    ) if args.acknowledgements else None
    mode_label = ("performance (Qwen resident; mocked silent PCM, no network)" if args.mock_tts
                  else ("performance (Qwen resident; ElevenLabs exclusive, no Kokoro fallback)"
                        if args.tts_provider == "elevenlabs" else
                        "performance (Qwen resident; unload before Kokoro fallback)")
                  if performance_mode else "sequential (unload each turn)")
    print(f"[MODE] {mode_label}")

    def mock_speak(_text: str, on_submit) -> dict[str, float | int | str]:
        from santa.tts.mock_stream import speak_mock_stream

        return speak_mock_stream(output_device=_device(args.output_device), on_audio_handoff=on_submit)

    readiness = {"sent": False}

    def state_changed(state: ConversationState) -> None:
        # Keep the dashboard in INITIALIZING until the selected input is actually open.
        if state == ConversationState.LISTENING and not readiness["sent"]:
            return
        _state_printer(state)
        _emit_control_event(args.control_events, "state", state=state.value)

    def listening_event(event: str) -> None:
        if event == "input_ready" and not readiness["sent"]:
            pipeline.mark_ready()
            readiness["sent"] = True
            print("[READY] Microphone is open. Speak naturally; Ctrl+C stops.", flush=True)
            _emit_control_event(
                args.control_events, "ready", provider=args.tts_provider,
                startup_elapsed_seconds=runner.startup_stage_timings.get("input_ready"),
            )
        elif event in STARTUP_EVENT_STAGES and not readiness["sent"]:
            if event == "speech_detection_ready":
                # Dashboard control uses nonblocking pipe polling; standalone CLI
                # starts its blocking console reader only after VAD initialization.
                start_command_reader()
            stage = STARTUP_EVENT_STAGES[event]
            elapsed_key = "worker_process_creation" if event == "worker_process_started" else event
            _emit_control_event(
                args.control_events, "startup_stage", stage=stage,
                elapsed_seconds=runner.startup_stage_timings.get(elapsed_key),
            )
        elif event == "speech_detected" and pipeline.state == ConversationState.LISTENING:
            pipeline.machine.transition(ConversationState.SPEECH_DETECTED)

    pipeline = VoiceConversationPipeline(
        conversation,
        transcribe=runner.transcribe,
        generate=lambda text: _generate(conversation, text),
        speak=mock_speak if args.mock_tts else runner.speak,
        playback_tail_seconds=args.playback_tail,
        on_state=state_changed,
        on_transcript=lambda text: (print(f"[VISITOR]: {text}"),
                                    _emit_control_event(args.control_events, "transcript", text=text)),
        on_transcription=lambda result: _emit_control_event(
            args.control_events, "transcription_diagnostics",
            inference_seconds=float(getattr(result, "processing_seconds", 0.0)),
            audio_seconds=float(getattr(result, "audio_seconds", 0.0)),
            language_probability=getattr(result, "language_probability", None),
            has_text=bool(str(getattr(result, "text", "")).strip()),
            rejection_reason=getattr(result, "rejected_reason", None),
        ),
        on_response=lambda text: _emit_control_event(args.control_events, "response", text=text),
        on_rejection=lambda reason: (
            print(f"[AUDIO REJECTED]: {reason}"),
            _emit_control_event(args.control_events, "audio_rejected", reason=reason),
        ),
        start_acknowledgement=(acknowledgement_player.start_for_valid_turn
                               if acknowledgement_player else None),
    )
    pipeline.start()
    welcome_wav = os.environ.get("SANTA_WELCOME_WAV")
    if welcome_wav and Path(welcome_wav).is_file():
        from santa.voice.failure_audio import play_cached_service_notice
        play_cached_service_notice(
            Path(welcome_wav), output_device=_device(args.output_device),
        )
        if pipeline.state == ConversationState.SPEAKING:
            pipeline.machine.transition(ConversationState.LISTENING)
    _emit_control_event(args.control_events, "startup_stage", stage="starting_speech_detection",
                        elapsed_seconds=time.perf_counter() - startup_started)
    utterance_number = 0
    if args.mock_tts:
        print("[MOCK TTS] Streaming silent PCM to the output device; no ElevenLabs request or TTS model is used.")

    try:
        while pipeline.state != ConversationState.STOPPED:
            if stop_requested.is_set():
                pipeline.stop()
                break
            try:
                while True:
                    command = commands.get_nowait()
                    if command == "/reset":
                        print("[SESSION RESET]")
                        _emit_control_event(args.control_events, "reset")
                    elif command == "/quit":
                        break
            except queue.Empty:
                pass
            if pipeline.state == ConversationState.STOPPED:
                break
            try:
                def poll_commands() -> str | None:
                    if stop_requested.is_set():
                        return "quit"
                    command = control_pipe.read_command() if control_pipe else None
                    if command == "/quit":
                        stop_requested.set()
                        return "quit"
                    if command == "/reset":
                        print("[SESSION RESET]")
                        _emit_control_event(args.control_events, "reset")
                        return "reset"
                    try:
                        command = commands.get_nowait()
                    except queue.Empty:
                        return None
                    if command == "/reset":
                        print("[SESSION RESET]")
                        _emit_control_event(args.control_events, "reset")
                        return "reset"
                    return "quit"

                listening = runner.listen_once(
                    wav=args.wav, on_event=listening_event,
                    on_poll=None if args.wav else poll_commands,
                    on_level=lambda rms, peak: _emit_control_event(
                        args.control_events, "audio_level", rms=rms, peak=peak
                    ),
                )
                if "control" in listening:
                    if listening["control"] == "quit" or stop_requested.is_set():
                        pipeline.stop()
                        break
                    if listening["control"] == "reset":
                        pipeline.reset_session()
                    continue
                utterance_number += 1
                print(f"[ENDPOINT] silence-end={listening['endpoint_seconds']:.3f}s "
                      f"vad-load={listening['vad_load_seconds']:.2f}s")
                _emit_control_event(
                    args.control_events, "utterance_diagnostics",
                    **listening.get("audio_diagnostics", {}),
                    endpoint_seconds=float(listening["endpoint_seconds"]),
                    truncated=bool(listening.get("truncated", False)),
                    sample_rate=16_000,
                    minimum_rms=float(os.environ.get("SANTA_ASR_MIN_RMS", "0.002")),
                    gain=float(os.environ.get("SANTA_AUDIO_INPUT_GAIN", "1.0")),
                )
                processed = pipeline.accept_utterance(
                    str(utterance_number), listening["audio"],
                    endpoint_seconds=listening["endpoint_seconds"],
                    vad_load_seconds=listening["vad_load_seconds"],
                    minimum_available_ram_gib=runner.minimum_available_gib,
                    vad_process_peak_bytes=listening.get("process_memory_peak_bytes"),
                )
                if processed:
                    _visitor, _response, metrics = processed
                    _print_metrics(metrics)
                    _emit_control_event(
                        args.control_events, "turn", visitor=_visitor, response=_response,
                        latency_seconds=metrics.total_seconds, provider=metrics.tts_provider,
                        metrics={name: getattr(metrics, name) for name in (
                            "endpoint_seconds", "vad_load_seconds", "asr_load_seconds", "transcription_seconds",
                            "llm_first_token_seconds", "llm_seconds", "tts_first_audio_seconds", "synthesis_seconds",
                            "audio_api_submit_seconds", "playback_seconds", "end_to_end_to_audio_api_submit_seconds",
                            "total_seconds",
                        )},
                    )
                if args.once:
                    pipeline.stop()
            except (StageWorkerError, VoicePipelineError, InvalidStateTransition) as exc:
                print(f"[RECOVERY]: {exc}", file=sys.stderr)
                _emit_control_event(args.control_events, "error", message=str(exc))
                if not readiness["sent"]:
                    message = f"Santa could not initialize speech input: {exc}"
                    _emit_control_event(args.control_events, "startup_failed", message=message)
                    print(message, file=sys.stderr, flush=True)
                    pipeline.stop()
                    return 3
                if pipeline.state != ConversationState.RECOVERING:
                    try:
                        pipeline.report_stage_error(exc)
                    except VoicePipelineError:
                        pass
                if pipeline.consecutive_errors >= 3:
                    pipeline.recover(stop=True)
                    print("[STOPPED] Three consecutive stage errors; restart after checking devices/models.",
                          file=sys.stderr)
                else:
                    pipeline.recover()
                    time.sleep(min(0.5 * 2 ** (pipeline.consecutive_errors - 1), 4.0))
                if args.once:
                    pipeline.stop()
    except KeyboardInterrupt:
        print("\n[STOPPING]")
    finally:
        if pipeline.state != ConversationState.STOPPED:
            pipeline.stop()
        if performance_mode:
            try:
                engine.unload()
            except LLMError as exc:
                print(f"[SHUTDOWN] Ollama model unload failed; configured keep-alive will release it: {exc}",
                      file=sys.stderr)
    return 0
