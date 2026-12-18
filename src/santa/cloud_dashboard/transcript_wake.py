"""Offline-only authoritative transcript gate for a future cloud wake path."""
from __future__ import annotations

import re
from dataclasses import dataclass

from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind

_WAKE = re.compile(r'^\s*(?:hi|hey)[,\s]+olaf\b[\s,!.?:;—-]*', re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class WakeDecision:
    accepted: bool
    question: str = ''
    turn_id: str = ''
    generation: int = -1
    reason: str = 'not_evaluated'


class AuthoritativeWakeGate:
    """One decision per turn and generation; never invokes a provider."""

    def __init__(self, generation: int = 0) -> None:
        self.generation = generation
        self.active = False
        self.stopped = False
        self._seen: set[str] = set()

    def accept(self, event: TranscriptEvent) -> WakeDecision:
        if (self.stopped or self.active or event.generation != self.generation
                or event.kind is not TranscriptEventKind.END_OF_TURN
                or event.turn_id in self._seen):
            return WakeDecision(False, reason='stale_duplicate_or_non_authoritative')
        self._seen.add(event.turn_id)
        # Bound memory even under repeated unrelated background speech.
        if len(self._seen) > 1024:
            self.stopped = True
            return WakeDecision(False, reason='candidate_limit_reached')
        text = event.text or ''
        match = _WAKE.match(text)
        if match is None:
            return WakeDecision(False, reason='wake_phrase_not_recognized')
        self.active = True
        return WakeDecision(True, text[match.end():].strip(), event.turn_id, event.generation,
                            'wake_phrase_accepted')

    def reset(self, generation: int) -> None:
        if generation <= self.generation:
            raise ValueError('A reset must advance the session generation')
        self.generation = generation
        self.active = False
        self.stopped = False
        self._seen.clear()

    def stop(self) -> None:
        self.stopped = True
        self.active = False
