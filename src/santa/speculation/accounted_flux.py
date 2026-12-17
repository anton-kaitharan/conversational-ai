"""Offline-only, budgeted wrapper for synthetic Flux adapter sessions."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from santa.cloud_dashboard.budget import BudgetError
from .contracts import CancellationToken
from .deepgram_flux import DeepgramFluxAdapter, FLUX_ENDPOINT, FluxTransport
from .stream_budget import StreamBudget, StreamCapability


class _AccountedTransport:
    def __init__(self, transport: FluxTransport, budget: StreamBudget,
                 capability: StreamCapability, session: str, generation: int,
                 current_generation: Callable[[], int], clock: Callable[[], float]):
        self.transport, self.budget, self.capability = transport, budget, capability
        self.session, self.generation = session, generation
        self.current_generation, self.clock = current_generation, clock
        self.started = None
        self.lifetime = 0
        self.terminal = False
        self.terminal_event = asyncio.Event()
        self.watchdog = None

    def _elapsed(self) -> int:
        return max(0, int((self.clock() - self.started) * 1000)) if self.started is not None else 0

    def _check(self) -> None:
        if self.terminal:
            raise BudgetError('Streaming connection closed')
        if self.current_generation() != self.generation:
            raise BudgetError('Streaming generation is stale')
        if self.started is not None and self._elapsed() >= self.lifetime:
            raise BudgetError('Streaming deadline expired')

    async def connect(self, url, headers):
        self._check()
        if url.split('?', 1)[0] != FLUX_ENDPOINT or 'model=flux-general-en' not in url:
            raise BudgetError('Streaming destination mismatch')
        _, _, self.lifetime = self.budget.claim(self.capability, session=self.session,
            generation=self.generation, destination=FLUX_ENDPOINT, model='flux-general-en')
        self.started = self.clock()
        try:
            await asyncio.wait_for(self.transport.connect(url, headers), self.lifetime / 1000)
            self._check()
            self.budget.update(self.capability.reservation_id, status='open', elapsed_ms=self._elapsed())
            self.watchdog = asyncio.create_task(self._expire())
        except BaseException:
            self._finish('failed', 'connect_error')
            raise

    async def send_binary(self, data):
        try:
            self._check()
            if not isinstance(data, bytes) or not data or len(data) % 2:
                self._finish('failed', 'invalid_audio')
                raise BudgetError('Invalid PCM16 audio')
            # Durable acceptance precedes handoff. A failed/cancelled write stays counted.
            self.budget.update(self.capability.reservation_id, accepted=len(data), elapsed_ms=self._elapsed())
            remaining = max(0.001, (self.lifetime - self._elapsed()) / 1000)
            await asyncio.wait_for(self.transport.send_binary(data), remaining)
            self._check()
            self.budget.update(self.capability.reservation_id, handed=len(data), elapsed_ms=self._elapsed())
        except BaseException as exc:
            if not self.terminal:
                reason = ('stale_generation' if self.current_generation() != self.generation else
                          'deadline' if self.started is not None and self._elapsed() >= self.lifetime else
                          'audio_limit' if isinstance(exc, BudgetError) else
                          'cancelled' if isinstance(exc, asyncio.CancelledError) else 'write_error')
                self._finish('cancelled' if reason == 'cancelled' else 'failed', reason)
            await self.transport.close()
            raise

    async def send_text(self, data):
        self._check()
        await self.transport.send_text(data)

    async def receive(self):
        self._check()
        try:
            value = await asyncio.wait_for(self.transport.receive(),
                                           max(.001, (self.lifetime - self._elapsed()) / 1000))
        except asyncio.TimeoutError:
            self._finish('failed', 'deadline')
            await self.transport.close()
            raise BudgetError('Streaming deadline expired') from None
        if value is None:
            self._finish('failed', 'disconnect')
        return value

    async def close(self):
        try:
            await self.transport.close()
        finally:
            if not self.terminal and self.started is not None:
                self._finish('closed', 'normal')
            if self.watchdog and self.watchdog is not asyncio.current_task():
                self.watchdog.cancel()
                await asyncio.gather(self.watchdog, return_exceptions=True)

    async def _expire(self):
        await asyncio.sleep(max(.001, (self.lifetime - self._elapsed()) / 1000))
        if not self.terminal:
            self._finish('failed', 'deadline')
            await self.transport.close()

    def _finish(self, status: str, reason: str):
        if not self.terminal and self.started is not None:
            try:
                self.budget.update(self.capability.reservation_id, status=status,
                                   elapsed_ms=self._elapsed(), reason=reason)
            finally:
                self.terminal = True
                self.terminal_event.set()


class _BudgetedFlux(DeepgramFluxAdapter):
    async def send_audio(self, pcm_frame: bytes, token: CancellationToken) -> None:
        try:
            await super().send_audio(pcm_frame, token)
        except BaseException as exc:
            reason = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'invalid_audio'
            wrapped = self.transport
            if not wrapped.terminal:
                wrapped._finish('cancelled' if reason == 'cancelled' else 'failed', reason)
            await self.cancel()
            raise

    async def cancel(self) -> None:
        wrapped = self.transport
        if not wrapped.terminal:
            wrapped._finish('cancelled', 'cancelled')
        await super().cancel()


def make_accounted_flux(*, transport: FluxTransport, budget: StreamBudget,
                        capability: StreamCapability, session: str, generation: int,
                        current_generation: Callable[[], int], api_key: str,
                        clock: Callable[[], float] = time.monotonic) -> DeepgramFluxAdapter:
    """Create an isolated fixture adapter; caller must inject a fake transport."""
    wrapped = _AccountedTransport(transport, budget, capability, session, generation,
                                  current_generation, clock)
    return _BudgetedFlux(wrapped, session, generation, api_key)
