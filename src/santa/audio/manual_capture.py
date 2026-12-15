"""Operator-triggered, bounded microphone capture for cloud STT validation."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from santa.audio.wav_pcm import SAMPLE_RATE as RATE, wav_from_pcm


@dataclass(frozen=True)
class CaptureResult:
    wav: bytes
    raw_rms: float
    rms: float
    peak: float
    clipping_percent: float
    source_rate: int
    channels: int
    channel_rms: tuple[float, ...]
    mono_retention: float


def record_microphone(seconds: float, device: int | None, gain: float) -> CaptureResult:
    """Capture in memory only. Audio dependencies are imported only on demand."""
    if not math.isfinite(seconds) or not 1 <= seconds <= 30 or not 0.1 <= gain <= 4:
        raise ValueError("Duration must be 1–30 seconds and gain 0.1–4.0")
    import numpy as np
    from santa.audio.capture import MicrophoneCapture

    target = round(seconds * RATE)
    chunks = []
    raw_energy = energy = 0.0
    peak = clipped = count = 0
    channel_energy: list[float] = []
    retention_sum = 0.0
    deadline = time.monotonic() + seconds + 8
    with MicrophoneCapture(device=device, target_rate=RATE, gain=gain) as capture:
        source_rate, channels = capture.source_rate, capture.channels
        while count < target:
            if time.monotonic() >= deadline:
                raise TimeoutError("Microphone recording timed out")
            try:
                processed, raw, diagnostics = capture.read_with_diagnostics(timeout=0.5)
            except TimeoutError:
                continue
            take = min(target - count, len(processed))
            if not take:
                continue
            processed, raw = processed[:take], raw[:take]
            raw_energy += float(np.sum(np.square(raw, dtype=np.float64)))
            energy += float(np.sum(np.square(processed, dtype=np.float64)))
            peak = max(peak, float(np.max(np.abs(processed))))
            clipped += int(np.count_nonzero(np.abs(processed) >= 0.999))
            channel_levels = diagnostics.get("channel_rms", [])
            if isinstance(channel_levels, list):
                while len(channel_energy) < len(channel_levels):
                    channel_energy.append(0.0)
                for index, level in enumerate(channel_levels):
                    channel_energy[index] += float(level) ** 2 * take
            retention_sum += float(diagnostics.get("mono_retention", 1.0)) * take
            chunks.append(processed)
            count += take
    samples = np.concatenate(chunks)
    pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2").tobytes()
    return CaptureResult(wav_from_pcm(pcm), math.sqrt(raw_energy / count),
                         math.sqrt(energy / count), peak, clipped * 100 / count, source_rate, channels,
                         tuple(math.sqrt(value / count) for value in channel_energy), retention_sum / count)
