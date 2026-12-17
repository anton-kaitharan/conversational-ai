"""Standalone Fish Audio WAV validation client. No local model imports or retries."""

from __future__ import annotations

import ctypes
import http.client
import io
import json
import os
import struct
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass
from typing import Any, Callable

ENDPOINT = "https://api.fish.audio/v1/tts"
VOICE_ID = "9008533e334c4452839ab9df2fe5a078"
MODEL_ID = "s3-pro-free"
MAX_AUDIO_BYTES = 16 * 1024 * 1024


def serialize_tts_request(text: str, voice: str, *, streaming: bool = False,
                          sample_rate: int = 44100) -> bytes:
    """Build the exact Fish request body used for authorization and sending."""
    if not isinstance(text, str) or not isinstance(voice, str):
        raise ValueError('Fish request text and voice must be strings')
    body = {'text': text, 'reference_id': voice, 'format': 'pcm' if streaming else 'wav'}
    if streaming:
        if type(sample_rate) is not int or sample_rate <= 0:
            raise ValueError('Fish PCM sample rate must be positive')
        body['sample_rate'] = sample_rate
    return json.dumps(body).encode('utf-8')


def configured_api_key() -> str:
    """Accept the project name and the common Fish Audio environment alias."""
    return os.environ.get("FISH_API_KEY", "").strip() or os.environ.get("FISH_AUDIO_API_KEY", "").strip()


class FishAudioError(RuntimeError):
    """A sanitized failure safe to display to the operator."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _open(request: urllib.request.Request, timeout: float) -> Any:
    from santa.cloud_dashboard.network_guard import require_loopback
    require_loopback(request.full_url)
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def peak_working_set_mib() -> float | None:
    if os.name != "nt":
        return None
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                    ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
                    ("rest", ctypes.c_size_t * 6)]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None
    return round(counters.peak / 1024**2, 2)


def _audio_offset(data: bytes) -> int | None:
    """Find the first WAV data byte even when headers span network chunks."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    offset = 12
    while offset + 8 <= len(data):
        kind, size = data[offset:offset + 4], struct.unpack_from("<I", data, offset + 4)[0]
        if kind == b"data":
            return offset + 8 if len(data) > offset + 8 else None
        offset += 8 + size + (size % 2)
    return None


@dataclass(frozen=True)
class FishResult:
    wav: bytes
    first_audio_seconds: float
    generation_seconds: float
    duration_seconds: float
    peak_ram_mib: float | None


class FishAudioClient:
    def __init__(self, api_key: str, *, voice_id: str = VOICE_ID, model_id: str = MODEL_ID,
                 opener: Callable[..., Any] = _open) -> None:
        if not api_key.strip():
            raise FishAudioError("FISH_API_KEY is not configured")
        if any(ord(char) < 33 or ord(char) > 126 for char in api_key.strip()):
            raise FishAudioError("FISH_API_KEY contains invalid characters")
        if voice_id != VOICE_ID or model_id != MODEL_ID:
            raise FishAudioError("Validation requires the selected voice and s3-pro-free model")
        self._key = api_key.strip()
        self._voice = voice_id
        self._model = model_id
        self._open = opener

    def synthesize(self, text: str) -> FishResult:
        body = serialize_tts_request(text, self._voice)
        request = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
            "Authorization": f"Bearer {self._key}", "Content-Type": "application/json", "model": self._model,
        })
        from santa.cloud_dashboard.bound_transport import require_authorized_destination
        require_authorized_destination(request.full_url, self._open)
        started = time.perf_counter()
        first_audio = None
        received = bytearray()
        try:
            with self._open(request, timeout=30.0) as response:
                read = getattr(response, "read1", response.read)
                while True:
                    if time.perf_counter() - started > 90:
                        raise FishAudioError("Fish Audio generation exceeded the 90-second deadline")
                    chunk = read(4096)
                    if not chunk:
                        break
                    received.extend(chunk)
                    if len(received) > MAX_AUDIO_BYTES:
                        raise FishAudioError("Fish Audio response exceeded the 16 MiB limit")
                    if first_audio is None and _audio_offset(received) is not None:
                        first_audio = time.perf_counter() - started
        except urllib.error.HTTPError as exc:
            reason = {401: "authentication rejected", 403: "permission denied",
                      402: "insufficient credits or billing restriction", 404: "voice or endpoint unavailable",
                      400: "invalid request or unavailable voice", 429: "rate limit reached"}.get(
                          exc.code, "service request failed")
            raise FishAudioError(f"Fish Audio HTTP {exc.code}: {reason}; no retry made") from None
        except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException, ValueError):
            raise FishAudioError("Fish Audio network or timeout error; no retry made") from None
        elapsed = time.perf_counter() - started
        try:
            with wave.open(io.BytesIO(received), "rb") as audio:
                rate, channels, width = audio.getframerate(), audio.getnchannels(), audio.getsampwidth()
                frames = len(audio.readframes(MAX_AUDIO_BYTES // max(1, channels * width))) // (channels * width)
                duration = frames / rate
        except (wave.Error, EOFError, ZeroDivisionError, ValueError):
            raise FishAudioError("Fish Audio did not return a valid PCM WAV; no retry made") from None
        if not duration or first_audio is None:
            raise FishAudioError("Fish Audio returned empty WAV audio; no retry made")
        return FishResult(bytes(received), first_audio, elapsed, duration, peak_working_set_mib())
