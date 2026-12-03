"""Optional local acknowledgement playback with a single serialized output slot."""

from __future__ import annotations

import threading
import time
import logging
from pathlib import Path
from typing import Callable


DEFAULT_ACKNOWLEDGEMENTS = (
    "ho_ho_ho.wav",
    "hmm_let_me_think.wav",
    "well_well.wav",
    "let_me_see.wav",
)
_LOGGER = logging.getLogger(__name__)


class AcknowledgementPlayer:
    """Play cached, locally generated clips on selected valid turns only."""

    def __init__(self, directory: Path, *, output_device: int | str | None = None,
                 every_n_valid_turns: int = 3,
                 player_factory: Callable[[], object] | None = None) -> None:
        if every_n_valid_turns < 1:
            raise ValueError("acknowledgement interval must be at least one valid turn")
        self.directory = directory
        self.output_device = output_device
        self.every_n_valid_turns = every_n_valid_turns
        self._player_factory = player_factory
        self._lock = threading.Lock()
        self._valid_turns = 0
        self._clip_index = 0
        self._thread: threading.Thread | None = None
        self._started_at: float | None = None
        self._completed_at: float | None = None
        self._thread_error: str | None = None

    def start_for_valid_turn(self) -> Callable[[], dict[str, float]] | None:
        self._valid_turns += 1
        if self._valid_turns % self.every_n_valid_turns:
            return None
        clips = [self.directory / name for name in DEFAULT_ACKNOWLEDGEMENTS
                 if (self.directory / name).is_file()]
        if not clips:
            return None
        clip = clips[self._clip_index % len(clips)]
        self._clip_index += 1
        if not self._lock.acquire(blocking=False):
            return None
        self._started_at = time.perf_counter()
        self._completed_at = None
        self._thread_error = None

        def play() -> None:
            try:
                import sounddevice as sd
                import soundfile as sf

                samples, sample_rate = sf.read(str(clip), dtype="float32", always_2d=False)
                player = self._player_factory() if self._player_factory else sd
                player.play(samples, samplerate=int(sample_rate), device=self.output_device, blocking=True)
            except Exception as exc:
                self._thread_error = type(exc).__name__
            finally:
                self._completed_at = time.perf_counter()
                self._lock.release()

        self._thread = threading.Thread(target=play, name="santa-acknowledgement", daemon=True)
        self._thread.start()

        def finish() -> dict[str, float]:
            thread = self._thread
            if thread is None:
                return {}
            thread.join()
            if self._thread_error:
                _LOGGER.warning("Acknowledgement playback failed (%s); continuing without it", self._thread_error)
            completed = self._completed_at or time.perf_counter()
            started = self._started_at or completed
            duration = max(0.0, completed - started)
            return {"duration_seconds": duration, "completed_at": completed}

        return finish

