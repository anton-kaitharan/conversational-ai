"""Provider-independent, in-memory contracts for speculative voice tests."""

from __future__ import annotations

import asyncio
import math
import re
import secrets
from dataclasses import dataclass, field
from enum import Enum
from typing import AsyncIterator, Protocol, Sequence


class TranscriptEventKind(str, Enum):
    INTERIM = "interim"
    FINAL_SEGMENT = "final_segment"
    REVISION = "revision"
    END_OF_TURN = "end_of_turn"
    ERROR = "error"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class TranscriptEvent:
    """One provider event; a final segment is not an end-of-turn signal.

    `stability` and `confidence` are absent when the provider does not expose
    them. `draft_eligible` is a provider-adapter decision, never inferred from
    a missing score or from the text itself.
    """

    turn_id: str
    generation: int
    sequence: int
    kind: TranscriptEventKind
    text: str | None = None
    segment_id: str | None = None
    stability: float | None = None
    confidence: float | None = None
    draft_eligible: bool = False
    error_code: str | None = None

    def __post_init__(self) -> None:
        if not self.turn_id or self.generation < 0 or self.sequence < 0:
            raise ValueError("Transcript event requires valid turn, generation and sequence")
        for name, value in (("stability", self.stability), ("confidence", self.confidence)):
            if value is not None and (not math.isfinite(value) or not 0.0 <= value <= 1.0):
                raise ValueError(f"{name} must be absent or in [0, 1]")
        if self.kind in {TranscriptEventKind.INTERIM, TranscriptEventKind.REVISION,
                         TranscriptEventKind.FINAL_SEGMENT, TranscriptEventKind.END_OF_TURN}:
            if self.text is None:
                raise ValueError(f"{self.kind.value} event requires text")
        if self.kind is TranscriptEventKind.END_OF_TURN and not self.text.strip():
            raise ValueError("end-of-turn transcript cannot be empty")
        if self.error_code is not None and not re.fullmatch(r"[a-z0-9_]{1,64}", self.error_code):
            raise ValueError("error_code must be a sanitized lowercase code")
        if self.draft_eligible and self.kind not in {
            TranscriptEventKind.INTERIM, TranscriptEventKind.REVISION
        }:
            raise ValueError("only an interim or revision can start a draft")


class CancellationToken:
    """Cooperative async cancellation; does not promise provider billing stops."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._reason: str | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        return self._reason

    def cancel(self, reason: str = "cancelled") -> None:
        if not self._event.is_set():
            self._reason = reason
            self._event.set()

    async def wait(self) -> None:
        await self._event.wait()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise asyncio.CancelledError(self._reason or "cancelled")


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    """Canonical history entry. Kept in coordinator memory only."""

    user_text: str
    assistant_text: str


class STTStream(Protocol):
    async def send_audio(self, pcm_frame: bytes, token: CancellationToken) -> None: ...

    def events(self) -> AsyncIterator[TranscriptEvent]: ...

    async def close(self) -> None: ...


class LLMClient(Protocol):
    def stream_response(
        self,
        transcript: str,
        history: Sequence[ConversationTurn],
        token: CancellationToken,
        draft_id: str,
    ) -> AsyncIterator[str]: ...


class TTSStream(Protocol):
    def stream_pcm(
        self, text: str, token: CancellationToken, draft_id: str
    ) -> AsyncIterator[bytes]: ...


class AudioTransport(Protocol):
    async def handoff(
        self,
        frames: Sequence[bytes],
        token: CancellationToken,
        turn_id: str,
        draft_id: str,
    ) -> None: ...

    async def stop(self, turn_id: str) -> None: ...


class TurnStatus(str, Enum):
    LISTENING = "listening"
    DRAFTING = "drafting"
    DRAFT_READY = "draft_ready"
    COMMITTED = "committed"
    FALLBACK = "fallback"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class TurnSpeculationState:
    turn_id: str
    generation: int
    status: TurnStatus
    draft_id: str | None
    draft_attempted: bool
    committed: bool
    playback_count: int
    buffered_bytes: int
    reason_code: str | None = None


@dataclass(slots=True)
class SpeculativeDraft:
    """Private draft material. Never serialized or written to diagnostics."""

    draft_id: str = field(default_factory=lambda: secrets.token_hex(16))
    turn_id: str = ""
    generation: int = 0
    source_transcript: str = ""
    token: CancellationToken = field(default_factory=CancellationToken, repr=False)
    task: asyncio.Task[None] | None = field(default=None, repr=False)
    response_text: str | None = field(default=None, repr=False)
    audio_frames: list[bytes] = field(default_factory=list, repr=False)
    buffered_bytes: int = 0
    ready: bool = False
    cancelled: bool = False
    error_code: str | None = None

    def discard_audio(self) -> None:
        self.audio_frames.clear()
        self.buffered_bytes = 0
        self.response_text = None
        self.source_transcript = ""

