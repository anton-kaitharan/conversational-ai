"""Streaming Silero probability adapter and utterance boundary state machine."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Protocol


class ProbabilityModel(Protocol):
    def probability(self, frame: Any) -> float: ...

    def reset(self) -> None: ...


class SileroOnnxModel:
    """Load the package-provided Silero ONNX model with one CPU thread."""

    def __init__(self) -> None:
        try:
            import torch
            from silero_vad import load_silero_vad
        except ImportError as exc:
            raise RuntimeError("Silero VAD ONNX dependencies are missing; install the approved STT extra") from exc
        self._torch = torch
        self._model = load_silero_vad(onnx=True)

    def probability(self, frame: Any) -> float:
        tensor = self._torch.from_numpy(frame)
        return float(self._model(tensor, 16_000).item())

    def reset(self) -> None:
        reset = getattr(self._model, "reset_states", None)
        if reset:
            reset()


@dataclass(frozen=True)
class SpeechUtterance:
    audio: Any
    speech_started_at: float
    speech_ended_at: float
    endpoint_latency_seconds: float
    truncated: bool = False


class UtteranceSegmenter:
    """Detect speech from 512-sample (32 ms at 16 kHz) frames with pre-roll."""

    def __init__(
        self,
        model: ProbabilityModel,
        *,
        threshold: float = 0.5,
        pre_roll_ms: int = 300,
        silence_ms: int = 600,
        min_speech_ms: int = 250,
        max_utterance_ms: int = 15_000,
        sample_rate: int = 16_000,
        frame_samples: int = 512,
    ) -> None:
        if not 0.0 < threshold < 1.0:
            raise ValueError("VAD threshold must be between 0 and 1")
        if min(pre_roll_ms, silence_ms, min_speech_ms, max_utterance_ms) < 0 or max_utterance_ms == 0:
            raise ValueError("VAD durations must be non-negative and maximum duration must be positive")
        self.model = model
        self.threshold = threshold
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.pre_roll_frames = max(1, round(pre_roll_ms * sample_rate / 1000 / frame_samples))
        self.silence_frames = max(1, round(silence_ms * sample_rate / 1000 / frame_samples))
        self.min_speech_frames = max(1, round(min_speech_ms * sample_rate / 1000 / frame_samples))
        self.max_frames = max(1, round(max_utterance_ms * sample_rate / 1000 / frame_samples))
        self._pre_roll: deque[Any] = deque(maxlen=self.pre_roll_frames)
        self._frames: list[Any] = []
        self._active = False
        self._speech_frames = 0
        self._quiet_frames = 0
        self._speech_started = 0.0
        self._last_speech_at = 0.0
        self.speech_start_count = 0
        self._pending: Any = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def speech_started_at(self) -> float:
        return self._speech_started

    def process_frame(self, frame: Any, *, now: float | None = None) -> SpeechUtterance | None:
        import numpy as np

        data = np.asarray(frame, dtype=np.float32).reshape(-1)
        if data.size != self.frame_samples:
            raise ValueError(f"VAD frame must contain {self.frame_samples} samples")
        timestamp = time.perf_counter() if now is None else now
        probability = self.model.probability(data)
        speech = probability >= self.threshold

        if not self._active:
            if not speech:
                self._pre_roll.append(data.copy())
                return None
            self._active = True
            self._speech_started = timestamp
            self._last_speech_at = timestamp
            self.speech_start_count += 1
            self._frames = list(self._pre_roll)
            self._frames.append(data.copy())
            self._speech_frames = 1
            self._quiet_frames = 0
            return None

        self._frames.append(data.copy())
        if speech:
            self._speech_frames += 1
            self._quiet_frames = 0
            self._last_speech_at = timestamp
        else:
            self._quiet_frames += 1

        truncated = len(self._frames) >= self.max_frames
        endpoint = self._quiet_frames >= self.silence_frames or truncated
        if not endpoint:
            return None
        if self._speech_frames < self.min_speech_frames:
            self._reset()
            return None
        utterance = SpeechUtterance(
            audio=np.concatenate(self._frames).astype(np.float32, copy=False),
            speech_started_at=self._speech_started,
            speech_ended_at=timestamp,
            endpoint_latency_seconds=max(0.0, timestamp - self._last_speech_at),
            truncated=truncated,
        )
        self._reset()
        return utterance

    def process(self, samples: Any, *, now: float | None = None) -> list[SpeechUtterance]:
        import numpy as np

        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        joined = data if self._pending is None else np.concatenate((self._pending, data))
        utterances: list[SpeechUtterance] = []
        frame_count = joined.size // self.frame_samples
        block_timestamp = time.perf_counter() if now is None else now
        for index in range(frame_count):
            start = index * self.frame_samples
            frame_timestamp = block_timestamp - (frame_count - index - 1) * (
                self.frame_samples / self.sample_rate
            )
            utterance = self.process_frame(
                joined[start:start + self.frame_samples], now=frame_timestamp
            )
            if utterance:
                utterances.append(utterance)
        consumed = frame_count * self.frame_samples
        self._pending = joined[consumed:].copy()
        return utterances

    def _reset(self) -> None:
        self._active = False
        self._frames = []
        self._speech_frames = 0
        self._quiet_frames = 0
        self._last_speech_at = 0.0
        self._pre_roll.clear()
        self._pending = None
        self.model.reset()

