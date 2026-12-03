"""Shared contracts and result types for local speech synthesis."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence


@dataclass(frozen=True)
class SpeechChunk:
    """One sentence or phrase produced by an engine."""

    text: str
    audio: Any
    sample_rate: int

    @property
    def duration_seconds(self) -> float:
        return len(self.audio) / self.sample_rate


@dataclass(frozen=True)
class SynthesisMetrics:
    model_load_seconds: float
    synthesis_seconds: float
    audio_seconds: float
    real_time_factor: float
    process_memory_before_bytes: int | None = None
    process_memory_after_bytes: int | None = None
    process_memory_peak_bytes: int | None = None


@dataclass(frozen=True)
class SynthesisResult:
    voice: str
    chunks: tuple[SpeechChunk, ...]
    metrics: SynthesisMetrics

    @property
    def audio_seconds(self) -> float:
        return sum(chunk.duration_seconds for chunk in self.chunks)


class TTSEngine(Protocol):
    """Reusable interface implemented by local TTS engines."""

    def load(self, voice: str | None = None) -> float:
        """Load model and voice data once; return cumulative load time."""

    def synthesize(
        self, text: str, *, voice: str | None = None, speed: float | None = None
    ) -> SynthesisResult:
        """Generate sentence-level audio chunks without playing them."""

    def save_wav(self, result: SynthesisResult, path: Path) -> Path:
        """Save a synthesis result as a WAV file."""

    def play(
        self, result: SynthesisResult, *, output_device: int | str | None = None
    ) -> None:
        """Play an existing result on the selected device until it finishes."""

    def speak(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float | None = None,
        output_device: int | str | None = None,
    ) -> SynthesisResult:
        """Synthesize and play a result on the selected audio device."""


def chunks_as_sequence(chunks: Sequence[SpeechChunk]) -> tuple[SpeechChunk, ...]:
    """Normalize a sequence to the immutable public result type."""

    return tuple(chunks)
