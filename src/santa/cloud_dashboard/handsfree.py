"""Wake-word and turn-source interfaces for the hands-free session owner.

The only implementation in this module is a deterministic mock used for
offline dashboard acceptance. It never analyzes microphone audio.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class WakeWordEvent:
    phrase: str
    timestamp_ns: int


class WakeWordDetector(Protocol):
    def process(self, pcm16_frame: bytes) -> WakeWordEvent | None: ...
    def close(self) -> None: ...


class MockWakeWordDetector:
    """Test driver that accepts only an explicit simulated wake phrase."""

    _phrases = {"hi olaf": "Hi Olaf", "hey olaf": "Hey Olaf"}

    def __init__(self) -> None:
        self._events: queue.Queue[WakeWordEvent] = queue.Queue(maxsize=1)
        self._closed = False
        self._lock = threading.Lock()
        self.detections = 0

    def simulate(self, phrase: str) -> WakeWordEvent:
        normalized = " ".join(phrase.casefold().split()) if isinstance(phrase, str) else ""
        display = self._phrases.get(normalized)
        with self._lock:
            if self._closed:
                raise RuntimeError("Wake-word listener is stopped")
            if display is None:
                raise ValueError("Use the supported mock phrase Hi Olaf or Hey Olaf")
            event = WakeWordEvent(display, time.monotonic_ns())
            try:
                self._events.put_nowait(event)
            except queue.Full:
                raise RuntimeError("A mock wake event is already pending") from None
            self.detections += 1
            return event

    def process(self, pcm16_frame: bytes) -> WakeWordEvent | None:
        if not isinstance(pcm16_frame, bytes) or len(pcm16_frame) != 640:
            raise ValueError('Wake detection requires a 20 ms 16 kHz mono PCM16 frame')
        if self._closed:
            return None
        try:
            return self._events.get_nowait()
        except queue.Empty:
            return None

    def clear(self) -> None:
        while True:
            try:
                self._events.get_nowait()
            except queue.Empty:
                return

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self.clear()


class MockTurnSource:
    """Arm a bounded number of turns on the synthetic microphone fixture."""

    def __init__(self, turns: int = 10) -> None:
        if type(turns) is not int or not 1 <= turns <= 20:
            raise ValueError("mock turn count must be in [1, 20]")
        self._turns = turns
        self._remaining = turns

    def start_next(self, microphone) -> bool:
        if not self._remaining:
            return False
        start = getattr(microphone, 'start_synthetic_turn', None)
        if not callable(start):
            raise RuntimeError('The mock turn source requires a synthetic microphone')
        start()
        self._remaining -= 1
        return True

    def rearm(self) -> None:
        self._remaining = self._turns

    @property
    def remaining_turns(self) -> int:
        return self._remaining


class MockHandsFreeDriver:
    """Simulated wake source, optionally scheduling synthetic microphone speech."""

    def __init__(self, turns: int = 10, *, scripted: bool = True) -> None:
        self.wake_word = MockWakeWordDetector()
        self.turn_source = MockTurnSource(turns)
        self.scripted = scripted

    def simulate_wake(self, phrase: str) -> WakeWordEvent:
        return self.wake_word.simulate(phrase)

    def process_wake(self, pcm16_frame: bytes) -> WakeWordEvent | None:
        return self.wake_word.process(pcm16_frame)

    def start_next_turn(self, microphone) -> bool:
        if not self.scripted:
            return False
        return self.turn_source.start_next(microphone)

    def rearm(self) -> None:
        self.wake_word.clear()
        self.turn_source.rearm()

    @property
    def detections(self) -> int:
        return self.wake_word.detections

    @property
    def remaining_turns(self) -> int:
        return self.turn_source.remaining_turns

    def close(self) -> None:
        self.wake_word.close()
