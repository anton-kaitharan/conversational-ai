"""Short-lived, process-isolated model stages for constrained-memory operation."""

from __future__ import annotations

import multiprocessing as mp
import os
import queue
import time
import logging
import threading
from dataclasses import dataclass, field as dataclass_field
from pathlib import Path
from typing import Any, Callable

from santa.dialogue.resources import memory_status

_LOGGER = logging.getLogger(__name__)


RUNTIME_FLOOR_GIB = 2.5
STAGE_PREFLIGHT_GIB = {"listen": 3.0, "transcribe": 3.0, "speak": 4.0}
LISTEN_INITIALIZATION_TIMEOUT_SECONDS = 60.0


class StageWorkerError(RuntimeError):
    """A process-isolated model stage could not complete safely."""


def _available_gib() -> float:
    status = memory_status()
    if status is None:
        raise StageWorkerError("Cannot read available physical RAM; refusing to start a model stage")
    return status.available_gib


def _process_working_set() -> tuple[int | None, int | None]:
    if os.name != "nt":
        return None, None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    values = Counters()
    values.cb = ctypes.sizeof(values)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(values), values.cb):
        return None, None
    return int(values.WorkingSetSize), int(values.PeakWorkingSetSize)


def _emit_startup_event(output: Any, payload: dict[str, Any], value: str) -> None:
    requested_at = payload.get("_worker_start_requested_at")
    elapsed = (max(0.0, time.perf_counter() - float(requested_at))
               if isinstance(requested_at, (int, float)) else None)
    message = {"kind": "event", "value": value}
    if elapsed is not None:
        message["elapsed_seconds"] = elapsed
    output.put(message)


def _worker_entry(output: Any, stage: str, payload: dict[str, Any]) -> None:
    try:
        worker_started = time.perf_counter()
        _emit_startup_event(output, payload, "worker_started")
        from santa.dialogue.resources import require_memory

        require_memory(STAGE_PREFLIGHT_GIB[stage])
        if stage == "listen":
            result = _listen_worker(output, payload)
        elif stage == "transcribe":
            result = _transcribe_worker(payload)
        elif stage == "speak":
            result = _speak_worker(output, payload)
        else:
            raise ValueError(f"Unknown voice worker stage {stage!r}")
        if isinstance(result, dict):
            result["worker_elapsed_seconds"] = time.perf_counter() - worker_started
        output.put({"kind": "result", "value": result})
    except BaseException as exc:
        output.put({"kind": "error", "value": f"{type(exc).__name__}: {exc}"})


