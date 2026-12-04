"""No-network PCM streaming shim for testing the audio handoff and timing path."""

from __future__ import annotations

import importlib
import time
from typing import Any, Callable


def speak_mock_stream(
    *,
    output_device: int | str | None,
    on_audio_handoff: Callable[[], None],
    output_factory: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    first_chunk_delay_seconds: float = 0.15,
    chunk_count: int = 6,
    frames_per_chunk: int = 1024,
) -> dict[str, float | int | str]:
    """Write deterministic silent int16 PCM chunks through the local audio API.

    This mimics chunked remote delivery and device output without constructing an
    ElevenLabs client, opening a network connection, or importing ML packages.
    """
    if first_chunk_delay_seconds < 0 or chunk_count < 1 or frames_per_chunk < 1:
        raise ValueError("mock stream delay must be nonnegative and chunk/frame counts positive")
    started = time.perf_counter()
    sleep(first_chunk_delay_seconds)
    sounddevice = importlib.import_module("sounddevice")
    factory = output_factory or sounddevice.RawOutputStream
    stream = factory(
        device=output_device, samplerate=24_000, channels=1, dtype="int16", blocksize=frames_per_chunk,
    )
    frames_written = 0
    first_audio_seconds: float | None = None
    stream.start()
    try:
        chunk = bytes(frames_per_chunk * 2)  # mono signed 16-bit PCM silence
        for _ in range(chunk_count):
            stream.write(chunk)
            frames_written += frames_per_chunk
            if first_audio_seconds is None:
                first_audio_seconds = time.perf_counter() - started
                on_audio_handoff()
    finally:
        stream.stop()
        stream.close()
    elapsed = time.perf_counter() - started
    audio_seconds = frames_written / 24_000
    return {
        "provider": "mock-elevenlabs-stream",
        "load_seconds": 0.0,
        "synthesis_seconds": elapsed,
        "first_audio_seconds": first_audio_seconds or elapsed,
        "audio_api_call_seconds": elapsed - (first_audio_seconds or 0.0),
        "playback_seconds": elapsed,
        "audio_seconds": audio_seconds,
        "real_time_factor": elapsed / audio_seconds,
        "api_request_count": 0,
        "characters_sent": 0,
        "process_memory_peak_bytes": 0,
        "fallback_reason": "mock silent PCM; no ElevenLabs request was made",
    }
