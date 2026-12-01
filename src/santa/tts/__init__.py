"""Reusable TTS contract and local Kokoro implementation."""

from .engine import SpeechChunk, SynthesisMetrics, SynthesisResult, TTSEngine
from .kokoro import KokoroTTSEngine, TTSError, TTSConfig

__all__ = [
    "KokoroTTSEngine",
    "SpeechChunk",
    "SynthesisMetrics",
    "SynthesisResult",
    "TTSEngine",
    "TTSError",
    "TTSConfig",
]
