"""Dependency-free Groq transcription client and per-run usage limits."""

from __future__ import annotations

import array
import http.client
import io
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from santa.audio.wav_pcm import SAMPLE_RATE as RATE, wav_from_pcm

ENDPOINT = "https://api.groq.com/openai/v1/audio/transcriptions"
USER_AGENT = "ConversationalOlaf/1.0"
MODEL = "whisper-large-v3-turbo"
USD_PER_HOUR = 0.04
MAX_SECONDS = 60
MAX_FILE_BYTES = 25_000_000


class GroqSTTError(RuntimeError):
    """A sanitized error that is safe to show to the operator."""


@dataclass(frozen=True)
class GroqSTTConfig:
    api_key: str = field(repr=False)
    model: str = MODEL
    language: str = "en"
    prompt: str = ""
    timeout: float = 30.0

    @classmethod
    def from_environment(cls) -> "GroqSTTConfig":
        try:
            timeout = float(os.environ.get("GROQ_STT_TIMEOUT_SECONDS", "30"))
        except ValueError:
            raise GroqSTTError("Invalid Groq STT timeout") from None
        return cls(os.environ.get("GROQ_API_KEY", "").strip(),
                   os.environ.get("GROQ_STT_MODEL", MODEL).strip(),
                   os.environ.get("GROQ_STT_LANGUAGE", "en").strip(),
                   os.environ.get("GROQ_STT_PROMPT", "").strip(), timeout)

    def validate(self) -> None:
        if not self.api_key or any(ord(c) < 33 or ord(c) > 126 for c in self.api_key):
            raise GroqSTTError("GROQ_API_KEY is missing or invalid")
        if self.model != MODEL:
            raise GroqSTTError("This validator only supports whisper-large-v3-turbo")
        if self.language and not re.fullmatch(r"[a-z]{2}", self.language):
            raise GroqSTTError("Language must be a two-letter ISO code or empty for detection")
        if not 1 <= self.timeout <= 120 or len(self.prompt) > 800:
            raise GroqSTTError("Timeout must be 1–120 seconds and prompt at most 800 characters")