def _listen_worker(output: Any, payload: dict[str, Any]) -> dict[str, Any]:
    _emit_startup_event(output, payload, "importing_vad_dependencies")
    import numpy as np
    from santa.audio.capture import MicrophoneCapture, resample_mono
    from santa.vad.segmenter import SileroOnnxModel, UtteranceSegmenter
    _emit_startup_event(output, payload, "vad_dependencies_imported")

    memory_before = _available_gib()
    started = time.perf_counter()
    vad = SileroOnnxModel(on_stage=lambda stage: _emit_startup_event(output, payload, stage))
    vad_load = time.perf_counter() - started
    inference_started = time.perf_counter()
    _emit_startup_event(output, payload, "checking_vad_inference")
    vad.probability(np.zeros(512, dtype=np.float32))
    vad.reset()
    _emit_startup_event(output, payload, "speech_detection_ready")
    vad_inference_seconds = time.perf_counter() - inference_started
    memory_after_load = _available_gib()
    _, vad_peak = _process_working_set()
    segmenter = UtteranceSegmenter(
        vad,
        threshold=float(payload.get("vad_threshold", 0.5)),
        silence_ms=int(payload.get("vad_silence_ms", 600)),
        min_speech_ms=int(payload.get("vad_min_speech_ms", 250)),
        max_utterance_ms=int(payload.get("vad_max_utterance_ms", 15_000)),
    )
    last_level_event = 0.0
    source_sample_rate, source_channels = 16_000, 1

    def consume(block: Any, raw_block: Any | None = None) -> dict[str, Any] | None:
        nonlocal last_level_event
        now = time.monotonic()
        if now - last_level_event >= 0.2:
            level = np.asarray(block, dtype=np.float32)
            rms = float(np.sqrt(np.mean(np.square(level, dtype=np.float64)))) if level.size else 0.0
            peak = float(np.max(np.abs(level))) if level.size else 0.0
            output.put({"kind": "event", "value": "audio_level", "rms": rms, "peak": peak})
            last_level_event = now
        before = segmenter.speech_start_count
        raw_block = block if raw_block is None else raw_block
        utterances = segmenter.process(block, raw_samples=raw_block)
        if segmenter.speech_start_count > before:
            output.put({"kind": "event", "value": "speech_detected"})
        if utterances:
            item = utterances[0]
            raw_audio = item.audio if item.raw_audio is None else item.raw_audio
            return {
                "audio": item.audio,
                "audio_diagnostics": {
                    "raw_rms": float(np.sqrt(np.mean(np.square(raw_audio, dtype=np.float64)))) if raw_audio.size else 0.0,
                    "raw_peak": float(np.max(np.abs(raw_audio))) if raw_audio.size else 0.0,
                    "rms_after_gain": float(np.sqrt(np.mean(np.square(item.audio, dtype=np.float64)))) if item.audio.size else 0.0,
                    "peak_after_gain": float(np.max(np.abs(item.audio))) if item.audio.size else 0.0,
                    "raw_clipping_percent": float(np.count_nonzero(np.abs(raw_audio) >= 0.999) * 100 / raw_audio.size) if raw_audio.size else 0.0,
                    "clipping_percent": float(np.count_nonzero(np.abs(item.audio) >= 0.999) * 100 / item.audio.size) if item.audio.size else 0.0,
                    "speech_duration_seconds": item.speech_frames * 512 / 16_000,
                    "finalized_audio_seconds": item.audio.size / 16_000,
                    "sample_count": int(item.audio.size),
                    "vad_confidence": item.vad_confidence,
                    "source_rate": source_sample_rate,
                    "source_channels": source_channels,
                    "channels_after_mix": 1,
                },
                "endpoint_seconds": item.endpoint_latency_seconds,
                "truncated": item.truncated,
                "vad_load_seconds": vad_load,
                "vad_warm_inference_seconds": vad_inference_seconds,
                "available_ram_before_gib": memory_before,
                "available_ram_after_vad_load_gib": memory_after_load,
                "process_memory_peak_bytes": vad_peak,
            }
        return None

    wav = payload.get("wav")
    if wav:
        import soundfile as sf

        output.put({"kind": "event", "value": "input_ready"})
        samples, rate = sf.read(str(wav), dtype="float32", always_2d=True)
        mono = samples.mean(axis=1, dtype=np.float32)
        data = resample_mono(mono, int(rate), 16_000)
        pad = np.zeros(16_000, dtype=np.float32)
        data = np.concatenate((data, pad))
        frame = 512 * 20
        for offset in range(0, data.size, frame):
            result = consume(data[offset:offset + frame])
            if result:
                return result
        raise StageWorkerError("No speech was found in the supplied WAV")

    _emit_startup_event(output, payload, "opening_microphone")
    with MicrophoneCapture(device=payload.get("input_device"),
                           gain=float(payload.get("input_gain", 1.0))) as capture:
        source_sample_rate, source_channels = capture.source_rate, capture.channels
        _emit_startup_event(output, payload, "receiving_first_audio_block")
        input_ready = False
        while True:
            try:
                block, raw_block, _block_diagnostics = capture.read_with_diagnostics(timeout=0.25)
            except TimeoutError:
                continue
            if not input_ready:
                _emit_startup_event(output, payload, "first_audio_block_received")
                _emit_startup_event(output, payload, "input_ready")
                input_ready = True
            result = consume(block, raw_block)
            if result:
                result["dropped_blocks"] = capture.dropped_blocks
                return result


def _transcribe_worker(payload: dict[str, Any]) -> dict[str, Any]:
    import numpy as np
    from santa.asr.engine import FasterWhisperConfig, FasterWhisperEngine

    config = FasterWhisperConfig.from_environment()
    engine = FasterWhisperEngine(config)
    available_before = _available_gib()
    result = engine.transcribe(
        np.asarray(payload["audio"], dtype=np.float32),
        language=payload.get("language", "en"),
    )
    return {
        "text": result.text,
        "language": result.language,
        "language_probability": result.language_probability,
        "processing_seconds": result.processing_seconds,
        "audio_seconds": result.audio_seconds,
        "real_time_factor": result.real_time_factor,
        "rejected_reason": result.rejected_reason,
        "model_load_seconds": engine.model_load_seconds,
        "process_memory_peak_bytes": result.process_memory_peak_bytes,
        "available_ram_before_gib": available_before,
        "available_ram_after_gib": _available_gib(),
    }


