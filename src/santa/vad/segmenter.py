"""Streaming Silero probability adapter and utterance boundary state machine."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Callable, Protocol


class ProbabilityModel(Protocol):
    def probability(self, frame: Any) -> float: ...

    def reset(self) -> None: ...


class SileroOnnxModel:
    """Run the bundled Silero ONNX model directly on CPU without importing PyTorch."""

    def __init__(self, *, on_stage: Callable[[str], None] | None = None) -> None:
        self._on_stage = on_stage or (lambda _stage: None)
        try:
            self._on_stage("importing_onnxruntime")
            import numpy as np
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "Silero VAD ONNX dependencies are missing; install the approved STT extra"
            ) from exc
        self._np = np
        self._on_stage("onnxruntime_imported")

        # Resolve the package's checked-in model asset without importing silero_vad.model,
        # which imports Torch even for its ONNX execution path.
        package = find_spec("silero_vad")
        if package is None or package.origin is None:
            raise RuntimeError("The installed Silero VAD package could not be located")
        model_path = Path(package.origin).parent / "data" / "silero_vad.onnx"
        if not model_path.is_file():
            raise RuntimeError("The bundled Silero ONNX model is missing from the installed package")
        self._on_stage("loading_cached_vad_model")
        self._on_stage("initializing_onnx_session")
        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = 1
        try:
            self._session = ort.InferenceSession(
                str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise RuntimeError(f"Unable to initialize Silero ONNX CPU session: {type(exc).__name__}: {exc}") from exc
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)
        self._sample_rate = np.asarray(16_000, dtype=np.int64)
        self._on_stage("onnx_session_ready")

    def probability(self, frame: Any) -> float:
        audio = self._np.asarray(frame, dtype=self._np.float32).reshape(-1)
        if audio.size != 512:
            raise ValueError("Silero ONNX input must contain 512 samples at 16 kHz")
        model_input = self._np.concatenate((self._context, audio.reshape(1, -1)), axis=1)
        output, self._state = self._session.run(
            None, {"input": model_input, "state": self._state, "sr": self._sample_rate}
        )
        self._context = model_input[:, -64:].copy()
        return float(output.reshape(-1)[0])

    def reset(self) -> None:
        self._state.fill(0)
        self._context.fill(0)


@dataclass(frozen=True)
class SpeechUtterance:
    audio: Any
    speech_started_at: float
    speech_ended_at: float
    endpoint_latency_seconds: float
    truncated: bool = False
    raw_audio: Any = None
    vad_confidence: float | None = None
    speech_frames: int = 0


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
        self._raw_pre_roll: deque[Any] = deque(maxlen=self.pre_roll_frames)
        self._frames: list[Any] = []
        self._raw_frames: list[Any] = []
        self._speech_probabilities: list[float] = []
        self._active = False
        self._speech_frames = 0
        self._quiet_frames = 0
        self._speech_started = 0.0
        self._last_speech_at = 0.0
        self.speech_start_count = 0
        self._pending: Any = None
        self._raw_pending: Any = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def speech_started_at(self) -> float:
        return self._speech_started

    def process_frame(self, frame: Any, *, raw_frame: Any | None = None,
                      now: float | None = None) -> SpeechUtterance | None:
        import numpy as np

        data = np.asarray(frame, dtype=np.float32).reshape(-1)
        raw = data if raw_frame is None else np.asarray(raw_frame, dtype=np.float32).reshape(-1)
        if data.size != self.frame_samples:
            raise ValueError(f"VAD frame must contain {self.frame_samples} samples")
        if raw.size != self.frame_samples:
            raise ValueError(f"Raw audio frame must contain {self.frame_samples} samples")
        timestamp = time.perf_counter() if now is None else now
        probability = self.model.probability(data)
        speech = probability >= self.threshold

        if not self._active:
            if not speech:
                self._pre_roll.append(data.copy())
                self._raw_pre_roll.append(raw.copy())
                return None
            self._active = True
            self._speech_started = timestamp
            self._last_speech_at = timestamp
            self.speech_start_count += 1
            self._frames = list(self._pre_roll)
            self._frames.append(data.copy())
            self._raw_frames = list(self._raw_pre_roll)
            self._raw_frames.append(raw.copy())
            self._speech_frames = 1
            self._speech_probabilities = [probability]
            self._quiet_frames = 0
            return None

        self._frames.append(data.copy())
        self._raw_frames.append(raw.copy())
        if speech:
            self._speech_frames += 1
            self._speech_probabilities.append(probability)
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
            raw_audio=np.concatenate(self._raw_frames).astype(np.float32, copy=False),
            vad_confidence=(float(np.mean(self._speech_probabilities)) if self._speech_probabilities else None),
            speech_frames=self._speech_frames,
        )
        self._reset()
        return utterance

    def process(self, samples: Any, *, raw_samples: Any | None = None,
                now: float | None = None) -> list[SpeechUtterance]:
        import numpy as np

        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        raw_data = data if raw_samples is None else np.asarray(raw_samples, dtype=np.float32).reshape(-1)
        if raw_data.size != data.size:
            raise ValueError("Raw and processed audio must contain the same number of samples")
        joined = data if self._pending is None else np.concatenate((self._pending, data))
        raw_joined = raw_data if self._raw_pending is None else np.concatenate((self._raw_pending, raw_data))
        utterances: list[SpeechUtterance] = []
        frame_count = joined.size // self.frame_samples
        block_timestamp = time.perf_counter() if now is None else now
        for index in range(frame_count):
            start = index * self.frame_samples
            frame_timestamp = block_timestamp - (frame_count - index - 1) * (
                self.frame_samples / self.sample_rate
            )
            utterance = self.process_frame(
                joined[start:start + self.frame_samples], raw_frame=raw_joined[start:start + self.frame_samples],
                now=frame_timestamp
            )
            if utterance:
                utterances.append(utterance)
        consumed = frame_count * self.frame_samples
        self._pending = joined[consumed:].copy()
        self._raw_pending = raw_joined[consumed:].copy()
        return utterances

    def _reset(self) -> None:
        self._active = False
        self._frames = []
        self._raw_frames = []
        self._speech_probabilities = []
        self._speech_frames = 0
        self._quiet_frames = 0
        self._last_speech_at = 0.0
        self._pre_roll.clear()
        self._raw_pre_roll.clear()
        self._pending = None
        self._raw_pending = None
        self.model.reset()

