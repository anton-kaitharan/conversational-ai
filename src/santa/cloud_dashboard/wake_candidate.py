"""Accounted, STT-only wake candidate. No conversation providers are present."""
from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import AsyncIterable, Callable
from urllib.parse import urlsplit

from santa.cloud_dashboard.transcript_wake import AuthoritativeWakeGate, WakeDecision
from santa.speculation.accounted_flux import _BudgetedFlux
from santa.speculation.contracts import CancellationToken, TranscriptEventKind


async def transcribe_wake_candidate(stream: _BudgetedFlux, frames: AsyncIterable[bytes],
                                    gate: AuthoritativeWakeGate, *,
                                    current_generation: Callable[[], int],
                                    valid_audio: Callable[[], bool],
                                    timeout: float = 20.0) -> WakeDecision:
    """Consume only authoritative EOT on a previously reserved mock stream.

    The caller owns speech detection and budgets; this function cannot make
    LLM, TTS or playback calls. It is not wired into the dashboard.
    """
    if not isinstance(stream, _BudgetedFlux) or stream.transport.budget.scope != 'mock':
        raise ValueError('An accounted mock stream is required')
    endpoint = urlsplit(stream.config.endpoint)
    try:
        loopback = endpoint.hostname is not None and ipaddress.ip_address(endpoint.hostname).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise ValueError('Wake candidate transport must use loopback')
    if not stream.config.mip_opt_out:
        raise ValueError('Wake transcription requires model-improvement opt-out')
    if not 0 < timeout <= 30:
        raise ValueError('Invalid wake deadline')
    generation = stream.generation
    token = CancellationToken()

    async def send() -> None:
        async for frame in frames:
            if current_generation() != generation or not valid_audio():
                raise RuntimeError('Wake audio is stale or incomplete')
            await stream.send_audio(frame, token)

    async def receive() -> WakeDecision:
        async for event in stream.events():
            if event.kind in (TranscriptEventKind.ERROR, TranscriptEventKind.CLOSED):
                raise RuntimeError('Wake transcription failed')
            if event.kind is TranscriptEventKind.END_OF_TURN:
                if current_generation() != generation or not valid_audio():
                    raise RuntimeError('Wake audio is stale or incomplete')
                return gate.accept(event)
        raise RuntimeError('Wake stream ended without an authoritative transcript')

    writer = reader = None
    try:
        await asyncio.wait_for(stream.open(token), timeout)
        writer = asyncio.create_task(send())
        reader = asyncio.create_task(receive())
        done, _ = await asyncio.wait({writer, reader}, timeout=timeout,
                                     return_when=asyncio.FIRST_COMPLETED)
        if writer in done:
            writer.result()
        if reader in done:
            return reader.result()
        if writer in done:
            return await asyncio.wait_for(reader, timeout)
        raise TimeoutError('Wake transcription deadline expired')
    finally:
        token.cancel('wake_complete')
        for task in (writer, reader):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in (writer, reader) if task), return_exceptions=True)
        await stream.cancel()