def read_wav(path: Path) -> bytes:
    """Convert PCM16 mono/stereo WAV to 16 kHz mono entirely in memory."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise GroqSTTError("WAV exceeds the 25 MB upload limit")
        with wave.open(str(path), "rb") as src:
            rate, channels = src.getframerate(), src.getnchannels()
            if src.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                raise GroqSTTError("Use a mono or stereo 16-bit PCM WAV at 8–192 kHz")
            raw = src.readframes(rate * MAX_SECONDS + 1)
    except (OSError, wave.Error, EOFError):
        raise GroqSTTError("Unable to read the selected PCM WAV") from None
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) - len(raw) % (2 * channels)])
    if sys.byteorder != "little":
        samples.byteswap()
    frames = len(samples) // channels
    if not frames or frames > rate * MAX_SECONDS:
        raise GroqSTTError("Audio must be between 0.01 and 60 seconds")
    def mono_at(index: int) -> float:
        offset = index * channels
        return sum(samples[offset:offset + channels]) / channels
    count = max(1, round(frames * RATE / rate))
    output = array.array("h")
    for index in range(count):
        pos = index * rate / RATE
        left = min(int(pos), frames - 1)
        fraction = pos - left
        value = mono_at(left) * (1 - fraction) + mono_at(min(left + 1, frames - 1)) * fraction
        output.append(max(-32768, min(32767, round(value))))
    if sys.byteorder != "little":
        output.byteswap()
    return wav_from_pcm(output.tobytes())


def audio_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav), "rb") as src:
            if (src.getnchannels(), src.getsampwidth(), src.getframerate(), src.getcomptype()) != (1, 2, RATE, "NONE"):
                raise GroqSTTError("Upload audio must be 16 kHz mono PCM16 WAV")
            data = src.readframes(RATE * MAX_SECONDS + 1)
            if len(data) % 2:
                raise GroqSTTError("Incomplete PCM sample")
            return len(data) / (2 * RATE)
    except (wave.Error, EOFError):
        raise GroqSTTError("Invalid WAV audio") from None


def billed_seconds(seconds: float) -> int:
    if not math.isfinite(seconds) or not 0.01 <= seconds <= MAX_SECONDS:
        raise GroqSTTError("Audio must be between 0.01 and 60 seconds")
    return max(10, math.ceil(seconds))


def estimated_cost(seconds: float) -> float:
    return seconds / 3600 * USD_PER_HOUR


@dataclass
class Budget:
    max_requests: int
    max_audio_seconds: float
    max_billable_seconds: int
    requests: int = 0
    audio_used: float = 0
    billable_used: int = 0

    def __post_init__(self) -> None:
        if (type(self.max_requests) is not int or self.max_requests < 1
                or type(self.max_billable_seconds) is not int or self.max_billable_seconds < 10
                or not math.isfinite(self.max_audio_seconds) or self.max_audio_seconds < 0.01
                or self.requests != 0 or self.audio_used != 0 or self.billable_used != 0):
            raise GroqSTTError("Invalid explicit test budget")

    def reserve(self, seconds: float) -> None:
        billed = billed_seconds(seconds)
        if (self.requests + 1 > self.max_requests or self.audio_used + seconds > self.max_audio_seconds + 1e-6
                or self.billable_used + billed > self.max_billable_seconds):
            raise GroqSTTError("Approved request or audio budget would be exceeded")
        self.requests += 1
        self.audio_used += seconds
        self.billable_used += billed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _open(request: urllib.request.Request, timeout: float) -> Any:
    from santa.cloud_dashboard.network_guard import require_loopback
    require_loopback(request.full_url)
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def sanitized_http_error(exc: urllib.error.HTTPError) -> str:
    """Use only recognized codes from the bounded error body, never server text."""
    reason = {401: "authentication rejected", 403: "permission denied", 429: "rate limit reached",
              400: "invalid audio or request", 402: "billing restriction"}.get(exc.code, "service error")
    if exc.code == 403:
        try:
            payload = json.loads(exc.read(65537))
            code = payload.get("error", {}).get("code")
            if code == "model_permission_blocked_org":
                reason = "model_permission_blocked_org (organization model permission)"
            elif code == "model_permission_blocked_project":
                reason = "model_permission_blocked_project (project model permission)"
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return f"Groq HTTP {exc.code}: {reason}; no retry made"


def multipart(wav: bytes, config: GroqSTTConfig, *, boundary: str | None = None) -> tuple[bytes, str]:
    boundary = boundary or ("santa-" + secrets.token_hex(16))
    if not re.fullmatch(r'santa-[0-9a-f]{32}', boundary):
        raise GroqSTTError('Invalid multipart boundary')
    parts = []
    fields = {"model": config.model, "response_format": "json"}
    if config.language:
        fields["language"] = config.language
    if config.prompt:
        fields["prompt"] = config.prompt
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
                     + value.encode("utf-8") + b"\r\n")
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                 'Content-Type: audio/wav\r\n\r\n'.encode() + wav + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


@dataclass(frozen=True)
class Transcription:
    text: str
    latency_seconds: float
    audio_seconds: float
    billable_seconds: int
    estimated_usd: float


class GroqSTT:
    def __init__(self, config: GroqSTTConfig, budget: Budget, *, opener: Callable[..., Any] = _open) -> None:
        config.validate()
        self.config, self.budget, self._open = config, budget, opener

    def transcribe(self, wav: bytes, *, cancel: threading.Event | None = None) -> Transcription:
        if cancel is not None and cancel.is_set():
            raise GroqSTTError("Transcription cancelled")
        seconds = audio_seconds(wav)
        body, content_type = multipart(wav, self.config)
        request = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.config.api_key}", "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        })
        if cancel is not None and cancel.is_set():
            raise GroqSTTError("Transcription cancelled")
        from santa.cloud_dashboard.bound_transport import require_authorized_destination
        require_authorized_destination(request.full_url, self._open)
        self.budget.reserve(seconds)  # Failed attempts remain counted for this run.
        started = time.perf_counter()
        try:
            with self._open(request, timeout=self.config.timeout) as response:
                chunks = []
                size = 0
                while size <= 1_000_000:
                    if cancel is not None and cancel.is_set():
                        raise GroqSTTError("Transcription cancelled")
                    chunk = response.read(min(65536, 1_000_001 - size))
                    if cancel is not None and cancel.is_set():
                        raise GroqSTTError("Transcription cancelled")
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                raw = b"".join(chunks)
        except urllib.error.HTTPError as exc:
            raise GroqSTTError(sanitized_http_error(exc)) from None
        except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException, ValueError):
            raise GroqSTTError("Groq network or request timeout error; no retry made") from None
        elapsed = time.perf_counter() - started
        try:
            if len(raw) > 1_000_000:
                raise ValueError
            text = json.loads(raw)["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise GroqSTTError("Groq returned an empty or invalid transcript; no retry made") from None
        billed = billed_seconds(seconds)
        if cancel is not None and cancel.is_set():
            raise GroqSTTError("Transcription cancelled")
        return Transcription(text.strip(), elapsed, seconds, billed, estimated_cost(billed))
