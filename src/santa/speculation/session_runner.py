"""Owned asyncio lifecycle for an accounted Flux stream and coordinator."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from .accounted_flux import _BudgetedFlux
from .contracts import TranscriptEventKind
from .accounted_session import AccountedSpeculationSession
from .coordinator import SpeculationCoordinator


class StreamingSessionRunner:
    """Bounded PCM queue and owned sender/reader tasks for one mock Flux turn.

    The caller supplies a coordinator and an already-reserved accounted Flux
    adapter. The runner never creates provider clients or live allowances.
    """

    def __init__(self, coordinator: SpeculationCoordinator, stream: _BudgetedFlux,
                 *, queue_frames: int = 8, frame_bytes: int = 2560,
                 validate_end: Callable[[], bool] | None = None):
        if type(queue_frames) is not int or not 1 <= queue_frames <= 128:
            raise ValueError('queue_frames must be in [1, 128]')
        if type(frame_bytes) is not int or frame_bytes != 2560:
            raise ValueError('Flux runner requires 80 ms, 16 kHz mono PCM16 frames')
        self.session = AccountedSpeculationSession(coordinator, stream)
        self.coordinator = coordinator
        self.stream = stream
        self.frame_bytes = frame_bytes
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=queue_frames)
        self._reader: asyncio.Task | None = None
        self._writer: asyncio.Task | None = None
        self._closed = False
        self._finishing = False
        self._error: str | None = None
        self._terminal_waiting = asyncio.Event()
        self._turn_id = stream.turn_id
        self._generation = stream.generation
        self.event_kinds: list[str] = []
        self.interim_transcript: str | None = None
        self.authoritative_transcript: str | None = None
        self.task_results: dict[str, str] = {}
        self._queue_bytes = 0
        self._peak_buffer_bytes = 0
        self._validate_end = validate_end

    @property
    def turn_id(self) -> str:
        return self._turn_id

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def buffer_bytes(self) -> int:
        return self._queue_bytes

    @property
    def peak_buffer_bytes(self) -> int:
        return self._peak_buffer_bytes

    async def start(self) -> None:
        if self._reader or self._closed:
            raise RuntimeError('streaming runner already started or closed')
        await self.session.open()
        self._reader = asyncio.create_task(self._read_events(), name='olaf-flux-reader')
        self._writer = asyncio.create_task(self._send_audio(), name='olaf-flux-writer')

    async def submit_pcm(self, pcm: bytes, *, generation: int) -> None:
        if self._closed or self._finishing:
            raise RuntimeError('streaming runner is not accepting audio')
        if generation != self._generation:
            raise RuntimeError('stale streaming generation')
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2 or len(pcm) > self.frame_bytes:
            raise ValueError('PCM must be non-empty, aligned and at most one 80 ms frame')
        try:
            self._queue.put_nowait(pcm)
        except asyncio.QueueFull:
            self._error = 'audio_queue_overflow'
            await self.stop(reason='audio_queue_overflow')
            raise RuntimeError('streaming audio queue is full; turn was cancelled') from None
        self._queue_bytes += len(pcm)
        self._peak_buffer_bytes = max(self.peak_buffer_bytes, self._queue_bytes)

    async def submit_pcm_backpressured(self, pcm: bytes, *, generation: int,
                                       timeout: float = 5.0) -> None:
        """Wait within a bound for queue capacity when submitting a captured clip."""
        if self._closed or self._finishing:
            raise RuntimeError('streaming runner is not accepting audio')
        if generation != self._generation:
            raise RuntimeError('stale streaming generation')
        if (not isinstance(pcm, bytes) or not pcm or len(pcm) % 2
                or len(pcm) > self.frame_bytes):
            raise ValueError('PCM must be non-empty, aligned and at most one 80 ms frame')
        try:
            await asyncio.wait_for(self._queue.put(pcm), timeout=timeout)
        except asyncio.TimeoutError:
            self._error = 'audio_queue_backpressure_timeout'
            await self.stop(reason='audio_queue_backpressure_timeout')
            raise RuntimeError('streaming audio queue did not drain before its deadline') from None
        if self._closed or generation != self._generation:
            raise RuntimeError('streaming generation changed while queueing audio')
        self._queue_bytes += len(pcm)
        self._peak_buffer_bytes = max(self._peak_buffer_bytes, self._queue_bytes)

    async def finish_audio(self, *, generation: int) -> None:
        if generation != self._generation:
            raise RuntimeError('stale streaming generation')
        if self._closed or self._finishing:
            raise RuntimeError('streaming turn is already finishing or stopped')
        self._finishing = True
        await self._queue.put(None)

    async def _send_audio(self) -> None:
        try:
            while True:
                frame = await self._queue.get()
                if frame is None:
                    await self.stream.end_audio(self.session._token)
                    self.task_results['writer'] = 'finished'
                    return
                self._queue_bytes = max(0, self._queue_bytes - len(frame))
                await self.session.send_audio(frame)
        except asyncio.CancelledError:
            self.task_results['writer'] = 'cancelled'
            raise
        except Exception:
            self._error = 'audio_transport_failure'
            self.task_results['writer'] = 'failed'
            await self.session.fail()
            raise

    async def _read_events(self) -> None:
        try:
            async for event in self.stream.events():
                if (event.kind is TranscriptEventKind.END_OF_TURN and self._validate_end is not None
                        and not self._validate_end()):
                    raise RuntimeError('Captured audio is incomplete or belongs to a stale session')
                self.event_kinds.append(event.kind.value)
                if event.text is not None:
                    if event.kind.value == 'end_of_turn':
                        self.authoritative_transcript = event.text
                    elif event.kind.value in {'interim', 'revision', 'eager_end_of_turn'}:
                        self.interim_transcript = event.text
                await self.session.dispatch(event)
            self.task_results['reader'] = 'finished'
        except asyncio.CancelledError:
            self.task_results['reader'] = 'cancelled'
            raise
        except Exception:
            self._error = 'flux_event_failure'
            self.task_results['reader'] = 'failed'
            raise

    async def wait_complete(self, *, timeout: float = 10.0) -> None:
        if not self._finishing:
            raise RuntimeError('finish_audio must be called first')
        try:
            await asyncio.wait_for(asyncio.shield(self._writer), timeout)
            await asyncio.wait_for(asyncio.shield(self._reader), timeout)
            await self._wait_for_commit(timeout)
        except BaseException:
            await self.stop(reason=self._error or 'turn_failed')
            raise
        finally:
            if self.coordinator.state and self.coordinator.state.status.value == 'complete':
                await self._close_stream()

    async def wait_natural_complete(self, *, timeout: float = 20.0) -> None:
        """Wait for provider EOT without sending ForceEndTurn.

        The capture owner must stop its producer when the reader finishes.
        Pending audio is discarded before closing the stream.
        """
        if self._reader is None or self._writer is None or self._finishing:
            raise RuntimeError('natural completion requires an active streaming turn')
        try:
            await asyncio.wait_for(asyncio.shield(self._reader), timeout)
            self._finishing = True
            if not self._writer.done():
                self._writer.cancel()
            await asyncio.gather(self._writer, return_exceptions=True)
            self._drain_queue()
            await self._wait_for_commit(timeout)
        except BaseException:
            await self.stop(reason=self._error or 'turn_failed')
            raise
        finally:
            if self.coordinator.state and self.coordinator.state.status.value == 'complete':
                await self._close_stream()

    async def _wait_for_commit(self, timeout: float) -> None:
        # The reader can finish before an EOT task finalizes playback.
        turn = self.coordinator._turn
        terminal_task = (turn.eot_task or turn.fallback_task) if turn else None
        if terminal_task is not None:
            self._terminal_waiting.set()
            try:
                await asyncio.wait_for(asyncio.shield(terminal_task), timeout)
            finally:
                self._terminal_waiting.clear()
        state = self.coordinator.state
        if self._error or state is None or state.status.value != 'complete':
            detail = self._error or (state.reason_code or state.status.value
                                     if state else 'missing_state')
            detail += f'; events={self.event_kinds}; tasks={self.task_results}'
            raise RuntimeError(f'Flux turn did not complete: {detail}')

    async def stop(self, *, reason: str = 'stop') -> None:
        if self._closed:
            return
        self._closed = True
        self._error = self._error or reason
        turn = self.coordinator._turn
        coordinator_tasks = []
        if turn is not None:
            for name in ('draft', 'eot_task', 'fallback_task'):
                value = getattr(turn, name, None)
                task = value if isinstance(value, asyncio.Task) else getattr(value, 'task', None)
                if isinstance(task, asyncio.Task) and task not in coordinator_tasks:
                    coordinator_tasks.append(task)
        for task in (self._writer, self._reader):
            if task and not task.done():
                task.cancel()
        await self.session.stop()
        tasks = [task for task in (self._writer, self._reader) if task]
        tasks.extend(task for task in coordinator_tasks if task not in tasks)
        if tasks:
            try:
                results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 2.5)
                for task, result in zip(tasks, results):
                    if task is self._reader and isinstance(result, BaseException):
                        self.task_results['reader_cleanup'] = type(result).__name__
                    elif task is self._writer and isinstance(result, BaseException):
                        self.task_results['writer_cleanup'] = type(result).__name__
            except asyncio.TimeoutError:
                self._error = 'cleanup_timeout'
                # Do not leave locally owned asyncio tasks running after the
                # bounded wait. Provider work already submitted to a thread
                # may finish remotely; its cancelled task cannot publish it.
                for task in tasks:
                    if not task.done():
                        task.cancel()
        self._drain_queue()

    async def _close_stream(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self.stream.close()
        self._drain_queue()

    def _drain_queue(self) -> None:
        self._queue_bytes = 0
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return
