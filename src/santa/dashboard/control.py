"""Local-only dashboard supervisor for the existing Santa voice CLI.

This module intentionally avoids importing any model adapters.  The voice CLI
is started as a supervised child only after resource preflight succeeds.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any

from santa.dialogue.resources import memory_status
from santa.tts.request_budget import allowance_status
from santa.voice.cli import (  # lightweight CLI imports; no model is initialized
    PERFORMANCE_MIN_FREE_VRAM_MIB,
    PERFORMANCE_MIN_RAM_GIB,
    SEQUENTIAL_QWEN_MIN_RAM_GIB,
)

ROOT = Path(__file__).resolve().parents[3]
STATES = {
    "STOPPED", "INITIALIZING", "LISTENING", "SPEECH_DETECTED", "TRANSCRIBING",
    "THINKING", "SYNTHESIZING", "SPEAKING", "RECOVERING", "STOPPING", "ERROR",
}
PROVIDERS = {"elevenlabs", "kokoro", "auto"}
EXECUTION_MODES = {"auto", "sequential", "performance"}
INITIALIZATION_TIMEOUT_SECONDS = 90.0
STARTUP_STAGES = {
    "checking_system_resources": "Checking system resources",
    "checking_local_qwen": "Checking local Qwen model",
    "starting_speech_detection": "Starting speech detection",
    "creating_speech_detection_worker": "Creating speech detection worker",
    "worker_process_started": "Speech worker process started",
    "worker_bootstrap_complete": "Speech worker started",
    "importing_vad_dependencies": "Importing VAD dependencies",
    "vad_dependencies_imported": "VAD dependencies imported",
    "importing_onnxruntime": "Importing ONNX Runtime",
    "onnxruntime_imported": "ONNX Runtime imported",
    "loading_cached_vad_model": "Loading cached VAD model",
    "initializing_onnx_session": "Initializing ONNX session",
    "onnx_session_ready": "ONNX session ready",
    "checking_vad_inference": "Checking VAD inference",
    "speech_detection_ready": "Speech detection ready",
    "opening_microphone": "Opening microphone",
    "receiving_first_audio_block": "Receiving first audio block",
    "first_audio_block_received": "First audio block received",
    "ready": "Ready to listen",
}


def gpu_status() -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True,
        )
        name, used, total = (part.strip() for part in result.stdout.splitlines()[0].split(",", 2))
        return {"available": True, "name": name, "used_mib": int(used), "total_mib": int(total)}
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return {"available": False, "name": None, "used_mib": None, "total_mib": None}


def _cpu_times() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    idle, kernel, user = (wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME())
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None

    def value(t: Any) -> int:
        return (t.dwHighDateTime << 32) | t.dwLowDateTime

    return value(kernel) + value(user), value(idle)


def _working_set_mib() -> float | None:
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t)]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    process = ctypes.windll.kernel32.GetCurrentProcess()
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        return None
    return round(counters.WorkingSetSize / 1024**2, 1)


class SantaControl:
    """Thread-safe configuration, process lifecycle, and in-memory status."""

    def __init__(self, *, popen: Any = subprocess.Popen, root: Path = ROOT) -> None:
        self.root = root
        self._popen = popen
        self._lock = threading.RLock()
        self._proc: Any = None
        self._reader_threads: list[threading.Thread] = []
        self._stop_done = threading.Event()
        self._stop_done.set()
        self._state = "STOPPED"
        self._started_at: float | None = None
        self._ended_at: float | None = None
        self._turns = 0
        self._visitor = ""
        self._response = ""
        self._provider = ""
        self._latency: float | None = None
        self._latency_metrics: dict[str, float] = {}
        self._audio_level: dict[str, float] | None = None
        self._utterance_diagnostics: dict[str, Any] | None = None
        self._transcription_diagnostics: dict[str, Any] | None = None
        self._calibration: dict[str, Any] = {}
        self._event_sequence = 0
        self._error = ""
        self._startup_stage = ""
        self._initialization_failed = False
        self._initialization_elapsed: float | None = None
        self._startup_stage_timings: dict[str, float] = {}
        self._config: dict[str, Any] = {
            "input_device": None, "output_device": None, "language": "en",
            "tts_provider": "elevenlabs", "execution_mode": "auto",
            "acknowledgements": False, "mock_tts": False,
            "inactivity_timeout_seconds": 300,
            "input_gain": 1.0, "vad_threshold": 0.5, "vad_silence_ms": 600,
            "vad_min_speech_ms": 250, "vad_max_utterance_ms": 15000,
            # The laptop Realtek mic measured 0.0015 RMS in the dashboard test.
            "minimum_audio_rms": 0.001, "playback_tail_seconds": 0.8,
            "welcome_message": False,
        }
        self._events: deque[dict[str, Any]] = deque(maxlen=100)
        self._history: deque[dict[str, Any]] = deque(maxlen=30)
        self._cpu_baseline = _cpu_times()
        self._cpu_percent: float | None = None

    def _event(self, kind: str, **data: Any) -> dict[str, Any]:
        self._event_sequence += 1
        event = {"id": self._event_sequence, "at": time.time(), "type": kind, **data}
        self._events.append(event)
        return event

    def public_config(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._config)

    def set_config(self, values: dict[str, Any]) -> dict[str, Any]:
        allowed = set(self._config)
        if set(values) - allowed:
            raise ValueError("Unsupported configuration field")
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Stop Santa before changing configuration")
            updated = {**self._config, **values}
            if updated["tts_provider"] not in PROVIDERS:
                raise ValueError("TTS provider must be ElevenLabs, Kokoro, or Auto")
            if updated["execution_mode"] not in EXECUTION_MODES:
                raise ValueError("Execution mode must be Auto, Sequential, or Performance")
            if updated["language"] != "en":
                raise ValueError("Only English is available in this phase")
            for name in ("acknowledgements", "mock_tts", "welcome_message"):
                if type(updated[name]) is not bool:
                    raise ValueError(f"{name} must be a boolean")
            numeric = {
                "inactivity_timeout_seconds": (30, 3600), "input_gain": (0.1, 4.0),
                "vad_threshold": (0.1, 0.95), "vad_silence_ms": (300, 1500),
                "vad_min_speech_ms": (100, 1000), "vad_max_utterance_ms": (2000, 30000),
                "minimum_audio_rms": (0.0001, 0.05), "playback_tail_seconds": (0.2, 3.0),
            }
            for name, (minimum, maximum) in numeric.items():
                value = updated[name]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
                    raise ValueError(f"{name} must be between {minimum} and {maximum}")
            for name in ("input_device", "output_device"):
                value = updated[name]
                if value is not None and (type(value) is not int or value < 0):
                    raise ValueError(f"{name} must be a listed device ID or null")
                if name in values and value is not None:
                    catalog = self.devices()["inputs" if name == "input_device" else "outputs"]
                    if value not in {item["id"] for item in catalog}:
                        raise ValueError(f"{name} {value} is not present in the current audio device list")
            self._config = updated
            self._event("configuration_changed")
            return dict(updated)

    def _preflight(self, mode: str) -> tuple[dict[str, Any], str | None, bool]:
        ram = memory_status()
        gpu = gpu_status()
        if ram is None:
            return {}, "Cannot read available Windows RAM; refusing to start Santa safely.", False
        required = SEQUENTIAL_QWEN_MIN_RAM_GIB
        performance = mode == "performance" or (
            mode == "auto" and ram.available_gib >= PERFORMANCE_MIN_RAM_GIB
            and gpu["available"] and gpu["total_mib"] - gpu["used_mib"] >= PERFORMANCE_MIN_FREE_VRAM_MIB
        )
        if mode == "performance":
            required = PERFORMANCE_MIN_RAM_GIB
            if not gpu["available"]:
                return {}, "Performance mode requires nvidia-smi and a verified free-VRAM reading.", False
            free_vram = gpu["total_mib"] - gpu["used_mib"]
            if free_vram < PERFORMANCE_MIN_FREE_VRAM_MIB:
                return {}, (f"Performance mode requires {PERFORMANCE_MIN_FREE_VRAM_MIB:,} MiB free VRAM; "
                            f"current free VRAM is {free_vram:,} MiB."), False
        elif mode == "sequential":
            required = SEQUENTIAL_QWEN_MIN_RAM_GIB
        elif ram.available_gib >= PERFORMANCE_MIN_RAM_GIB and performance:
            required = PERFORMANCE_MIN_RAM_GIB
        if ram.available_gib < required:
            return {}, (f"Santa requires at least {required:.1f} GiB free RAM for "
                        f"{'performance' if performance else 'sequential'} mode; "
                        f"current free RAM is {ram.available_gib:.2f} GiB."), False
        if ram.available_gib < 2.5:
            return {}, "Santa runtime safety floor is 2.5 GiB free RAM; current free RAM is below it.", False
        return {"ram": ram, "gpu": gpu, "mode": "performance" if performance else "sequential"}, None, performance

    def _qwen_ready(self) -> bool:
        """Check the configured model through Ollama's local metadata endpoint only."""
        from santa.dialogue.engine import LLMConfig

        config = LLMConfig.from_environment()
        request = urllib.request.Request(f"{config.endpoint}/api/tags", method="GET")
        with urllib.request.urlopen(request, timeout=1.5) as response:
            payload = json.loads(response.read(1_000_000))
        names = [item.get("name", "") for item in payload.get("models", []) if isinstance(item, dict)]
        return config.model in names or any(
            name.split(":", 1)[0] == config.model.split(":", 1)[0]
            and (":" not in config.model or name.endswith(config.model.split(":", 1)[1]))
            for name in names
        )

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Santa is already active")
            config = dict(self._config)
            if config["input_device"] is not None or config["output_device"] is not None:
                try:
                    catalog = self.devices()
                    if config["input_device"] is not None and config["input_device"] not in {x["id"] for x in catalog["inputs"]}:
                        raise RuntimeError("Selected microphone is no longer available. Refresh devices and choose a microphone.")
                    if config["output_device"] is not None and config["output_device"] not in {x["id"] for x in catalog["outputs"]}:
                        raise RuntimeError("Selected speaker is no longer available. Refresh devices and choose a speaker.")
                    if config["output_device"] is not None:
                        selected = next(x for x in catalog["outputs"] if x["id"] == config["output_device"])
                        if selected["supported_sample_rates"] and 24_000 not in selected["supported_sample_rates"]:
                            raise RuntimeError("Selected speaker does not support mono 24 kHz TTS playback. Choose a compatible speaker.")
                except RuntimeError:
                    raise
                except Exception as exc:
                    raise RuntimeError(f"Audio device preflight failed; refresh devices before activation ({type(exc).__name__}).") from None
            preflight, reason, performance = self._preflight(config["execution_mode"])
            if reason:
                self._state, self._error = "ERROR", reason
                self._event("activation_rejected", reason=reason)
                raise RuntimeError(reason)
            try:
                qwen_ready = self._qwen_ready()
            except Exception:
                qwen_ready = False
            if not qwen_ready:
                reason = "Local Ollama does not list the configured Qwen model; start Ollama or verify the local model before activation."
                self._state, self._error = "ERROR", reason
                self._event("activation_rejected", reason=reason)
                raise RuntimeError(reason)
            command = [sys.executable, "-u", "scripts/santa_voice.py",
                       "--execution-mode", "performance" if performance else "sequential",
                       "--tts-provider", config["tts_provider"], "--language", "en",
                       "--control-events"]
            if config["input_device"] is not None:
                command += ["--input-device", str(config["input_device"])]
            if config["output_device"] is not None:
                command += ["--output-device", str(config["output_device"])]
            if config["acknowledgements"]:
                command.append("--acknowledgements")
            if config["mock_tts"]:
                command.append("--mock-tts")
            env = os.environ.copy()
            env["HF_HUB_OFFLINE"] = "1"
            env["HF_DATASETS_OFFLINE"] = "1"
            env["TTS_PROVIDER"] = config["tts_provider"]
            env["SANTA_LLM_INACTIVITY_TIMEOUT"] = str(config["inactivity_timeout_seconds"])
            env["SANTA_AUDIO_INPUT_GAIN"] = str(config["input_gain"])
            env["SANTA_VAD_THRESHOLD"] = str(config["vad_threshold"])
            env["SANTA_VAD_SILENCE_MS"] = str(config["vad_silence_ms"])
            env["SANTA_VAD_MIN_SPEECH_MS"] = str(config["vad_min_speech_ms"])
            env["SANTA_VAD_MAX_UTTERANCE_MS"] = str(config["vad_max_utterance_ms"])
            env["SANTA_ASR_MIN_RMS"] = str(config["minimum_audio_rms"])
            env["SANTA_AUDIO_PLAYBACK_TAIL_SECONDS"] = str(config["playback_tail_seconds"])
            if config["welcome_message"]:
                env.setdefault("SANTA_WELCOME_WAV", str(self.root / ".cache" / "acknowledgements" / "welcome.wav"))
            self._state, self._error = "INITIALIZING", ""
            self._turns, self._visitor, self._response, self._provider = 0, "", "", ""
            self._latency = None
            self._latency_metrics = {}
            self._audio_level = None
            self._utterance_diagnostics = None
            self._transcription_diagnostics = None
            self._events.clear()
            self._history.clear()
            self._started_at = time.monotonic()
            self._startup_stage = "starting_voice_engine"
            self._initialization_failed = False
            self._initialization_elapsed = None
            self._startup_stage_timings = {}
            self._ended_at = None
            self._event("activation_started", mode=preflight["mode"])
            try:
                self._proc = self._popen(
                    command, cwd=self.root, env=env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            except OSError as exc:
                self._proc = None
                self._state = "ERROR"
                self._error = f"Unable to launch Santa voice engine: {exc}"
                self._event("worker_error", message=self._error)
                raise RuntimeError(self._error) from None
            self._reader_threads = [
                threading.Thread(target=self._drain_stdout, daemon=True, name="santa-dashboard-stdout"),
                threading.Thread(target=self._read_events, daemon=True, name="santa-dashboard-events"),
            ]
            for thread in self._reader_threads:
                thread.start()
            threading.Thread(target=self._watch_initialization, args=(self._proc,), daemon=True,
                             name="santa-initialization-watchdog").start()
            return {"state": self._state, "mode": preflight["mode"]}

    def _watch_initialization(self, proc: Any) -> None:
        """Bound startup and route timeout through normal cancellation/cleanup."""
        started = time.monotonic()
        while time.monotonic() - started < INITIALIZATION_TIMEOUT_SECONDS:
            with self._lock:
                if self._proc is not proc or self._state != "INITIALIZING":
                    return
            if proc.poll() is not None:
                return
            time.sleep(0.2)
        with self._lock:
            if self._proc is not proc or self._state != "INITIALIZING":
                return
            self._initialization_failed = True
            self._error = (f"Santa initialization exceeded {INITIALIZATION_TIMEOUT_SECONDS:.0f} seconds "
                           f"while {STARTUP_STAGES.get(self._startup_stage, self._startup_stage or 'starting')}. "
                           "Stop and retry; check the selected microphone and local model readiness.")
            self._event("initialization_timeout", stage=self._startup_stage)
        self.request_stop(timeout=8.0)

    def _drain_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for _line in proc.stdout:
            pass  # Human CLI logs are intentionally not forwarded to the browser.

    def _read_events(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            marker = "SANTA_EVENT "
            if not line.startswith(marker):
                safe = line.strip()
                if safe:
                    with self._lock:
                        sanitized = _sanitize_error(safe)
                        if self._state == "INITIALIZING":
                            self._event("worker_stderr", message=sanitized)
                        self._error = sanitized
                continue
            try:
                event = json.loads(line[len(marker):])
            except json.JSONDecodeError:
                continue
            with self._lock:
                self._apply_event(event)
        code = proc.wait()
        with self._lock:
            if self._proc is proc and self._state not in {"STOPPING", "STOPPED"}:
                self._ended_at = time.monotonic()
                if code == 0 and not self._initialization_failed:
                    self._state = "STOPPED"
                else:
                    self._state = "ERROR"
                    if not self._error:
                        self._error = f"Santa engine exited unexpectedly with code {code}."
                self._event("worker_exit", exit_code=code, state=self._state)
            elif self._state == "STOPPING":
                self._ended_at = time.monotonic()
                self._state = "STOPPED"
                self._event("stopped")

    def _apply_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "audio_level":
            rms, peak = event.get("rms"), event.get("peak")
            if (isinstance(rms, (int, float)) and not isinstance(rms, bool) and 0 <= rms <= 4
                    and isinstance(peak, (int, float)) and not isinstance(peak, bool) and 0 <= peak <= 4):
                self._audio_level = {"rms": round(float(rms), 6), "peak": round(float(peak), 6),
                                     "at": time.monotonic()}
            return
        if kind == "utterance_diagnostics":
            fields = ("raw_rms", "raw_peak", "rms_after_gain", "peak_after_gain", "raw_clipping_percent",
                      "clipping_percent", "speech_duration_seconds", "finalized_audio_seconds", "sample_count",
                      "vad_confidence", "endpoint_seconds", "minimum_rms", "gain", "source_rate",
                      "source_channels", "channels_after_mix")
            self._utterance_diagnostics = {
                key: round(float(value), 6) if value is not None else None
                for key, value in event.items()
                if key in fields and isinstance(value, (int, float)) and not isinstance(value, bool)
                and abs(value) < 1_000_000_000
            }
            self._utterance_diagnostics["truncated"] = bool(event.get("truncated", False))
            self._utterance_diagnostics["sample_rate"] = 16_000
        elif kind == "transcription_diagnostics":
            reason = str(event.get("rejection_reason") or "")
            category = ("weak_audio_rejected_before_transcription" if reason.startswith("audio RMS") else
                        "no_speech_rejection" if "no-speech" in reason else
                        "repetitive_transcript_rejection" if "repetitive transcript" in reason else
                        "empty_whisper_output" if reason == "empty transcript" or not event.get("has_text", True) else
                        "accepted" if not reason else "other_rejection")
            self._transcription_diagnostics = {
                "inference_seconds": round(_finite_number(event.get("inference_seconds")) or 0.0, 4),
                "audio_seconds": round(_finite_number(event.get("audio_seconds")) or 0.0, 4),
                "language_probability": _finite_number(event.get("language_probability")),
                "rejection_category": category,
            }
        if kind in {"reset", "activation_started"}:
            self._events.clear()
            self._history.clear()
            self._utterance_diagnostics = None
            self._transcription_diagnostics = None
        if kind == "state" and event.get("state") in STATES:
            self._state = event["state"]
        elif kind == "startup_stage":
            stage = event.get("stage")
            if isinstance(stage, str) and stage in STARTUP_STAGES:
                self._startup_stage = stage
                elapsed = event.get("elapsed_seconds")
                if (isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool)
                        and 0 <= elapsed < 600):
                    self._startup_stage_timings[stage] = round(float(elapsed), 3)
        elif kind == "startup_failed":
            self._initialization_failed = True
            self._initialization_elapsed = (max(0.0, time.monotonic() - self._started_at)
                                            if self._started_at is not None else None)
            self._error = _sanitize_error(str(event.get("message", "Santa initialization failed.")))
            self._state = "ERROR"
        elif kind == "ready":
            self._state = "LISTENING"
            self._startup_stage = "ready"
            self._initialization_elapsed = (max(0.0, time.monotonic() - self._started_at)
                                            if self._started_at is not None else None)
            elapsed = event.get("startup_elapsed_seconds")
            if (isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool)
                    and 0 <= elapsed < 600):
                self._startup_stage_timings["ready"] = round(float(elapsed), 3)
            self._error = ""
        elif kind == "transcript":
            self._visitor = _safe_text(event.get("text"), 2_000)
            self._error = ""
        elif kind == "response":
            self._response = _safe_text(event.get("text"), 4_000)
        elif kind == "turn":
            self._turns += 1
            self._visitor = _safe_text(event.get("visitor"), 2_000)
            self._response = _safe_text(event.get("response"), 4_000)
            self._latency = _finite_number(event.get("latency_seconds"))
            self._provider = _safe_text(event.get("provider"), 32)
            raw_metrics = event.get("metrics")
            allowed_metrics = {
                "endpoint_seconds", "vad_load_seconds", "asr_load_seconds", "transcription_seconds",
                "llm_first_token_seconds", "llm_seconds", "tts_first_audio_seconds", "synthesis_seconds",
                "audio_api_submit_seconds", "playback_seconds", "end_to_end_to_audio_api_submit_seconds",
                "total_seconds",
            }
            self._latency_metrics = {
                key: round(float(value), 3)
                for key, value in raw_metrics.items()
                if key in allowed_metrics and isinstance(value, (int, float)) and not isinstance(value, bool)
                and 0 <= value < 86_400
            } if isinstance(raw_metrics, dict) else {}
        elif kind == "error":
            self._error = _sanitize_error(str(event.get("message", "Santa recovered from a voice-stage error.")))
        elif kind == "audio_rejected":
            reason = str(event.get("reason", ""))
            if reason.startswith("audio RMS"):
                self._error = "Speech was heard but its level was too low for transcription. Raise microphone gain or lower the minimum audio RMS setting."
            elif reason == "empty transcript":
                self._error = "Speech was heard, but Faster Whisper returned no words. Try a shorter sentence and speak toward the selected microphone."
            elif "no-speech rejection" in reason:
                self._error = "Faster Whisper classified the finalized audio as no speech. Check mic level and VAD boundaries, then retry speaking clearly."
            elif "stale utterance" in reason:
                self._error = "A finalized utterance waited too long to process and was discarded. Reduce background speech or restart listening."
            elif "repetitive transcript" in reason:
                self._error = "Speech was discarded as repetitive background audio. Reduce background noise or speak closer to the microphone."
            else:
                self._error = "Speech was heard but rejected by speech recognition. Try speaking clearly toward the selected microphone."
        elif kind == "reset":
            self._visitor, self._response, self._turns = "", "", 0
        stored = self._event(kind or "worker_event", **{k: v for k, v in event.items() if k != "type"})
        if kind == "turn":
            self._history.append({"id": stored["id"], "at": stored["at"], "turn": self._turns,
                                  "visitor": self._visitor, "response": self._response,
                                  "latency_seconds": self._latency, "provider": self._provider})

    def _send_command(self, command: str) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise RuntimeError("Santa is not running")
        try:
            proc.stdin.write(command + "\n")
            proc.stdin.flush()
        except (OSError, BrokenPipeError):
            raise RuntimeError("Santa control channel is unavailable") from None

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._send_command("/reset")
            self._visitor, self._response = "", ""
            self._turns = 0
            self._latency = None
            self._latency_metrics = {}
            self._audio_level = None
            self._events.clear()
            self._history.clear()
            self._event("conversation_reset")
            return {"ok": True}

    def request_stop(self, *, timeout: float = 12.0) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                if not self._initialization_failed and self._state != "ERROR":
                    self._state = "STOPPED"
                return {"state": self._state}
            if self._state == "STOPPING":
                return {"state": self._state}
            self._state = "STOPPING"
            self._event("stop_requested")
            try:
                self._send_command("/quit")
            except RuntimeError:
                pass
            self._stop_done.clear()
            threading.Thread(target=self._finish_stop, args=(proc, timeout), daemon=True,
                             name="santa-dashboard-stop").start()
            return {"state": self._state}

    def stop(self, *, timeout: float = 12.0) -> dict[str, Any]:
        """Request cancellation and wait for cleanup; used by server shutdown/tests."""
        request = self.request_stop(timeout=timeout)
        if request["state"] == "STOPPING":
            self._stop_done.wait(timeout + 10.0)
        with self._lock:
            return {"state": self._state, "error": self._error or None}

    def _finish_stop(self, proc: Any, timeout: float) -> None:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt" and getattr(proc, "pid", None):
                try:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=4, check=False)
                except (OSError, subprocess.SubprocessError):
                    proc.terminate()
            else:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        finally:
            with self._lock:
                self._state = ("ERROR" if self._initialization_failed else
                               "STOPPED" if proc.returncode == 0 else "ERROR")
                self._ended_at = time.monotonic()
                if self._state == "ERROR" and not self._error:
                    self._error = "Santa required forced process termination during shutdown."
                self._event("stopped", clean=self._state == "STOPPED")
                self._stop_done.set()

    def status(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            duration = (max(0.0, (self._ended_at or time.monotonic()) - self._started_at)
                        if self._started_at is not None else 0.0)
            initialization_seconds = (max(0.0, time.monotonic() - self._started_at)
                                      if self._state == "INITIALIZING" and self._started_at is not None
                                      else self._initialization_elapsed)
            level = None
            if self._audio_level:
                level = {"rms": self._audio_level["rms"], "peak": self._audio_level["peak"],
                         "age_seconds": round(max(0.0, time.monotonic() - self._audio_level["at"]), 2)}
            return {"state": self._state, "session_seconds": round(duration, 1), "turns": self._turns,
                    "visitor_transcript": self._visitor, "santa_response": self._response,
                    "turn_latency_seconds": self._latency, "provider": self._provider,
                    "latency_metrics": dict(self._latency_metrics), "mic_level": level,
                    "error": self._error or None, "active": proc is not None and proc.poll() is None,
                    "startup_stage": self._startup_stage,
                    "startup_message": (STARTUP_STAGES.get(self._startup_stage, "Starting Santa")
                                        if self._state == "INITIALIZING" else None),
                    "startup_stage_timings_seconds": dict(self._startup_stage_timings),
                    "utterance_diagnostics": dict(self._utterance_diagnostics) if self._utterance_diagnostics else None,
                    "transcription_diagnostics": dict(self._transcription_diagnostics) if self._transcription_diagnostics else None,
                    "initialization_seconds": round(initialization_seconds, 1)
                    if initialization_seconds is not None else None}

    def budget(self) -> dict[str, Any]:
        try:
            return allowance_status()
        except Exception:
            return {"authorized_requests": None, "requests_consumed": None,
                    "remaining_requests": None, "authorized_characters": None,
                    "characters_consumed": None, "remaining_characters": None, "exhausted": True,
                    "historical": None, "current": {"status": "invalid"},
                    "error": "Budget ledger is invalid or unavailable; remote TTS requests are blocked."}

    def resources(self) -> dict[str, Any]:
        ram = memory_status()
        gpu = gpu_status()
        try:
            usage = shutil.disk_usage(self.root)
            storage = {"path": str(self.root.drive), "free_gib": round(usage.free / 1024**3, 2),
                       "total_gib": round(usage.total / 1024**3, 2)}
        except OSError:
            storage = {"path": str(self.root.drive), "free_gib": None, "total_gib": None}
        ollama = None
        try:
            result = subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=2, check=True)
            ollama = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            ollama = "Ollama status unavailable"
        try:
            qwen_available = self._qwen_ready()
        except Exception:
            qwen_available = False
        qwen_model = os.environ.get("SANTA_LLM_MODEL", "qwen2.5:3b")
        try:
            from santa.asr.engine import cached_model_snapshot, resolve_model_download_root

            whisper_model = os.environ.get("SANTA_ASR_MODEL", "Systran/faster-whisper-base")
            download_root = resolve_model_download_root(whisper_model, env=dict(os.environ), project_root=self.root)
            whisper_snapshot = cached_model_snapshot(whisper_model, download_root)
            model_cache = {"model": whisper_model, "ready": whisper_snapshot is not None,
                           "path": str(whisper_snapshot) if whisper_snapshot else None,
                           "error": None if whisper_snapshot else "Complete Faster Whisper cache not found"}
        except Exception:
            model_cache = {"model": "Faster Whisper Base", "ready": False,
                           "path": None, "error": "Model cache readiness could not be checked"}
        free_vram = gpu.get("total_mib", 0) - gpu.get("used_mib", 0) if gpu.get("available") else None
        sequential_reason = (None if ram and ram.available_gib >= SEQUENTIAL_QWEN_MIN_RAM_GIB else
                             f"Sequential Qwen requires {SEQUENTIAL_QWEN_MIN_RAM_GIB:.1f} GiB free RAM.")
        performance_reason = None
        if not ram or ram.available_gib < PERFORMANCE_MIN_RAM_GIB:
            performance_reason = f"Performance mode requires {PERFORMANCE_MIN_RAM_GIB:.1f} GiB free RAM."
        elif free_vram is None or free_vram < PERFORMANCE_MIN_FREE_VRAM_MIB:
            performance_reason = f"Performance mode requires {PERFORMANCE_MIN_FREE_VRAM_MIB:,} MiB free VRAM."
        return {"ram": ({"available_gib": round(ram.available_gib, 2), "total_gib": round(ram.total_gib, 2),
                          "runtime_floor_gib": 2.5} if ram else None),
                "cpu_percent": self._sample_cpu(), "gpu": gpu, "ollama_residency": ollama,
                "qwen_model_available": qwen_available, "qwen_model": qwen_model,
                "model_cache": model_cache,
                "dashboard_process_working_set_mib": _working_set_mib(),
                "storage": storage,
                "preflight": {"sequential_ok": sequential_reason is None, "sequential_reason": sequential_reason,
                              "performance_ok": performance_reason is None,
                              "performance_reason": performance_reason,
                              "performance_ram_gate_gib": PERFORMANCE_MIN_RAM_GIB,
                              "performance_free_vram_gate_mib": PERFORMANCE_MIN_FREE_VRAM_MIB,
                              "sequential_qwen_gate_gib": SEQUENTIAL_QWEN_MIN_RAM_GIB}}

    def _sample_cpu(self) -> float | None:
        current = _cpu_times()
        if current is None:
            return None
        with self._lock:
            previous, self._cpu_baseline = self._cpu_baseline, current
            if previous is None:
                return None
            total = current[0] - previous[0]
            idle = current[1] - previous[1]
            self._cpu_percent = round(100 * (1 - idle / total), 1) if total > 0 else None
            return self._cpu_percent

    def devices(self) -> dict[str, Any]:
        from santa.audio.capture import list_input_devices
        import sounddevice as sd

        inputs = [{"id": item.index, "name": item.name, "host_api": item.host_api,
                   "default_sample_rate": item.default_sample_rate,
                   "supported_sample_rates": list(item.supported_sample_rates)}
                  for item in list_input_devices()]
        hosts = sd.query_hostapis()
        outputs = []
        for index, device in enumerate(sd.query_devices()):
            if int(device["max_output_channels"]) <= 0:
                continue
            rates = []
            channels = 1
            for rate in (16_000, 22_050, 24_000, 44_100, 48_000):
                try:
                    sd.check_output_settings(device=index, channels=channels, dtype="float32", samplerate=rate)
                    rates.append(rate)
                except Exception:
                    pass
            outputs.append({"id": index, "name": str(device["name"]),
                            "host_api": str(hosts[int(device["hostapi"])]["name"]),
                            "default_sample_rate": float(device["default_samplerate"]),
                            "supported_sample_rates": rates, "channels": channels})
        default_input, default_output = sd.default.device
        preferred_input = (next((item["id"] for item in inputs if "microphone" in item["name"].casefold()
                                 and (not item["supported_sample_rates"] or 16_000 in item["supported_sample_rates"])),
                                default_input))
        preferred_output = (next((item["id"] for item in outputs if "speaker" in item["name"].casefold()),
                                 default_output))
        return {"inputs": inputs, "outputs": outputs, "default_input": default_input,
                "default_output": default_output, "recommended_input": preferred_input,
                "recommended_output": preferred_output}

    def test_microphone(self, device: int | None, seconds: float = 2.0) -> dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Stop Santa before testing the microphone")
            from santa.audio.capture import MicrophoneCapture

            started = time.monotonic()
            raw_squares = processed_squares = 0.0
            raw_peak = processed_peak = 0.0
            raw_clipped = processed_clipped = samples = 0
            channel_squares: list[float] = []
            retention_sum = 0.0
            with MicrophoneCapture(device=device, gain=float(self._config["input_gain"])) as capture:
                source_rate, source_channels = capture.source_rate, capture.channels
                while time.monotonic() - started < seconds:
                    try:
                        _processed, _raw, metrics = capture.read_with_diagnostics(timeout=min(0.5, seconds))
                    except TimeoutError:
                        continue
                    count = int(metrics["sample_count"])
                    samples += count
                    raw_squares += float(metrics["raw_rms"]) ** 2 * count
                    processed_squares += float(metrics["rms_after_gain"]) ** 2 * count
                    raw_peak = max(raw_peak, float(metrics["raw_peak"]))
                    processed_peak = max(processed_peak, float(metrics["peak_after_gain"]))
                    raw_clipped += round(float(metrics["raw_clipping_percent"]) * count / 100)
                    processed_clipped += round(float(metrics["clipping_percent"]) * count / 100)
                    levels = metrics.get("channel_rms", [])
                    while len(channel_squares) < len(levels):
                        channel_squares.append(0.0)
                    for index, level in enumerate(levels):
                        channel_squares[index] += float(level) ** 2 * count
                    retention_sum += float(metrics.get("mono_retention", 1.0)) * count
            if not samples:
                raise RuntimeError("No microphone samples arrived during the test")
            return {"duration_seconds": round(time.monotonic()-started, 2),
                    "rms": round((processed_squares / samples) ** 0.5, 6),
                    "raw_rms": round((raw_squares / samples) ** 0.5, 6),
                    "peak": round(processed_peak, 6), "raw_peak": round(raw_peak, 6),
                    "clipping_percent": round(processed_clipped * 100 / samples, 4),
                    "samples": samples, "sample_rate": 16_000, "channels_after_mix": 1,
                    "source_rate": source_rate, "source_channels": source_channels,
                    "channel_rms": [round((value / samples) ** 0.5, 6) for value in channel_squares],
                    "mono_retention": round(retention_sum / samples, 4),
                    "dtype": "float32", "normalization": "none; float32 remains in [-1, 1]",
                    "gain": float(self._config["input_gain"]), "saved": False}

    def calibrate_microphone(self, stage: str, device: int | None, seconds: float = 4.0) -> dict[str, Any]:
        """Measure one guided silent/speech interval; retain only aggregate numbers in memory."""
        if stage not in {"noise", "speech"}:
            raise ValueError("Calibration stage must be noise or speech")
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Stop Santa before calibrating the microphone")
            if seconds < 2 or seconds > 10:
                raise ValueError("Calibration sample duration must be between 2 and 10 seconds")
            import math
            from santa.audio.capture import MicrophoneCapture

            sums = {key: 0.0 for key in ("raw_rms", "rms_after_gain")}
            peaks = {key: 0.0 for key in ("raw_peak", "peak_after_gain")}
            clipped = {key: 0 for key in ("raw_clipping_percent", "clipping_percent")}
            samples = 0
            channel_squares: list[float] = []
            retention_sum = 0.0
            started = time.monotonic()
            with MicrophoneCapture(device=device, gain=float(self._config["input_gain"])) as capture:
                source_rate, source_channels = capture.source_rate, capture.channels
                while time.monotonic() - started < seconds:
                    try:
                        _processed, _raw, measured = capture.read_with_diagnostics(timeout=0.5)
                    except TimeoutError:
                        continue
                    count = int(measured["sample_count"])
                    samples += count
                    for key in sums:
                        sums[key] += float(measured[key]) ** 2 * count
                    for key in peaks:
                        peaks[key] = max(peaks[key], float(measured[key]))
                    for key in clipped:
                        clipped[key] += round(float(measured[key]) * count / 100)
                    levels = measured.get("channel_rms", [])
                    while len(channel_squares) < len(levels):
                        channel_squares.append(0.0)
                    for index, level in enumerate(levels):
                        channel_squares[index] += float(level) ** 2 * count
                    retention_sum += float(measured.get("mono_retention", 1.0)) * count
            if not samples:
                raise RuntimeError("No microphone samples arrived during calibration")
            result = {key: (sums[key] / samples) ** 0.5 for key in sums}
            result.update({key: peaks[key] for key in peaks})
            result.update({key: clipped[key] * 100 / samples for key in clipped})
            result.update({"stage": stage, "duration_seconds": time.monotonic() - started,
                           "sample_count": samples, "sample_rate": 16_000,
                           "source_rate": source_rate, "source_channels": source_channels,
                           "channels_after_mix": 1, "dtype": "float32",
                           "channel_rms": [(value / samples) ** 0.5 for value in channel_squares],
                           "mono_retention": retention_sum / samples,
                           "device": device,
                           "device_name": next((item["name"] for item in self.devices()["inputs"]
                                                if item["id"] == device), "System default" if device is None else "Unavailable"),
                           "configured_device": self._config["input_device"],
                           "gain": float(self._config["input_gain"])})
            self._calibration[stage] = result
            recommendation = None
            if "noise" in self._calibration and "speech" in self._calibration:
                noise, speech = self._calibration["noise"], self._calibration["speech"]
                raw_speech = float(speech["raw_rms"])
                raw_noise = float(noise["raw_rms"])
                separation_db = 20 * math.log10(max(raw_speech, 1e-9) / max(raw_noise, 1e-9))
                recommended_gain = min(4.0, max(0.1, 0.03 / max(raw_speech, 1e-9)))
                speech_target_rms = raw_speech * recommended_gain
                recommended_rms = min(0.05, max(0.0001, min(speech_target_rms * 0.5,
                                                            max(raw_noise * recommended_gain * 2.5,
                                                                speech_target_rms * 0.12))))
                warnings = []
                if raw_speech < 0.003:
                    warnings.append("Speech level is very weak; move closer or check the selected microphone and Windows input level.")
                if raw_noise > 0.005:
                    warnings.append("Background noise is high; reduce nearby noise before raising microphone gain.")
                if float(noise["mono_retention"]) < 0.5 or float(speech["mono_retention"]) < 0.5:
                    warnings.append("Averaging the input channels strongly attenuated the signal; verify the stereo input's channel routing before calibrating gain.")
                if float(speech["clipping_percent"]) >= 0.1 or float(speech["raw_clipping_percent"]) >= 0.1:
                    warnings.append("Speech sample clips at the current gain; lower gain before applying any recommendation.")
                if float(noise["clipping_percent"]) >= 0.1 or float(noise["raw_clipping_percent"]) >= 0.1:
                    warnings.append("Background sample clips at the current gain; check the input device level before calibrating speech.")
                if separation_db < 10:
                    warnings.append("Speech is less than 10 dB above the measured background; threshold changes may not isolate speech reliably.")
                if speech["device"] != noise["device"]:
                    warnings.append("Noise and speech measurements used different devices; repeat both stages on the same microphone.")
                if speech["device"] != self._config["input_device"]:
                    warnings.append("The calibration device differs from Santa's configured microphone; select and save the intended device.")
                recommendation = {"speech_to_noise_db": round(separation_db, 2),
                                  "input_gain": round(recommended_gain, 2),
                                  "minimum_audio_rms": round(recommended_rms, 5),
                                  "warnings": warnings,
                                  "apply_allowed": speech["device"] == noise["device"] and separation_db >= 10
                                  and speech["device"] == self._config["input_device"]
                                  and float(speech["clipping_percent"]) < 0.1
                                  and float(speech["raw_clipping_percent"]) < 0.1
                                  and float(noise["clipping_percent"]) < 0.1
                                  and float(noise["raw_clipping_percent"]) < 0.1
                                  and float(noise["mono_retention"]) >= 0.5
                                  and float(speech["mono_retention"]) >= 0.5}
            return {"measurement": {key: round(float(value), 6) if isinstance(value, float) else value
                                     for key, value in result.items()},
                    "recommendation": recommendation, "saved": False}

    def apply_microphone_recommendation(self, values: dict[str, Any]) -> dict[str, Any]:
        if set(values) != {"input_gain", "minimum_audio_rms"}:
            raise ValueError("Only measured microphone gain and RMS recommendations may be applied")
        if not self._calibration or "noise" not in self._calibration or "speech" not in self._calibration:
            raise RuntimeError("Complete both silent-noise and spoken-speech calibration stages first")
        noise, speech = self._calibration["noise"], self._calibration["speech"]
        import math
        separation = 20 * math.log10(max(float(speech["raw_rms"]), 1e-9) /
                                     max(float(noise["raw_rms"]), 1e-9))
        if (noise["device"] != speech["device"] or speech["device"] != self._config["input_device"]
                or separation < 10 or speech["clipping_percent"] >= 0.1
                or speech["raw_clipping_percent"] >= 0.1
                or noise["clipping_percent"] >= 0.1
                or noise["raw_clipping_percent"] >= 0.1
                or noise["mono_retention"] < 0.5 or speech["mono_retention"] < 0.5):
            raise RuntimeError("Calibration does not support applying settings; resolve its warnings and measure again")
        raw_speech, raw_noise = float(speech["raw_rms"]), float(noise["raw_rms"])
        expected_gain = round(min(4.0, max(0.1, 0.03 / max(raw_speech, 1e-9))), 2)
        speech_target_rms = raw_speech * expected_gain
        expected_rms = round(min(0.05, max(0.0001, min(speech_target_rms * 0.5,
                                                       max(raw_noise * expected_gain * 2.5,
                                                           speech_target_rms * 0.12)))), 5)
        if (abs(float(values["input_gain"]) - expected_gain) > 0.005
                or abs(float(values["minimum_audio_rms"]) - expected_rms) > 0.000005):
            raise ValueError("Only the settings calculated from the completed calibration may be applied")
        return self.set_config(values)

    def test_speaker(self, device: int | None) -> dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("Stop Santa before testing the speaker")
            configured = os.environ.get("SANTA_DASHBOARD_TEST_WAV")
            ack_dir = Path(os.environ.get("SANTA_ACKNOWLEDGEMENT_DIR", self.root / ".cache" / "acknowledgements"))
            choices = ([Path(configured)] if configured else []) + sorted(ack_dir.glob("*.wav"))
            path = next((candidate for candidate in choices if candidate.is_file()), None)
            if path is None:
                return {"available": False, "message": "No cached test or acknowledgement WAV is available."}
            import sounddevice as sd
            import soundfile as sf

            samples, sample_rate = sf.read(str(path), dtype="float32", always_2d=False)
            channels = 1 if getattr(samples, "ndim", 1) == 1 else int(samples.shape[1])
            sd.check_output_settings(device=device, channels=channels, dtype="float32",
                                     samplerate=int(sample_rate))
            sd.play(samples, samplerate=int(sample_rate), device=device, blocking=True)
            return {"available": True, "played": True, "duration_seconds": round(len(samples)/sample_rate, 2),
                    "file": path.name}

    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history)

    def shutdown(self) -> dict[str, Any]:
        return self.stop()


def _finite_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 86_400:
        return round(float(value), 2)
    return None


def _safe_text(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _sanitize_error(message: str) -> str:
    for name in ("ELEVENLABS_API_KEY", "SANTA_ELEVENLABS_API_KEY"):
        secret = os.environ.get(name)
        if secret:
            message = message.replace(secret, "[redacted]")
    message = re.sub(r"(?i)(xi-api-key|authorization|api[_ -]?key)\s*[:=]?\s*\S+", r"\1=[redacted]", message)
    message = re.sub(r"(?i)sk-[A-Za-z0-9_-]{8,}", "[redacted]", message)
    return message[:500]
