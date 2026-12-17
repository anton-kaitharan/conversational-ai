"""Deterministic offline-only providers for contract and coordinator tests."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Mapping

from .contracts import (
    BudgetCapability,
    BudgetExhausted,
    BudgetProvider,
    BudgetRequest,
    BudgetScope,
    BudgetUnits,
    CancellationToken,
    ConversationTurn,
    TranscriptEvent,
)


@dataclass
class FakeBudgetAdapter:
    """Atomic in-memory allowance for deterministic tests; never authorizes live IO."""

    limits: Mapping[BudgetProvider, BudgetUnits] = field(default_factory=dict)
    reserved: list[BudgetRequest] = field(default_factory=list)
    claimed: list[BudgetRequest] = field(default_factory=list)
    _capabilities: dict[int, tuple[BudgetCapability, BudgetRequest, bool]] = field(
        default_factory=dict, init=False, repr=False
    )
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    async def reserve(self, request: BudgetRequest) -> BudgetCapability:
        async with self._lock:
            if request.scope is not BudgetScope.MOCK:
                raise BudgetExhausted("fake_budget_cannot_authorize_live")
            if any(r.provider == request.provider and r.turn_id == request.turn_id
                   and r.operation_id == request.operation_id for r in self.reserved):
                raise BudgetExhausted("duplicate_reservation")
            limit = self.limits.get(request.provider)
            if limit is not None:
                used = [r.units for r in self.reserved if r.provider is request.provider]
                dimensions = (
                    "requests", "audio_ms", "estimated_billable_ms", "input_bytes",
                    "completion_tokens", "characters", "utf8_bytes",
                )
                if any(sum(getattr(item, name) for item in used)
                       + getattr(request.units, name) > getattr(limit, name)
                       for name in dimensions):
                    raise BudgetExhausted(f"{request.provider.value}_allowance_exhausted")
            capability = BudgetCapability(secrets.token_hex(24))
            self.reserved.append(request)
            self._capabilities[id(capability)] = (capability, request, False)
            return capability

    async def claim(self, capability: BudgetCapability,
                    request: BudgetRequest) -> bool:
        async with self._lock:
            entry = self._capabilities.get(id(capability))
            if entry is None or entry[0] is not capability or entry[1] != request or entry[2]:
                return False
            self._capabilities[id(capability)] = (capability, request, True)
            self.claimed.append(request)
            return True


class FakeSTTStream:
    """Explicit event-injection stream; accepts synthetic bytes only."""

    def __init__(self, turn_id: str, generation: int) -> None:
        self.turn_id = turn_id
        self.generation = generation
        self._events: asyncio.Queue[TranscriptEvent | None] = asyncio.Queue(maxsize=128)
        self.audio_bytes = 0
        self.closed = False
        self.opened = False

    async def open(self, capability: BudgetCapability,
                   token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if self.closed or self.opened or not isinstance(capability, BudgetCapability):
            raise RuntimeError("fake_stt_open_rejected")
        self.opened = True

    async def send_audio(self, pcm_frame: bytes, token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if self.closed or not self.opened:
            raise RuntimeError("fake_stt_not_open")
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
    system_prompt: str = "Synthetic Olaf system instructions."
    max_completion_tokens: int = 128
    started: asyncio.Event = field(default_factory=asyncio.Event)
    calls: list[tuple[str, str, tuple[ConversationTurn, ...]]] = field(default_factory=list)

    def estimate_usage(self, transcript: str,
                       history: Sequence[ConversationTurn]) -> BudgetUnits:
        payload = {
            "system": self.system_prompt,
            "history": [
                {"user": turn.user_text, "assistant": turn.assistant_text}
                for turn in history
            ],
            "user": transcript,
        }
        serialized_bytes = len(json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8"))
        return BudgetUnits(input_bytes=serialized_bytes,
                           completion_tokens=self.max_completion_tokens)

    async def stream_response(
        self,
        transcript: str,
        history: Sequence[ConversationTurn],
        token: CancellationToken,
        draft_id: str,
    ) -> AsyncIterator[str]:
        self.calls.append((draft_id, transcript, tuple(history)))
        self.started.set()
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
    gate: asyncio.Event | None = None
    started: asyncio.Event = field(default_factory=asyncio.Event)
    calls: list[tuple[str, str]] = field(default_factory=list)

    async def stream_pcm(
        self, text: str, token: CancellationToken, draft_id: str
    ) -> AsyncIterator[bytes]:
        self.calls.append((draft_id, text))
        self.started.set()
        if self.fail:
            raise RuntimeError("synthetic_tts_failure")
        if self.gate is not None:
            await self.gate.wait()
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
    stop_started: asyncio.Event = field(default_factory=asyncio.Event)
    stop_gate: asyncio.Event | None = None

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
        self.stop_started.set()
        if self.stop_gate is not None:
            await self.stop_gate.wait()

