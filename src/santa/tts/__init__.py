"""Reusable TTS contracts with lazy provider exports.

Importing the lightweight ElevenLabs adapter must not import local model
adapters or their optional machine-learning dependencies.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "KokoroTTSEngine",
    "SpeechChunk",
    "SynthesisMetrics",
    "SynthesisResult",
    "TTSEngine",
    "TTSError",
    "TTSConfig",
]


def __getattr__(name: str) -> Any:
    if name in {"SpeechChunk", "SynthesisMetrics", "SynthesisResult", "TTSEngine"}:
        from . import engine

        return getattr(engine, name)
    if name in {"KokoroTTSEngine", "TTSError", "TTSConfig"}:
        from . import kokoro

        return getattr(kokoro, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
