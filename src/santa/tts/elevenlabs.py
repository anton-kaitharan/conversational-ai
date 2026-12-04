"""Stdlib ElevenLabs streamed PCM TTS adapter (no SDK or extra dependencies)."""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import re
import socket
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from santa.dialogue.policy import SAFE_FALLBACK, validate_response

from .engine import SpeechChunk, SynthesisMetrics, SynthesisResult


class ElevenLabsError(RuntimeError):
    """Sanitized provider error; never contains request headers or credentials."""


class ElevenLabsAuthenticationError(ElevenLabsError):
    pass


class ElevenLabsQuotaError(ElevenLabsError):
    pass


class ElevenLabsBillingError(ElevenLabsError):
    pass


class ElevenLabsRateLimitError(ElevenLabsError):
    pass


class ElevenLabsRequestError(ElevenLabsError):
    pass


class ElevenLabsTimeout(ElevenLabsError):
    pass


class ElevenLabsNetworkError(ElevenLabsError):
    pass


class InterruptedAudioStream(ElevenLabsError):
    pass


class AudioPlaybackError(ElevenLabsError):
    pass


class BillingSafetyError(ElevenLabsError):
    pass


@dataclass(frozen=True)
class ElevenLabsConfig:
    api_key: str = field(repr=False)
    voice_id: str = ""
    model_id: str = "eleven_flash_v2_5"
    output_device: int | str | None = None
    timeout_seconds: float = 20.0
    total_timeout_seconds: float = 45.0
    output_format: str = "pcm_24000"
    sample_rate: int = 24_000
    max_characters: int = 40_000
    base_url: str = "https://api.elevenlabs.io/v1"

    @classmethod
    def from_environment(cls) -> "ElevenLabsConfig":
        return cls(
            api_key=os.environ.get("ELEVENLABS_API_KEY", "").strip(),
            voice_id=os.environ.get("ELEVENLABS_VOICE_ID", "").strip(),
            model_id=os.environ.get("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5").strip(),
            output_device=_device(os.environ.get("SANTA_AUDIO_OUTPUT_DEVICE")),
            timeout_seconds=float(os.environ.get("ELEVENLABS_TIMEOUT_SECONDS", "20")),
            total_timeout_seconds=float(os.environ.get("ELEVENLABS_TOTAL_TIMEOUT_SECONDS", "45")),
            max_characters=int(os.environ.get("ELEVENLABS_MAX_CHARACTERS", "40000")),
        )

    def validate(self) -> None:
        if not self.api_key:
            raise ElevenLabsAuthenticationError("ELEVENLABS_API_KEY is not configured")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", self.voice_id):
            raise ElevenLabsRequestError("ELEVENLABS_VOICE_ID is missing or malformed")
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,100}", self.model_id):
            raise ElevenLabsRequestError("ELEVENLABS_MODEL_ID is missing or malformed")
        if self.timeout_seconds <= 0 or self.total_timeout_seconds <= 0:
            raise ValueError("ElevenLabs timeouts must be positive")
        if self.max_characters <= 0:
            raise ValueError("ElevenLabs maximum text length must be positive")
        if self.output_format != "pcm_24000" or self.sample_rate != 24_000:
            raise ValueError("This adapter currently requires the supported pcm_24000 stream format")


def _device(value: str | None) -> int | str | None:
    if not value or not value.strip():
        return None
    value = value.strip()
    return int(value) if value.isdecimal() else value


def _process_memory() -> tuple[int | None, int | None]:
    if os.name != "nt":
        return None, None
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

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None, None
    return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)


