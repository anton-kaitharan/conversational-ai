"""Offline-only contracts for experimental speculative voice execution.

This package is deliberately not imported by the live dashboard or cloud
session controller. It contains no provider transports or device adapters.
"""

from .contracts import (
    AudioTransport,
    BudgetAdapter,
    BudgetCapability,
    BudgetExhausted,
    BudgetProvider,
    BudgetRequest,
    BudgetScope,
    BudgetUnits,
    CancellationToken,
    LLMClient,
    SpeculativeDraft,
    STTStream,
    TTSStream,
    TranscriptEvent,
    TranscriptEventKind,
    TurnSpeculationState,
    TurnStatus,
)
from .coordinator import SpeculationCoordinator, normalize_transcript

__all__ = [
    "AudioTransport",
    "BudgetAdapter",
    "BudgetCapability",
    "BudgetExhausted",
    "BudgetProvider",
    "BudgetRequest",
    "BudgetScope",
    "BudgetUnits",
    "CancellationToken",
    "LLMClient",
    "SpeculativeDraft",
    "SpeculationCoordinator",
    "STTStream",
    "TTSStream",
    "TranscriptEvent",
    "TranscriptEventKind",
    "TurnSpeculationState",
    "TurnStatus",
    "normalize_transcript",
]
