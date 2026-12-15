"""Explicit resource ownership for a future cloud conversation runner."""

from __future__ import annotations

import threading
from typing import Callable

from santa.audio.cloud_session import CloudAudioSession


class CloudResources:
    """Owner supplies close/stop callbacks and joins its own provider workers."""

    def __init__(self, session: CloudAudioSession, *, stop_capture: Callable[[], None],
                 stop_playback: Callable[[], None]) -> None:
        self.session = session
        self.stop_capture = stop_capture
        self.stop_playback = stop_playback
        self._lock = threading.Lock()

    def stop(self) -> None:
        with self._lock:
            self.session.stop()  # Invalidates provider tokens before device cleanup.
            try:
                self.stop_playback()
            finally:
                self.stop_capture()

    def reset(self) -> int:
        with self._lock:
            generation = self.session.reset()
            self.stop_playback()
            return generation
