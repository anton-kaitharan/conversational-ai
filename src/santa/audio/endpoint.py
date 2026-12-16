"""Bounded signal-energy endpointing with no model or audio-device imports."""

from __future__ import annotations

import math
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class EndpointConfig:
    sample_rate: int = 16000
    frame_ms: int = 20
    pre_roll_ms: int = 300
    min_speech_ms: int = 250
    trailing_ms: int = 600
    max_utterance_ms: int = 15000
    min_rms: float = 0.003
    start_ratio: float = 3.0
    end_ratio: float = 1.8
    start_frames: int = 3
    noise_alpha: float = 0.03
    continuation_confirm_frames: int = 1

    def __post_init__(self) -> None:
        values = (self.min_rms, self.start_ratio, self.end_ratio, self.noise_alpha)
        if (not all(math.isfinite(x) for x in values) or self.sample_rate != 16000
                or self.frame_ms != 20 or not 20 <= self.pre_roll_ms <= 2000
                or not 20 <= self.min_speech_ms <= self.max_utterance_ms <= 30000
                or self.pre_roll_ms > self.max_utterance_ms
                or not 20 <= self.trailing_ms <= 5000 or not 0.00001 <= self.min_rms <= 0.5
                or not 1 < self.end_ratio < self.start_ratio <= 100
                or not 1 <= self.start_frames <= 25 or not 1 <= self.continuation_confirm_frames <= 10
                or not 0 < self.noise_alpha <= 1):
            raise ValueError("Invalid endpoint configuration")
        if any(value % self.frame_ms for value in (self.pre_roll_ms, self.trailing_ms, self.max_utterance_ms)):
            raise ValueError("Buffer durations must be multiples of the frame duration")


@dataclass(frozen=True)
class Utterance:
    samples: array
    speech_ms: int
    duration_ms: int
    reason: str
    rms: float = 0.0
    peak: float = 0.0
    clipping_percent: float = 0.0
    noise_rms: float = 0.0
    start_threshold: float = 0.0
    end_threshold: float = 0.0
    raw_rms: float | None = None
    dropped_frames: int = 0
    capture_end_monotonic: float | None = None


class EnergyEndpoint:
    def __init__(self, config: EndpointConfig = EndpointConfig()) -> None:
        self.config = config
        self.frame_samples = config.sample_rate * config.frame_ms // 1000
        self.max_frames = config.max_utterance_ms // config.frame_ms
        self.pre = deque(maxlen=config.pre_roll_ms // config.frame_ms)
        self.noise_rms = config.min_rms / config.start_ratio
        self.reset()

    def reset(self) -> None:
        self.pre.clear()
        self.active = False
        self.frames: list[array] = []
        self.candidate = self.speech_frames = self.quiet_frames = 0
        self.continuation_candidate = 0

    def classify(self, frame: array, rms: float, threshold: float) -> bool:
        return rms >= threshold

    def feed(self, values: Iterable[float]) -> Utterance | None:
        frame = array("f", values)
        if len(frame) != self.frame_samples or any(not math.isfinite(x) for x in frame):
            raise ValueError("A finite, complete 20 ms mono frame is required")
        rms = math.sqrt(sum(x * x for x in frame) / len(frame))
        start = max(self.config.min_rms, self.noise_rms * self.config.start_ratio)
        end = max(self.config.min_rms / 2, self.noise_rms * self.config.end_ratio)
        classified = self.classify(frame, rms, end if self.active else start)
        self.last_diagnostic = (rms, self.noise_rms, start, end, classified, self.active, self.quiet_frames)
        if not self.active:
            self.pre.append(frame)
            if classified:
                self.candidate += 1
            else:
                self.candidate = 0
                # Exclude candidate speech and spikes from upward adaptation.
                if rms < start * 0.8:
                    self.noise_rms += self.config.noise_alpha * (rms - self.noise_rms)
            if self.candidate >= self.config.start_frames:
                self.active = True
                self.frames = list(self.pre)
                self.speech_frames = self.candidate
                self.pre.clear()
            return None
        self.frames.append(frame)
        self.continuation_candidate = self.continuation_candidate + 1 if classified else 0
        if classified:
            self.speech_frames += 1
            if self.continuation_candidate >= self.config.continuation_confirm_frames:
                self.quiet_frames = 0
            elif self.quiet_frames:
                self.quiet_frames += 1
        else:
            self.quiet_frames += 1
        limit = len(self.frames) >= self.max_frames
        ended = self.quiet_frames * self.config.frame_ms >= self.config.trailing_ms
        if not (limit or ended):
            return None
        frames, speech = self.frames[:self.max_frames], self.speech_frames * self.config.frame_ms
        self.reset()
        if speech < self.config.min_speech_ms:
            return None
        samples = array("f")
        for chunk in frames:
            samples.extend(chunk)
        rms = math.sqrt(sum(value * value for value in samples) / len(samples))
        peak = max(abs(value) for value in samples)
        clipped = sum(abs(value) >= 0.999 for value in samples) * 100 / len(samples)
        return Utterance(samples, speech, len(frames) * self.config.frame_ms, "maximum" if limit else "silence",
                         rms, peak, clipped, self.noise_rms, start, end)
