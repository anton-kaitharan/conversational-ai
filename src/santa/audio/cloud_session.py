"""Half-duplex lifecycle primitives for future cloud integration."""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Callable, Iterable

from santa.audio.endpoint import EnergyEndpoint, EndpointConfig, Utterance


class State(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    CAPTURING = "CAPTURING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SYNTHESIZING = "SYNTHESIZING"
    SPEAKING = "SPEAKING"
    COOLDOWN = "COOLDOWN"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


class CloudAudioSession:
    """Coordinates an owner-managed audio stream and synchronous provider calls."""

    def __init__(self, *, config: EndpointConfig = EndpointConfig(), quiet_seconds: float = 0.8,
                 discard_audio: Callable[[], object] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if not 0 <= quiet_seconds <= 10:
            raise ValueError("Quiet period must be 0 to 10 seconds")
        self.endpoint = EnergyEndpoint(config)
        self.quiet_seconds, self._clock = quiet_seconds, clock
        self._discard = discard_audio or (lambda: None)
        self._lock = threading.RLock()
        self.state = State.IDLE
        self._generation = 0
        self.cancel = threading.Event()
        self._until = 0.0

    def _invalidate(self) -> None:
        self.cancel.set()
        self._generation += 1
        self.endpoint.reset()

    def start(self) -> int:
        with self._lock:
            if self.state != State.IDLE:
                raise RuntimeError("Session is already active")
            self._invalidate()
            self.cancel = threading.Event()
            self._discard()
            self.state = State.LISTENING
            return self._generation

    def stop(self) -> None:
        with self._lock:
            self.state = State.STOPPING
            self._invalidate()
            self._discard()
            self.state = State.IDLE

    def reset(self) -> int:
        with self._lock:
            if self.state == State.IDLE:
                raise RuntimeError("Session is not active")
            playing = self.state in (State.SPEAKING, State.COOLDOWN)
            self._invalidate()
            self.cancel = threading.Event()
            self._discard()
            if playing:
                self._until = self._clock() + self.quiet_seconds
                self.state = State.COOLDOWN
            else:
                self.state = State.LISTENING
            return self._generation

    def current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation and not self.cancel.is_set() and self.state != State.IDLE

    def feed(self, frame: Iterable[float]) -> Utterance | None:
        with self._lock:
            if self.state == State.COOLDOWN and self._clock() >= self._until:
                self._discard()
                self.endpoint.reset()
                self.state = State.LISTENING
                return None  # Caller must provide a fresh frame after queue discard.
            if self.state not in (State.LISTENING, State.CAPTURING):
                return None
            result = self.endpoint.feed(frame)
            self.state = State.TRANSCRIBING if result else (
                State.CAPTURING if self.endpoint.active else State.LISTENING)
            return result

    def advance(self, generation: int, expected: State, target: State) -> bool:
        allowed = {(State.TRANSCRIBING, State.THINKING), (State.THINKING, State.SYNTHESIZING),
                   (State.SYNTHESIZING, State.SPEAKING)}
        with self._lock:
            if not self.current(generation):
                return False
            if self.state != expected or (expected, target) not in allowed:
                raise RuntimeError("Invalid conversation state transition")
            self.state = target
            return True

    def playback_complete(self, generation: int) -> bool:
        with self._lock:
            if not self.current(generation):
                return False
            if self.state != State.SPEAKING:
                raise RuntimeError("Playback is not active")
            self.endpoint.reset()
            self._until = self._clock() + self.quiet_seconds
            self.state = State.COOLDOWN
            return True

    def fail(self, generation: int) -> bool:
        with self._lock:
            if not self.current(generation):
                return False
            self._invalidate()
            self._discard()
            self.state = State.ERROR
            return True
