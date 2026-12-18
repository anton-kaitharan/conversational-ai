"""Physical speaker adapter for explicitly local, fake-provider dashboard tests."""
from __future__ import annotations

import asyncio
import io
import threading
import time
import wave
from collections.abc import Sequence

from santa.audio.cloud_runtime import SoundDevicePlayback
from santa.speculation.contracts import CancellationToken


class PhysicalMockAudioTransport:
    """Play bounded coordinator PCM only after its authoritative commit callback."""

    def __init__(self, *, output_device: int | None, player=None,
                 shutdown_timeout: float = 3.0) -> None:
        self.player = player or SoundDevicePlayback(output_device)
        self.shutdown_timeout = shutdown_timeout
        self._lock = threading.Lock()
        self._cancel: threading.Event | None = None
        self._active: asyncio.Task | None = None
        self._played_turns: set[str] = set()
        self._metrics = {
            'physical_playback': True, 'playback_count': 0, 'playback_status': 'idle',
            'playback_duration_seconds': None, 'playback_sample_rate': 44100,
            'playback_channels': 1, 'playback_peak': None,
            'playback_clipping_percent': None, 'playback_underruns': 0,
            'playback_handoff_seconds': None, 'playback_cleanup': 'released',
        }

    @staticmethod
    def _wav(frames: Sequence[bytes]) -> bytes:
        total = sum(map(len, frames))
        if not frames or total <= 0 or total > 512 * 1024 or any(not frame or len(frame) % 2 for frame in frames):
            raise ValueError('Invalid or oversized committed PCM')
        output = io.BytesIO()
        with wave.open(output, 'wb') as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(44100)
            for frame in frames:
                stream.writeframesraw(frame)
        return output.getvalue()

    async def handoff(self, frames: Sequence[bytes], token: CancellationToken,
                      turn_id: str, draft_id: str) -> None:
        token.raise_if_cancelled()
        with self._lock:
            if turn_id in self._played_turns or self._active is not None:
                raise RuntimeError('Duplicate or overlapping physical playback rejected')
            wav = self._wav(frames)
            self._played_turns.add(turn_id)
            cancel = threading.Event()
            task = asyncio.create_task(asyncio.to_thread(self.player.play, wav, cancel=cancel))
            self._cancel, self._active = cancel, task
            self._metrics.update({'playback_status': 'playing', 'playback_cleanup': 'owned'})
            self._metrics['playback_count'] += 1
        cancel_wait = asyncio.create_task(token.wait())
        started = time.monotonic()
        try:
            done, _ = await asyncio.wait({task, cancel_wait}, return_when=asyncio.FIRST_COMPLETED)
            if cancel_wait in done:
                cancel.set()
                self.player.stop()
                try:
                    await asyncio.wait_for(asyncio.shield(task), self.shutdown_timeout)
                except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                    self._metrics['playback_cleanup'] = 'released' if task.done() else 'stop_timeout_or_error'
                token.raise_if_cancelled()
            handoff = await task
            info = getattr(self.player, 'last_info', None) or {}
            self._metrics.update({
                'playback_status': 'complete',
                'playback_cleanup': 'released',
                'playback_duration_seconds': info.get('duration_seconds'),
                'playback_sample_rate': info.get('sample_rate', 44100),
                'playback_channels': info.get('channels', 1),
                'playback_peak': info.get('peak'),
                'playback_clipping_percent': info.get('clipping_percent'),
                'playback_underruns': info.get('underruns', getattr(self.player, 'underruns', 0)),
                # SoundDevicePlayback returns after the first write; this is a
                # handoff measurement and does not claim acoustic onset.
                'playback_handoff_seconds': max(0.0, float(handoff) - started),
            })
        except BaseException:
            cancel.set()
            self.player.stop()
            self._metrics['playback_status'] = 'stopped'
            self._metrics['playback_cleanup'] = 'released' if task.done() else 'stop_timeout_or_error'
            raise
        finally:
            cancel_wait.cancel()
            await asyncio.gather(cancel_wait, return_exceptions=True)
            with self._lock:
                self._cancel = None
                self._active = None

    async def stop(self, turn_id: str) -> None:
        with self._lock:
            active, cancel = self._active, self._cancel
        if active is None:
            return
        if cancel is not None:
            cancel.set()
        self.player.stop()
        try:
            await asyncio.wait_for(asyncio.shield(active), self.shutdown_timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
            self._metrics['playback_cleanup'] = 'stop_timeout_or_error'
            raise RuntimeError('Physical playback did not stop within its bounded shutdown deadline') from None

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return dict(self._metrics)
