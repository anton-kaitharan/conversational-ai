"""Play an optional pre-cached service notice without loading a speech model."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

_LOGGER = logging.getLogger(__name__)
MAX_NOTICE_BYTES = 10 * 1024 * 1024


def play_cached_service_notice(
    path: Path | None, *, output_device: int | str | None,
    on_audio_handoff: Callable[[], None],
) -> dict[str, float | bool]:
    """Play a bounded local WAV notice if configured; never invokes Kokoro or networking."""
    if path is None:
        return {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
    try:
        if not path.is_file():
            return {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
        if path.stat().st_size > MAX_NOTICE_BYTES:
            _LOGGER.warning("Cached service notice exceeds the 10 MiB limit; skipping playback")
            return {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
        import sounddevice as sd
        import soundfile as sf
        import time

        info = sf.info(str(path))
        if info.frames <= 0 or info.duration > 30 or info.channels not in (1, 2):
            _LOGGER.warning("Cached service notice has unsupported duration or channel count; skipping")
            return {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
        started = time.perf_counter()
        data, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
        sd.play(data, samplerate=int(sample_rate), device=output_device, blocking=False)
        on_audio_handoff()
        sd.wait()
        return {
            "audio_played": True,
            "no_audio": False,
            "playback_seconds": time.perf_counter() - started,
            "audio_seconds": info.duration,
        }
    except Exception as exc:
        _LOGGER.warning("Cached service notice playback failed (%s); continuing without it", type(exc).__name__)
        return {"audio_played": False, "no_audio": True, "playback_seconds": 0.0}
