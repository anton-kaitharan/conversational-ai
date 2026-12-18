"""Half-duplex lifecycle primitives for future cloud integration."""

from __future__ import annotations

import threading
import time
import math
from array import array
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
                 rearm_quiet_seconds: float = 0.3,
                 discard_audio: Callable[[], object] | None = None,
                 endpoint: EnergyEndpoint | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if not 0 <= quiet_seconds <= 10 or not 0 <= rearm_quiet_seconds <= 5:
            raise ValueError("Quiet period must be 0 to 10 seconds")
        self.endpoint = endpoint if endpoint is not None else EnergyEndpoint(config)
        self.quiet_seconds, self._clock = quiet_seconds, clock
        self.rearm_quiet_seconds = rearm_quiet_seconds
        self._discard = discard_audio or (lambda: None)
        self._lock = threading.RLock()
        self.state = State.IDLE
        self._generation = 0
        self.cancel = threading.Event()
        self._until = 0.0
        self._quiet_samples = 0
        self._awaiting_playback = False
        self.last_playback_complete: float | None = None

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
            was_speaking = self.state == State.SPEAKING
            self._invalidate()
            self.cancel = threading.Event()
            self._discard()
            if playing:
                self._until = self._clock() + self.quiet_seconds
                self._quiet_samples = 0
                self._awaiting_playback = was_speaking
                self.state = State.COOLDOWN
            else:
                self.state = State.LISTENING
            return self._generation

    def current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation and not self.cancel.is_set() and self.state != State.IDLE

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def begin_manual(self) -> None:
        with self._lock:
            if self.state != State.LISTENING:
                raise RuntimeError("Manual capture requires listening state")
            self.endpoint.reset()
            self.state = State.CAPTURING

    def reject_input_gap(self) -> bool:
        """Discard an incomplete automatic utterance after a microphone gap."""
        with self._lock:
            if self.state not in (State.LISTENING, State.CAPTURING):
                return False
            self.endpoint.reset()
            self._discard()
            self.state = State.LISTENING
            return True

    def finish_manual(self, samples: array, *, raw_samples: array | None = None,
                      dropped_frames: int = 0, capture_end: float | None = None) -> Utterance | None:
        with self._lock:
            if self.state != State.CAPTURING:
                raise RuntimeError("Manual capture is not active")
            maximum = self.endpoint.config.max_utterance_ms * self.endpoint.config.sample_rate // 1000
            if len(samples) > maximum or any(not math.isfinite(x) for x in samples):
                raise ValueError("Invalid manual capture")
            if raw_samples is not None and (len(raw_samples) != len(samples) or any(not math.isfinite(x) for x in raw_samples)):
                raise ValueError("Invalid raw capture")
            if dropped_frames:
                self.state = State.LISTENING
                self._discard()
                return None
            rms = math.sqrt(sum(x*x for x in samples) / len(samples)) if samples else 0
            if len(samples) * 1000 < self.endpoint.config.min_speech_ms * self.endpoint.config.sample_rate or rms < self.endpoint.config.min_rms:
                self.state = State.LISTENING
                self._discard()
                return None
            self.state = State.TRANSCRIBING
            return Utterance(samples, len(samples)*1000//self.endpoint.config.sample_rate,
                             len(samples)*1000//self.endpoint.config.sample_rate, "manual",
                             rms, max(abs(x) for x in samples),
                             sum(abs(x) >= .999 for x in samples)*100/len(samples),
                             self.endpoint.noise_rms, self.endpoint.config.min_rms, 0,
                             math.sqrt(sum(x*x for x in raw_samples)/len(raw_samples)) if raw_samples else None,
                             dropped_frames, capture_end)

    def feed(self, frame: Iterable[float]) -> Utterance | None:
        with self._lock:
            if self.state == State.COOLDOWN:
                if self._awaiting_playback or self._clock() < self._until:
                    return None
                values = list(frame)
                if not values:
                    return None
                rms = (sum(x * x for x in values) / len(values)) ** 0.5
                quiet_limit = max(self.endpoint.config.min_rms / 2,
                                  self.endpoint.noise_rms * self.endpoint.config.end_ratio)
                self._quiet_samples = self._quiet_samples + len(values) if rms < quiet_limit else 0
                if self._quiet_samples < self.rearm_quiet_seconds * self.endpoint.config.sample_rate:
                    return None
                self._discard()
                self.endpoint.reset()
                self.state = State.LISTENING
                return None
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
            self._discard()
            self.last_playback_complete = self._clock()
            self._until = self.last_playback_complete + self.quiet_seconds
            self._quiet_samples = 0
            self._awaiting_playback = False
            self.state = State.COOLDOWN
            return True

    def streaming_playback_complete(self, generation: int) -> bool:
        """Arm the same quiet-period gate after an externally managed stream."""
        with self._lock:
            if not self.current(generation):
                return False
            if self.state != State.LISTENING:
                raise RuntimeError('Streaming playback cannot complete in this state')
            self.endpoint.reset()
            self._discard()
            self.last_playback_complete = self._clock()
            self._until = self.last_playback_complete + self.quiet_seconds
            self._quiet_samples = 0
            self._awaiting_playback = False
            self.state = State.COOLDOWN
            return True

    def playback_stopped(self) -> None:
        with self._lock:
            if self.state == State.COOLDOWN and self._awaiting_playback:
                self.last_playback_complete = self._clock()
                self._until = self.last_playback_complete + self.quiet_seconds
                self._quiet_samples = 0
                self._awaiting_playback = False

    def fail(self, generation: int) -> bool:
        with self._lock:
            if not self.current(generation):
                return False
            self._invalidate()
            self._discard()
            self.state = State.ERROR
            return True