def _speak_worker(output: Any, payload: dict[str, Any]) -> dict[str, float]:
    import_started = time.perf_counter()
    from santa.tts.kokoro import KokoroTTSEngine, TTSConfig
    import_seconds = time.perf_counter() - import_started

    config_started = time.perf_counter()
    config = TTSConfig.from_environment()
    if payload.get("output_device") is not None:
        config = TTSConfig(
            voice=config.voice,
            speed=config.speed,
            output_device=payload["output_device"],
            device=config.device,
            cache_dir=config.cache_dir,
        )
    config_seconds = time.perf_counter() - config_started
    available_before = _available_gib()
    engine_started = time.perf_counter()
    engine = KokoroTTSEngine(config)
    engine_construct_seconds = time.perf_counter() - engine_started
    synthesis_call_started = time.perf_counter()
    result = engine.synthesize(payload["text"])
    synthesis_call_seconds = time.perf_counter() - synthesis_call_started
    available_after_load = _available_gib()
    started = time.perf_counter()
    if payload.get("play_audio", True):
        output.put({"kind": "event", "value": "audio_api_submit"})
        audio_api_started = time.perf_counter()
        engine.play(result)
        audio_api_call_seconds = time.perf_counter() - audio_api_started
    else:
        audio_api_call_seconds = 0.0
    return {
        "load_seconds": result.metrics.model_load_seconds,
        "synthesis_seconds": result.metrics.synthesis_seconds,
        "synthesis_call_seconds": synthesis_call_seconds,
        "import_seconds": import_seconds,
        "dependency_import_seconds": engine.dependency_import_seconds,
        "pipeline_setup_seconds": engine.pipeline_setup_seconds,
        "config_seconds": config_seconds,
        "engine_construct_seconds": engine_construct_seconds,
        "playback_seconds": time.perf_counter() - started,
        "audio_api_call_seconds": audio_api_call_seconds,
        "audio_seconds": result.audio_seconds,
        "real_time_factor": result.metrics.real_time_factor,
        "process_memory_peak_bytes": float(result.metrics.process_memory_peak_bytes or 0),
        "available_ram_before_gib": available_before,
        "available_ram_after_model_gib": available_after_load,
        "available_ram_after_playback_gib": _available_gib(),
    }


