"""Isolated mock session binding budgeted Flux and speculative coordinator."""
from __future__ import annotations

import asyncio
import time

from .accounted_flux import _BudgetedFlux
from .contracts import CancellationToken, TranscriptEvent, TranscriptEventKind
from .coordinator import SpeculationCoordinator


class AccountedSpeculationSession:
    """Own one accounted stream and its coordinator; no production wiring.

    Event dispatch and failure handling serialize on a lock. An authoritative
    EOT that acquires the lock first wins; failure before EOT invalidates the
    turn. This is a mock orchestration boundary, not a Python sandbox.
    """

    def __init__(self, coordinator: SpeculationCoordinator, stream: _BudgetedFlux):
        if not isinstance(stream, _BudgetedFlux):
            raise TypeError('Accounted Flux stream required')
        self.coordinator, self.stream = coordinator, stream
        self._lock = asyncio.Lock()
        self._token = CancellationToken()
        self._closed = False
        self._sequence = 0
        self._eot = False
        self._monitor: asyncio.Task | None = None
        self.dispatch_metrics = {'events': 0, 'total_delay_ns': 0, 'max_delay_ns': 0}

    async def open(self) -> None:
        state = self.coordinator.state
        if state is None or state.turn_id != self.stream.turn_id or state.generation != self.stream.generation:
            raise RuntimeError('Stream must match current turn and generation')
        try:
            await self.stream.open(self._token)
            self._monitor = asyncio.create_task(self._monitor_terminal())
        except BaseException:
            await self.fail()
            raise

    async def _monitor_terminal(self) -> None:
        await self.stream.transport.terminal_event.wait()
        await self.fail()

    async def _stop_monitor(self) -> None:
        if self._monitor and self._monitor is not asyncio.current_task():
            self._monitor.cancel()
            await asyncio.gather(self._monitor, return_exceptions=True)

    async def send_audio(self, frame: bytes) -> None:
        if self._closed:
            raise RuntimeError('Session closed')
        try:
            await self.stream.send_audio(frame, self._token)
        except BaseException:
            await self.fail()
            raise

    async def dispatch(self, event: TranscriptEvent) -> None:
        received_at = self.stream.diagnostics.pop('last_event_received_perf_counter_ns', None)
        now = time.perf_counter_ns()
        if isinstance(received_at, int) and received_at <= now:
            delay_ns = now - received_at
            self.dispatch_metrics['events'] += 1
            self.dispatch_metrics['total_delay_ns'] += delay_ns
            self.dispatch_metrics['max_delay_ns'] = max(self.dispatch_metrics['max_delay_ns'], delay_ns)
        close_stream = False
        finalize = False
        async with self._lock:
            if self._closed or self._eot:
                return
            if (event.turn_id != self.stream.turn_id or
                    event.generation != self.stream.generation):
                return
            self._sequence = max(self._sequence, event.sequence + 1)
            if event.kind in (TranscriptEventKind.ERROR, TranscriptEventKind.CLOSED):
                self._closed = True
                self._token.cancel('stream_failure')
                await self.coordinator.handle_event(event)
                close_stream = True
            else:
                if event.kind is TranscriptEventKind.END_OF_TURN:
                    self._eot = True
                    finalize = True
                else:
                    await self.coordinator.handle_event(event)
        # EOT can start final provider work; stop/reset must be able to acquire
        # the session lock while that work waits on a fake transport.
        if finalize:
            await self.coordinator.handle_event(event)
        if close_stream:
            await self.stream.cancel()
            await self._stop_monitor()

    async def read_events(self) -> None:
        try:
            async for event in self.stream.events():
                await self.dispatch(event)
        except BaseException:
            await self.fail()
            raise

    async def fail(self) -> None:
        async with self._lock:
            if self._closed or self._eot:
                return
            self._closed = True
            self._token.cancel('stream_failure')
            event = TranscriptEvent(self.stream.turn_id, self.stream.generation,
                                    self._sequence, TranscriptEventKind.ERROR,
                                    error_code='stream_failure')
            await self.coordinator.handle_event(event)
        await self.stream.cancel()
        await self._stop_monitor()

    async def stop(self) -> None:
        async with self._lock:
            self._closed = True
            self._token.cancel('stop')
            await self.coordinator.stop()
        await self.stream.cancel()
        await self._stop_monitor()

    async def reset(self) -> None:
        async with self._lock:
            self._closed = True
            self._token.cancel('reset')
            await self.coordinator.reset()
        await self.stream.cancel()
        await self._stop_monitor()
