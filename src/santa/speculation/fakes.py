"""Deterministic offline-only providers for contract and coordinator tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field

from .contracts import (
    CancellationToken,
    ConversationTurn,
    TranscriptEvent,
)


class FakeSTTStream:
    """Explicit event-injection stream; accepts synthetic bytes only."""

    def __init__(self, turn_id: str, generation: int) -> None:
        self.turn_id = turn_id
        self.generation = generation
        self._events: asyncio.Queue[TranscriptEvent | None] = asyncio.Queue(maxsize=128)
        self.audio_bytes = 0
        self.closed = False

    async def send_audio(self, pcm_frame: bytes, token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if self.closed:
            raise RuntimeError("fake_stt_closed")
        self.audio_bytes += len(pcm_frame)

    async def emit(self, event: TranscriptEvent) -> None:
        if self.closed:
            raise RuntimeError("fake_stt_closed")
        await self._events.put(event)

    async def events(self) -> AsyncIterator[TranscriptEvent]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    async def close(self) -> None:
        self.closed = True
        try:
            self._events.put_nowait(None)
        except asyncio.QueueFull:
            self._events.get_nowait()
            self._events.put_nowait(None)


@dataclass
class FakeLLMClient:
    response: str = "A warm synthetic reply."
    token_delay: float = 0.0
    fail: bool = False
    gate: asyncio.Event | None = None
    calls: list[tuple[str, str, tuple[ConversationTurn, ...]]] = field(default_factory=list)

    async def stream_response(
        self,
        transcript: str,
        history: Sequence[ConversationTurn],
        token: CancellationToken,
        draft_id: str,
    ) -> AsyncIterator[str]:
        self.calls.append((draft_id, transcript, tuple(history)))
        if self.fail:
            raise RuntimeError("synthetic_llm_failure")
        if self.gate is not None:
            await self.gate.wait()
        for part in self.response.split(" "):
            token.raise_if_cancelled()
            if self.token_delay:
                await asyncio.sleep(self.token_delay)
            yield part + " "


@dataclass
class FakeTTSStream:
    frames: tuple[bytes, ...] = (b"\x00\x00" * 80,)
    frame_delay: float = 0.0
    fail: bool = False
    started: asyncio.Event = field(default_factory=asyncio.Event)
    calls: list[tuple[str, str]] = field(default_factory=list)

    async def stream_pcm(
        self, text: str, token: CancellationToken, draft_id: str
    ) -> AsyncIterator[bytes]:
        self.calls.append((draft_id, text))
        self.started.set()
        if self.fail:
            raise RuntimeError("synthetic_tts_failure")
        for frame in self.frames:
            token.raise_if_cancelled()
            if self.frame_delay:
                await asyncio.sleep(self.frame_delay)
            yield frame


@dataclass
class FakeAudioTransport:
    handoffs: list[tuple[str, str, tuple[bytes, ...]]] = field(default_factory=list)
    stopped_turns: list[str] = field(default_factory=list)
    started: asyncio.Event = field(default_factory=asyncio.Event)
    gate: asyncio.Event | None = None

    async def handoff(self, frames: Sequence[bytes], token: CancellationToken,
                      turn_id: str, draft_id: str) -> None:
        token.raise_if_cancelled()
        self.started.set()
        if self.gate is not None:
            gate_wait = asyncio.create_task(self.gate.wait())
            cancel_wait = asyncio.create_task(token.wait())
            done, pending = await asyncio.wait(
                {gate_wait, cancel_wait}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            if cancel_wait in done:
                token.raise_if_cancelled()
        token.raise_if_cancelled()
        self.handoffs.append((turn_id, draft_id, tuple(frames)))

    async def stop(self, turn_id: str) -> None:
        self.stopped_turns.append(turn_id)

