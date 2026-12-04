"""Provider selection and circuit-breaker fallback for local/online Santa TTS."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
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
from .request_budget import TTSBudgetError, remaining_budget, reserve_request
from santa.dialogue.resources import memory_status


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
        request_budget_path: Path | None = None,
        preflight_remote: bool = False,
        before_local_fallback: Callable[[], None] | None = None,
    ) -> None:
        self.provider = (provider or os.environ.get("TTS_PROVIDER", "auto")).strip().lower()
        if self.provider not in {"auto", "elevenlabs", "kokoro"}:
            raise ValueError("TTS_PROVIDER must be auto, elevenlabs, or kokoro")
        self._remote_factory = remote_factory or (lambda: ElevenLabsTTSEngine())
        self._local_speak = local_speak
        self.breaker = breaker or CircuitBreaker()
        self._remote: ElevenLabsTTSEngine | None = None
        self._request_budget_path = request_budget_path
        self._preflight_remote = preflight_remote
        self._account_preflight_complete = False
        self._before_local_fallback = before_local_fallback

    def _fallback_local(self, text: str, on_speaking: Callable[[], None]) -> dict[str, Any]:
        # In performance mode release the resident Ollama model before Kokoro's 4 GiB gate.
        if self._before_local_fallback is not None:
            self._before_local_fallback()
        return self._local_speak(text, on_speaking)

    @staticmethod
    def _sanitized(text: str) -> str:
        return ElevenLabsTTSEngine._safe_text(text)

    def cancel(self) -> None:
        if self._remote is not None:
            self._remote.cancel()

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
                result = self._fallback_local(clean, on_speaking)
                return {**result, "provider": "kokoro", "api_request_count": 0,
                        "characters_sent": 0, "fallback_reason": "API key is not configured"}
            try:
                self._remote = self._remote_factory()
            except ElevenLabsError as exc:
                self.breaker.record_failure(permanent=isinstance(exc, self._PERMANENT_FAILURES))
                if self.provider == "elevenlabs":
                    raise
                result = self._fallback_local(clean, on_speaking)
                return {**result, "provider": "kokoro", "api_request_count": 0,
                        "characters_sent": 0, "fallback_reason": _safe_error_kind(exc)}

        if not self.breaker.permits_request():
            if self.provider == "elevenlabs":
                raise ElevenLabsError("ElevenLabs circuit breaker is open")
            result = self._fallback_local(clean, on_speaking)
            return {**result, "provider": "kokoro", "api_request_count": 0,
                    "characters_sent": 0, "fallback_reason": "circuit breaker is open"}

        remote_requests_before = self._remote.request_count
        remote_chars_before = self._remote.characters_sent
        try:
            remaining_requests, remaining_characters = (remaining_budget(self._request_budget_path)
                                                         if self._request_budget_path else (1, len(clean)))
            if self._request_budget_path and (
                remaining_requests < 1 or len(clean) > remaining_characters
            ):
                raise TTSBudgetError("Approved remote TTS test budget cannot cover this response")
            if self._preflight_remote and not self._account_preflight_complete:
                reserve_characters = remaining_characters
                self._remote.verify_account_and_voice(reserve_characters=reserve_characters)
                self._account_preflight_complete = True
            if self._request_budget_path:
                memory = memory_status()
                if memory is None or memory.available_gib < 2.5:
                    available = "unknown" if memory is None else f"{memory.available_gib:.2f} GiB"
                    raise ElevenLabsError(
                        f"Available RAM {available} is below the 2.5 GiB runtime safety floor; "
                        "remote TTS was not started"
                    )
            if self._request_budget_path:
                reserve_request(clean, path=self._request_budget_path)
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
        except TTSBudgetError:
            self.breaker.record_failure(permanent=True)
            if self.provider == "elevenlabs":
                raise ElevenLabsQuotaError("Approved remote TTS test budget is exhausted") from None
            result = self._fallback_local(clean, on_speaking)
            return {
                **result,
                "provider": "kokoro",
                "api_request_count": 0,
                "characters_sent": 0,
                "fallback_reason": "approved remote TTS test budget exhausted",
            }
        except ElevenLabsError as exc:
            permanent = isinstance(exc, self._PERMANENT_FAILURES)
            self.breaker.record_failure(permanent=permanent)
            if self.provider == "elevenlabs":
                raise
            result = self._fallback_local(clean, on_speaking)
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