@dataclass
class SequentialStageRunner:
    """Run one heavyweight stage at a time and release it by exiting its process."""

    input_device: int | str | None = None
    output_device: int | str | None = None
    language: str | None = "en"
    runtime_floor_gib: float = RUNTIME_FLOOR_GIB
    poll_seconds: float = 0.2
    minimum_available_gib: float | None = None
    _hybrid_tts: Any | None = None
    tts_provider: str | None = None
    request_budget_path: Path | None = None
    preflight_remote: bool = False
    input_gain: float = 1.0
    vad_threshold: float = 0.5
    vad_silence_ms: int = 600
    vad_min_speech_ms: int = 250
    vad_max_utterance_ms: int = 15_000
    before_local_fallback: Callable[[], None] | None = None
    play_audio: bool = True
    service_unavailable_wav: Path | None = None
    _playback_cancelled: threading.Event = dataclass_field(default_factory=threading.Event, repr=False)
    _stage_cancelled: threading.Event = dataclass_field(default_factory=threading.Event, repr=False)
    _active_process: Any | None = None
    _active_stage: str | None = None
    _active_lock: Any = dataclass_field(default_factory=threading.RLock, repr=False)
    startup_stage_timings: dict[str, float] = dataclass_field(default_factory=dict)

    def cancel_current_stage(self) -> None:
        """Stop an active isolated worker promptly after reset or shutdown."""
        self._stage_cancelled.set()
        with self._active_lock:
            process = self._active_process
        if process is not None and process.is_alive():
            process.terminate()

    def cancel_playback(self) -> None:
        self._playback_cancelled.set()
        if self._hybrid_tts is not None:
            self._hybrid_tts.cancel()
        self.cancel_current_stage()

    def _run(self, stage: str, payload: dict[str, Any],
             on_event: Callable[[str], None] | None = None,
             on_poll: Callable[[], str | None] | None = None,
             *, on_level: Callable[[float, float], None] | None = None) -> Any:
        available = _available_gib()
        minimum = STAGE_PREFLIGHT_GIB[stage]
        if available < minimum:
            raise StageWorkerError(
                f"{stage} stage needs {minimum:.1f} GiB free RAM before model load; "
                f"only {available:.2f} GiB is available"
            )
        context = mp.get_context("spawn")
        output = context.Queue(maxsize=4)
        parent_started = time.perf_counter()
        if stage == "listen":
            self.startup_stage_timings = {}
            self.startup_stage_timings["creating_worker"] = 0.0
            if on_event:
                on_event("creating_worker")
        payload = dict(payload)
        payload["_worker_start_requested_at"] = parent_started
        process = context.Process(target=_worker_entry, args=(output, stage, payload), daemon=True)
        self._stage_cancelled.clear()
        process_start_started = time.perf_counter()
        try:
            process.start()
        except BaseException as exc:
            output.close()
            output.join_thread()
            raise StageWorkerError(
                f"Unable to create the {stage} worker process: {type(exc).__name__}: {exc}"
            ) from exc
        process_creation_seconds = time.perf_counter() - process_start_started
        if stage == "listen":
            self.startup_stage_timings["worker_process_creation"] = process_creation_seconds
            if on_event:
                on_event("worker_process_started")
        with self._active_lock:
            self._active_process, self._active_stage = process, stage
        self.minimum_available_gib = min(self.minimum_available_gib or available, available)
        result = None
        finished = False
        worker_startup_seconds: float | None = None
        try:
            result_deadline: float | None = None
            listen_ready = False
            while not finished:
                if (stage == "listen" and not listen_ready
                        and time.perf_counter() - parent_started > LISTEN_INITIALIZATION_TIMEOUT_SECONDS):
                    process.terminate()
                    process.join(timeout=5)
                    raise StageWorkerError(
                        f"Microphone/VAD initialization timed out after "
                        f"{LISTEN_INITIALIZATION_TIMEOUT_SECONDS:.0f} seconds; "
                        f"worker exit code {process.exitcode}; check the selected input device and audio driver"
                    )
                if self._stage_cancelled.is_set():
                    process.terminate()
                    process.join(timeout=5)
                    return {"control": "cancelled"}
                if stage == "speak" and self._playback_cancelled.is_set():
                    process.terminate()
                    process.join(timeout=5)
                    return {"control": "cancelled"}
                available_now = _available_gib()
                self.minimum_available_gib = min(self.minimum_available_gib or available_now, available_now)
                if available_now < self.runtime_floor_gib:
                    process.terminate()
                    process.join(timeout=5)
                    raise StageWorkerError(
                        f"Available RAM fell to {available_now:.2f} GiB, below the "
                        f"{self.runtime_floor_gib:.1f} GiB runtime safety floor; "
                        f"the {stage} worker was stopped"
                    )
                if on_poll:
                    control = on_poll()
                    if control:
                        process.terminate()
                        process.join(timeout=5)
                        return {"control": control}
                try:
                    message = output.get(timeout=self.poll_seconds)
                except queue.Empty:
                    if not process.is_alive():
                        if result_deadline is None:
                            result_deadline = time.perf_counter() + 2.0
                        elif time.perf_counter() >= result_deadline:
                            break
                    continue
                if message["kind"] == "event":
                    elapsed = message.get("elapsed_seconds")
                    if (stage == "listen" and isinstance(elapsed, (int, float))
                            and not isinstance(elapsed, bool) and elapsed >= 0):
                        self.startup_stage_timings[str(message["value"])] = float(elapsed)
                    if message["value"] == "input_ready":
                        listen_ready = True
                    if message["value"] == "worker_started":
                        worker_startup_seconds = time.perf_counter() - parent_started
                    if message["value"] == "audio_level" and on_level:
                        on_level(float(message.get("rms", 0.0)), float(message.get("peak", 0.0)))
                    elif on_event:
                        on_event(str(message["value"]))
                elif message["kind"] == "error":
                    process.join(timeout=2)
                    raise StageWorkerError(
                        f"{stage} worker failed (exit code {process.exitcode}): {message['value']}"
                    )
                else:
                    result = message["value"]
                    if isinstance(result, dict):
                        roundtrip = time.perf_counter() - parent_started
                        worker_elapsed = float(result.get("worker_elapsed_seconds", 0.0))
                        result["worker_roundtrip_seconds"] = roundtrip
                        result["worker_startup_seconds"] = worker_startup_seconds
                        result["worker_overhead_seconds"] = max(0.0, roundtrip - worker_elapsed)
                    finished = True
            process.join(timeout=5)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            if process.exitcode not in (0, None):
                raise StageWorkerError(f"{stage} worker exited with code {process.exitcode}")
            if not finished:
                raise StageWorkerError(f"{stage} worker exited without returning a result")
            return result
        finally:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            output.close()
            output.join_thread()
            with self._active_lock:
                if self._active_process is process:
                    self._active_process, self._active_stage = None, None

    def listen_once(self, *, wav: Path | None = None,
                    on_event: Callable[[str], None] | None = None,
                    on_poll: Callable[[], str | None] | None = None,
                    on_level: Callable[[float, float], None] | None = None) -> dict[str, Any]:
        return self._run("listen", {
            "input_device": self.input_device,
            "wav": str(wav.resolve()) if wav else None,
            "input_gain": self.input_gain,
            "vad_threshold": self.vad_threshold,
            "vad_silence_ms": self.vad_silence_ms,
            "vad_min_speech_ms": self.vad_min_speech_ms,
            "vad_max_utterance_ms": self.vad_max_utterance_ms,
        }, on_event, on_poll, on_level=on_level)

    def transcribe(self, audio: Any) -> Any:
        from types import SimpleNamespace

        result = self._run("transcribe", {"audio": audio, "language": self.language})
        if result.get("control") == "cancelled":
            return SimpleNamespace(text="", rejected_reason="cancelled")
        return SimpleNamespace(**result)

    def speak(self, text: str, on_speaking: Callable[[], None]) -> dict[str, Any]:
        from santa.tts.hybrid import HybridTTSEngine

        if self._playback_cancelled.is_set():
            return {"no_audio": True, "provider": self.tts_provider or "elevenlabs",
                    "playback_seconds": 0.0, "api_request_count": 0, "characters_sent": 0}
        self._playback_cancelled.clear()

        def local_speak(clean_text: str, on_local_speaking: Callable[[], None]) -> dict[str, Any]:
            result = self._run(
                "speak", {"text": clean_text, "output_device": self.output_device,
                         "play_audio": self.play_audio},
                lambda event: on_local_speaking() if event == "audio_api_submit" else None,
            )
            if result.get("control") == "cancelled":
                return {"no_audio": True, "provider": "kokoro", "playback_seconds": 0.0}
            return result

        if self._hybrid_tts is None:
            self._hybrid_tts = HybridTTSEngine(
                provider=self.tts_provider, local_speak=local_speak,
                request_budget_path=self.request_budget_path,
                preflight_remote=self.preflight_remote,
                before_local_fallback=self.before_local_fallback,
            )
        else:
            self._hybrid_tts._local_speak = local_speak
        remote_requests_before = (self._hybrid_tts._remote.request_count
                                  if self._hybrid_tts._remote is not None else 0)
        remote_characters_before = (self._hybrid_tts._remote.characters_sent
                                    if self._hybrid_tts._remote is not None else 0)
        try:
            result = self._hybrid_tts.speak(
                text, output_device=self.output_device, on_speaking=on_speaking
            )
        except Exception as exc:
            from santa.tts.elevenlabs import ElevenLabsError

            if self._hybrid_tts.provider != "elevenlabs" or not isinstance(exc, ElevenLabsError):
                raise
            if self._playback_cancelled.is_set():
                return {"provider": "elevenlabs", "no_audio": True, "playback_seconds": 0.0,
                        "fallback_reason": "playback cancelled", "api_request_count": 0,
                        "characters_sent": 0}
            from santa.voice.failure_audio import play_cached_service_notice

            _LOGGER.warning("ElevenLabs TTS failed (%s); exclusive mode will not load Kokoro", type(exc).__name__)
            notice = play_cached_service_notice(
                self.service_unavailable_wav,
                output_device=self.output_device,
                on_audio_handoff=on_speaking,
            ) if self.play_audio else {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
            result = {
                "provider": "elevenlabs",
                "load_seconds": 0.0,
                "synthesis_seconds": 0.0,
                "audio_seconds": notice.get("audio_seconds", 0.0),
                "playback_seconds": notice.get("playback_seconds", 0.0),
                "real_time_factor": 0.0,
                "api_request_count": (self._hybrid_tts._remote.request_count - remote_requests_before
                                      if self._hybrid_tts._remote is not None else 0),
                "characters_sent": (self._hybrid_tts._remote.characters_sent - remote_characters_before
                                    if self._hybrid_tts._remote is not None else 0),
                "fallback_reason": type(exc).__name__,
                "no_audio": bool(notice.get("no_audio", True)),
                "process_memory_peak_bytes": 0,
            }
        result["minimum_available_gib"] = self.minimum_available_gib or 0.0
        return result
