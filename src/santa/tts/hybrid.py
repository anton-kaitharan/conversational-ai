"""Provider selection and circuit-breaker fallback for local/online Santa TTS."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable

from .elevenlabs import (
    BillingSafetyError,
    ElevenLabsAuthenticationError,
    ElevenLabsBillingError,
    ElevenLabsConfig,
    ElevenLabsError,
    ElevenLabsQuotaError,
    ElevenLabsRateLimitError,
    ElevenLabsRequestError,
    ElevenLabsTTSEngine,
    ElevenLabsTimeout,
)


@dataclass
class CircuitBreaker:
    failure_threshold: int = 2
    reset_after_seconds: float = 30.0
    failures: int = 0
    opened_until: float = 0.0
    permanently_open: bool = False
    clock: Callable[[], float] = time.monotonic

    def permits_request(self) -> bool:
        if self.permanently_open:
            return False
        if self.opened_until and self.clock() < self.opened_until:
            return False
        if self.opened_until:
            self.opened_until = 0.0
            self.failures = 0
        return True

    def record_success(self) -> None:
        self.failures = 0
        self.opened_until = 0.0

    def record_failure(self, *, permanent: bool = False) -> None:
        self.failures += 1
        if permanent:
            self.permanently_open = True
        elif self.failures >= self.failure_threshold:
            self.opened_until = self.clock() + self.reset_after_seconds


class HybridTTSEngine:
    """Use ElevenLabs lazily, with Kokoro executed only after offline fallback."""

    _PERMANENT_FAILURES = (
        BillingSafetyError, ElevenLabsAuthenticationError, ElevenLabsQuotaError,
        ElevenLabsBillingError, ElevenLabsRateLimitError, ElevenLabsRequestError,
    )

    def __init__(
        self,
        *,
        provider: str | None = None,
        remote_factory: Callable[[], ElevenLabsTTSEngine] | None = None,
        local_speak: Callable[[str, Callable[[], None]], dict[str, Any]],
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.provider = (provider or os.environ.get("TTS_PROVIDER", "auto")).strip().lower()
        if self.provider not in {"auto", "elevenlabs", "kokoro"}:
            raise ValueError("TTS_PROVIDER must be auto, elevenlabs, or kokoro")
        self._remote_factory = remote_factory or (lambda: ElevenLabsTTSEngine())
        self._local_speak = local_speak
        self.breaker = breaker or CircuitBreaker()
        self._remote: ElevenLabsTTSEngine | None = None

    @staticmethod
    def _sanitized(text: str) -> str:
        return ElevenLabsTTSEngine._safe_text(text)

    def speak(self, text: str, *, output_device: int | str | None,
              on_speaking: Callable[[], None]) -> dict[str, Any]:
        clean = self._sanitized(text)
        if self.provider == "kokoro":
            # This branch never constructs a client or opens any network connection.
            result = self._local_speak(clean, on_speaking)
            return {**result, "provider": "kokoro", "api_request_count": 0,
                    "characters_sent": 0, "fallback_reason": ""}

        if self._remote is None:
            config = ElevenLabsConfig.from_environment()
            if not config.api_key:
                if self.provider == "elevenlabs":
                    raise ElevenLabsAuthenticationError("ELEVENLABS_API_KEY is not configured")
                result = self._local_speak(clean, on_speaking)
                return {**result, "provider": "kokoro", "api_request_count": 0,
                        "characters_sent": 0, "fallback_reason": "API key is not configured"}
            try:
                self._remote = self._remote_factory()
            except ElevenLabsError as exc:
                self.breaker.record_failure(permanent=isinstance(exc, self._PERMANENT_FAILURES))
                if self.provider == "elevenlabs":
                    raise
                result = self._local_speak(clean, on_speaking)
                return {**result, "provider": "kokoro", "api_request_count": 0,
                        "characters_sent": 0, "fallback_reason": _safe_error_kind(exc)}

        if not self.breaker.permits_request():
            if self.provider == "elevenlabs":
                raise ElevenLabsError("ElevenLabs circuit breaker is open")
            result = self._local_speak(clean, on_speaking)
            return {**result, "provider": "kokoro", "api_request_count": 0,
                    "characters_sent": 0, "fallback_reason": "circuit breaker is open"}

        remote_requests_before = self._remote.request_count
        remote_chars_before = self._remote.characters_sent
        try:
            result = self._remote.speak_streaming(
                clean, output_device=output_device, on_audio_start=on_speaking
            )
            self.breaker.record_success()
            return {
                "provider": "elevenlabs",
                "load_seconds": 0.0,
                "synthesis_seconds": result.metrics.synthesis_seconds,
                "first_audio_seconds": getattr(self._remote, "last_first_audio_seconds", None),
                "playback_seconds": getattr(self._remote, "last_playback_seconds", 0.0),
                "audio_seconds": result.audio_seconds,
                "real_time_factor": result.metrics.real_time_factor,
                "process_memory_peak_bytes": result.metrics.process_memory_peak_bytes or 0,
                "api_request_count": self._remote.request_count - remote_requests_before,
                "characters_sent": self._remote.characters_sent - remote_chars_before,
                "fallback_reason": "",
            }
        except ElevenLabsError as exc:
            permanent = isinstance(exc, self._PERMANENT_FAILURES)
            self.breaker.record_failure(permanent=permanent)
            if self.provider == "elevenlabs":
                raise
            result = self._local_speak(clean, on_speaking)
            return {
                **result,
                "provider": "kokoro",
                "api_request_count": self._remote.request_count - remote_requests_before,
                "characters_sent": self._remote.characters_sent - remote_chars_before,
                "fallback_reason": _safe_error_kind(exc),
            }


def _safe_error_kind(error: Exception) -> str:
    """Describe failure type only; avoid echoing provider bodies or request details."""
    return type(error).__name__
