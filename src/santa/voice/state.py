"""Explicit runtime states and legal transitions for the half-duplex loop."""

from __future__ import annotations

from enum import StrEnum
import threading
from typing import Callable


class ConversationState(StrEnum):
    INITIALIZING = "INITIALIZING"
    LISTENING = "LISTENING"
    SPEECH_DETECTED = "SPEECH_DETECTED"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SYNTHESIZING = "SYNTHESIZING"
    SPEAKING = "SPEAKING"
    RECOVERING = "RECOVERING"
    STOPPED = "STOPPED"


_TRANSITIONS = {
    ConversationState.INITIALIZING: {ConversationState.LISTENING, ConversationState.STOPPED},
    ConversationState.LISTENING: {
        ConversationState.SPEECH_DETECTED, ConversationState.SPEAKING,
        ConversationState.RECOVERING, ConversationState.STOPPED,
    },
    ConversationState.SPEECH_DETECTED: {
        ConversationState.TRANSCRIBING, ConversationState.RECOVERING, ConversationState.STOPPED,
    },
    ConversationState.TRANSCRIBING: {
        ConversationState.THINKING, ConversationState.LISTENING,
        ConversationState.RECOVERING, ConversationState.STOPPED,
    },
    ConversationState.THINKING: {
        ConversationState.SYNTHESIZING, ConversationState.LISTENING,
        ConversationState.RECOVERING, ConversationState.STOPPED,
    },
    ConversationState.SYNTHESIZING: {
        ConversationState.SPEAKING, ConversationState.LISTENING,
        ConversationState.RECOVERING, ConversationState.STOPPED,
    },
    ConversationState.SPEAKING: {
        ConversationState.RECOVERING, ConversationState.LISTENING, ConversationState.STOPPED,
    },
    ConversationState.RECOVERING: {ConversationState.LISTENING, ConversationState.STOPPED},
    ConversationState.STOPPED: set(),
}


class InvalidStateTransition(RuntimeError):
    """Raised when the coordinator attempts an illegal or overlapping stage."""


class ConversationStateMachine:
    def __init__(self, on_change: Callable[[ConversationState], None] | None = None) -> None:
        self.state = ConversationState.INITIALIZING
        self.on_change = on_change
        self._lock = threading.RLock()

    def transition(self, target: ConversationState) -> None:
        with self._lock:
            if target not in _TRANSITIONS[self.state]:
                raise InvalidStateTransition(f"Cannot transition from {self.state} to {target}")
            self.state = target
            if self.on_change:
                self.on_change(target)