class ElevenLabsTTSEngine:
    """Stream raw PCM directly to the selected speaker and optionally a WAV file."""

    def __init__(self, config: ElevenLabsConfig | None = None, *,
                 opener: Callable[..., Any] | None = None, player: Any | None = None,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.config = config or ElevenLabsConfig.from_environment()
        self.config.validate()
        self._opener = opener or urllib.request.urlopen
        self._player = player
        self._clock = clock
        self.request_count = 0
        self.characters_sent = 0
        self.metadata_request_count = 0
        self._last_audio_started = False
        self.last_first_audio_seconds: float | None = None
        self.last_playback_seconds = 0.0
        self._active_lock = threading.RLock()
        self._active_response: Any | None = None
        self._active_output_stream: Any | None = None
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        """Abort the current HTTP response and output stream during reset or shutdown."""
        self._cancelled.set()
        with self._active_lock:
            response, output_stream = self._active_response, self._active_output_stream
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if output_stream is not None:
            try:
                output_stream.abort()
            except Exception:
                try:
                    output_stream.stop()
                except Exception:
                    pass

    def load(self, voice: str | None = None) -> float:
        if voice is not None and voice != self.config.voice_id:
            raise ValueError("ElevenLabs voice is configured by ELEVENLABS_VOICE_ID")
        return 0.0

    @staticmethod
    def _safe_text(text: str) -> str:
        validation = validate_response(text)
        return validation.text if validation.accepted else SAFE_FALLBACK

    def _urlopen(self, request: urllib.request.Request) -> Any:
        try:
            return self._opener(request, timeout=self.config.timeout_seconds)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                body = exc.read(8192)
                detail = _safe_api_error_detail(body, self.config.api_key)
            except Exception:
                detail = {}
            try:
                exc.close()
            except Exception:
                pass
            parsed = urllib.parse.urlsplit(request.full_url)
            endpoint = parsed.path or "/"
            raise _http_error(status, request.get_method(), endpoint, detail) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(getattr(exc, "reason", None), socket.timeout):
                raise ElevenLabsTimeout("ElevenLabs request timed out") from None
            raise ElevenLabsNetworkError("ElevenLabs is unreachable; check network connectivity") from None

    def _json_request(self, path: str) -> Any:
        request = urllib.request.Request(
            f"{self.config.base_url}{path}",
            headers={"xi-api-key": self.config.api_key, "Accept": "application/json"},
            method="GET",
        )
        self.metadata_request_count += 1
        with self._urlopen(request) as response:
            try:
                return json.loads(response.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ElevenLabsRequestError("ElevenLabs returned malformed metadata") from None

    def verify_account_and_voice(self, *, reserve_characters: int = 0) -> dict[str, Any]:
        """Read-only, no-speech preflight that refuses unknown/active overage billing."""

        subscription = self._json_request("/user/subscription")
        extension = subscription.get("max_credit_limit_extension")
        if extension not in (0, "0"):
            raise BillingSafetyError(
                "ElevenLabs overage billing is not confirmed disabled; no speech request was sent"
            )
        used = subscription.get("character_count")
        limit = subscription.get("character_limit")
        if not isinstance(used, int) or not isinstance(limit, int):
            raise BillingSafetyError("Cannot verify the account character allowance; no speech request was sent")
        remaining = max(0, limit - used)
        if remaining < reserve_characters:
            raise ElevenLabsQuotaError(
                f"Only {remaining} account characters remain; {reserve_characters} are reserved for this test"
            )

        models = self._json_request("/models")
        model = next((item for item in models if item.get("model_id") == self.config.model_id), None)
        if not model or model.get("can_do_text_to_speech") is not True:
            raise ElevenLabsRequestError("Configured ElevenLabs model is missing or does not support TTS")
        voice = self._json_request(f"/voices/{urllib.parse.quote(self.config.voice_id, safe='')}")
        if voice.get("voice_id") != self.config.voice_id:
            raise ElevenLabsRequestError("Configured ElevenLabs voice ID did not match the returned voice")
        return {
            "voice_verified": True,
            "model_verified": True,
            "remaining_characters": remaining,
            "tier": str(subscription.get("tier", "unknown")),
            "metadata_requests": self.metadata_request_count,
        }

    def synthesize(self, text: str, *, voice: str | None = None,
                   speed: float | None = None) -> SynthesisResult:
        if voice is not None and voice != self.config.voice_id:
            raise ValueError("ElevenLabs voice is configured by ELEVENLABS_VOICE_ID")
        if speed is not None and abs(speed - 1.0) > 1e-6:
            raise ValueError("ElevenLabs speed is controlled by the configured voice; only 1.0 is supported")
        return self._stream(text, output_device=None, play_audio=False, wav_path=None, on_audio_start=None)

    def speak_streaming(self, text: str, *, output_device: int | str | None = None,
                        wav_path: Path | None = None,
                        on_audio_start: Callable[[], None] | None = None) -> SynthesisResult:
        return self._stream(text, output_device=output_device, play_audio=True,
                            wav_path=wav_path, on_audio_start=on_audio_start)

    def speak(self, text: str, *, voice: str | None = None, speed: float | None = None,
              output_device: int | str | None = None) -> SynthesisResult:
        if voice is not None and voice != self.config.voice_id:
            raise ValueError("ElevenLabs voice is configured by ELEVENLABS_VOICE_ID")
        if speed is not None and abs(speed - 1.0) > 1e-6:
            raise ValueError("ElevenLabs speed is controlled by the configured voice; only 1.0 is supported")
        return self.speak_streaming(text, output_device=output_device)

    def _stream(self, text: str, *, output_device: int | str | None, play_audio: bool,
                wav_path: Path | None, on_audio_start: Callable[[], None] | None) -> SynthesisResult:
        spoken_text = self._safe_text(text)
        if len(spoken_text) > self.config.max_characters:
            raise ValueError(f"TTS text exceeds the configured {self.config.max_characters}-character limit")
        url = (
            f"{self.config.base_url}/text-to-speech/"
            f"{urllib.parse.quote(self.config.voice_id, safe='')}/stream?"
            f"{urllib.parse.urlencode({'output_format': self.config.output_format})}"
        )
        body = json.dumps({"text": spoken_text, "model_id": self.config.model_id,
                           "apply_text_normalization": "auto"}).encode("utf-8")
        request = urllib.request.Request(
            url, data=body,
            headers={"xi-api-key": self.config.api_key, "Content-Type": "application/json",
                     "Accept": "application/octet-stream"},
            method="POST",
        )
        self.request_count += 1
        self.characters_sent += len(spoken_text)
        started = self._clock()
        memory_before, _ = _process_memory()
        audio_started: float | None = None
        playback_started: float | None = None
        response_completed: float | None = None
        received = bytearray()
        pending = b""
        sample_count = 0
        output_stream = None
        wav_file = None
        player = self._player
        target = Path(wav_path).expanduser().resolve() if wav_path is not None else None
        succeeded = False
        self._cancelled.clear()
        try:
            if target:
                target.parent.mkdir(parents=True, exist_ok=True)
            with self._urlopen(request) as response:
                with self._active_lock:
                    self._active_response = response
                status = getattr(response, "status", 200)
                if status >= 400:
                    raise _http_error(status)
                while True:
                    if self._cancelled.is_set():
                        raise InterruptedAudioStream("ElevenLabs audio playback was cancelled")
                    if self._clock() - started > self.config.total_timeout_seconds:
                        raise ElevenLabsTimeout("ElevenLabs stream exceeded its total response timeout")
                    try:
                        chunk = response.read(4096)
                    except (socket.timeout, TimeoutError):
                        raise ElevenLabsTimeout("ElevenLabs audio stream timed out") from None
                    except OSError:
                        raise InterruptedAudioStream("ElevenLabs audio stream was interrupted") from None
                    if self._cancelled.is_set():
                        raise InterruptedAudioStream("ElevenLabs audio playback was cancelled")
                    if not chunk:
                        break
                    pending += chunk
                    usable_length = len(pending) & ~1
                    if usable_length == 0:
                        continue
                    usable, pending = pending[:usable_length], pending[usable_length:]
                    received.extend(usable)
                    samples = usable_length // 2
                    sample_count += samples
                    if play_audio and output_stream is None:
                        try:
                            if player is None:
                                player = importlib.import_module("sounddevice")
                            device = self.config.output_device if output_device is None else output_device
                            output_stream = player.OutputStream(
                                device=device, samplerate=self.config.sample_rate,
                                channels=1, dtype="int16",
                            )
                            output_stream.start()
                            with self._active_lock:
                                self._active_output_stream = output_stream
                            playback_started = self._clock()
                        except Exception:
                            raise AudioPlaybackError(
                                f"Cannot open ElevenLabs PCM playback on output device {output_device!r}"
                            ) from None
                    if play_audio:
                        try:
                            import numpy as np
                            first_audio_chunk = audio_started is None
                            if first_audio_chunk:
                                audio_started = self._clock() - started
                            output_stream.write(np.frombuffer(usable, dtype="<i2"))
                            if first_audio_chunk and on_audio_start:
                                on_audio_start()
                        except ElevenLabsError:
                            raise
                        except Exception:
                            raise AudioPlaybackError("ElevenLabs speaker playback failed") from None
                    if target:
                        if wav_file is None:
                            wav_file = wave.open(str(target), "wb")
                            wav_file.setnchannels(1)
                            wav_file.setsampwidth(2)
                            wav_file.setframerate(self.config.sample_rate)
                        wav_file.writeframesraw(usable)
                if pending:
                    raise InterruptedAudioStream("ElevenLabs stream ended with incomplete PCM audio")
                if sample_count == 0:
                    raise InterruptedAudioStream("ElevenLabs returned an empty audio stream")
                response_completed = self._clock()
                succeeded = True
        except ElevenLabsError:
            raise
        finally:
            with self._active_lock:
                self._active_response = None
                self._active_output_stream = None
            if output_stream is not None:
                try:
                    output_stream.stop()
                    output_stream.close()
                except Exception:
                    pass
            if wav_file is not None:
                wav_file.close()
            if target and not succeeded:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass

        finished = self._clock()
        memory_after, memory_peak = _process_memory()
        import numpy as np
        waveform = np.frombuffer(bytes(received), dtype="<i2").astype(np.float32) / 32768.0
        duration = sample_count / self.config.sample_rate
        synthesis_seconds = max(0.0, (response_completed or finished) - started)
        playback_seconds = max(0.0, finished - playback_started) if playback_started else 0.0
        self.last_first_audio_seconds = audio_started
        self.last_playback_seconds = playback_seconds
        return SynthesisResult(
            voice=self.config.voice_id,
            chunks=(SpeechChunk(spoken_text, waveform, self.config.sample_rate),),
            metrics=SynthesisMetrics(
                model_load_seconds=0.0,
                synthesis_seconds=synthesis_seconds,
                audio_seconds=duration,
                real_time_factor=synthesis_seconds / duration if duration else 0.0,
                process_memory_before_bytes=memory_before,
                process_memory_after_bytes=memory_after,
                process_memory_peak_bytes=memory_peak,
            ),
        )

    def save_wav(self, result: SynthesisResult, path: Path) -> Path:
        destination = Path(path).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        soundfile = importlib.import_module("soundfile")
        try:
            soundfile.write(str(destination), result.chunks[0].audio,
                            result.chunks[0].sample_rate, format="WAV", subtype="PCM_16")
        except Exception as exc:
            raise AudioPlaybackError(f"Unable to save ElevenLabs audio WAV: {type(exc).__name__}") from None
        return destination

    def play(self, result: SynthesisResult, *, output_device: int | str | None = None) -> None:
        player = self._player or importlib.import_module("sounddevice")
        device = self.config.output_device if output_device is None else output_device
        try:
            for chunk in result.chunks:
                player.play(chunk.audio, samplerate=chunk.sample_rate, device=device, blocking=True)
        except Exception:
            raise AudioPlaybackError(f"Audio playback failed for output device {device!r}") from None


def _safe_api_error_detail(body: bytes, api_key: str) -> dict[str, str]:
    """Extract only bounded, non-secret error fields from the provider response."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    detail = payload.get("detail", payload) if isinstance(payload, dict) else {}
    if isinstance(detail, list):
        detail = detail[0] if detail and isinstance(detail[0], dict) else {}
    if not isinstance(detail, dict):
        return {}
    values: dict[str, str] = {}
    for field in ("code", "type", "status", "message"):
        value = detail.get(field)
        if isinstance(value, str):
            value = value.replace(api_key, "[REDACTED]")
            value = re.sub(r"(?i)(xi-api-key|api[_ -]?key|token)(\s*[:=]\s*)[^\s,;]+", r"\1\2[REDACTED]", value)
            value = re.sub(r"https?://\S+", "[URL]", value)
            values[field] = value[:240]
    return values


def _http_error(status: int, method: str = "?", endpoint: str = "?",
                detail: dict[str, str] | None = None) -> ElevenLabsError:
    details = detail or {}
    code = details.get("code") or details.get("status")
    error_type = details.get("type")
    suffix = f" (code={code}" if code else " ("
    if error_type:
        suffix += f", type={error_type}"
    suffix += ")" if suffix else ""
    message = details.get("message")
    extra = f": {message}" if message else ""
    context = f"{method} {endpoint} returned HTTP {status}{suffix}{extra}"
    if status in (401, 403):
        code_normalized = (code or "").lower()
        if code_normalized in {"invalid_api_key", "missing_api_key", "invalid_authorization_header"}:
            diagnosis = "; check whether the API key is valid, active, and sent in xi-api-key"
        elif code_normalized in {"missing_permissions", "insufficient_permissions", "forbidden"}:
            diagnosis = "; the key is recognized but lacks permission for this endpoint"
        else:
            diagnosis = "; inspect provider error code to distinguish credentials from endpoint permission"
        return ElevenLabsAuthenticationError(f"ElevenLabs {context}{diagnosis}")
    if status == 402:
        return ElevenLabsBillingError(f"ElevenLabs {context}; billing requires attention")
    if status == 429:
        return ElevenLabsRateLimitError(f"ElevenLabs {context}; quota or rate limit reached")
    if status in (400, 404, 422):
        return ElevenLabsRequestError(f"ElevenLabs {context}; request was rejected")
    if status >= 500:
        return ElevenLabsNetworkError(f"ElevenLabs service {context}")
    return ElevenLabsError(f"ElevenLabs {context}")
