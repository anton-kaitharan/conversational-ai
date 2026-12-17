"""Isolated mock-first speculation coordinator; not wired into production."""

from __future__ import annotations

import asyncio
import secrets
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from .contracts import (
    AudioTransport,
    BudgetAdapter,
    BudgetCapability,
    BudgetExhausted,
    BudgetProvider,
    BudgetRequest,
    BudgetUnits,
    CancellationToken,
    ConversationTurn,
    LLMClient,
    SpeculativeDraft,
    TTSStream,
    TranscriptEvent,
    TranscriptEventKind,
    TurnSpeculationState,
    TurnStatus,
)


def normalize_transcript(text: str) -> str:
    """Conservative NFC/case/whitespace normalization; retains every token."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


@dataclass(slots=True)
class _Turn:
    turn_id: str
    generation: int
    token: CancellationToken = field(default_factory=CancellationToken)
    status: TurnStatus = TurnStatus.LISTENING
    draft: SpeculativeDraft | None = None
    fallback_task: asyncio.Task[None] | None = field(default=None, repr=False)
    eot_task: asyncio.Task[None] | None = field(default=None, repr=False)
    draft_attempted: bool = False
    committed: bool = False
    release_started: bool = False
    playback_count: int = 0
    completed: bool = False
    eot_received: bool = False
    reason_code: str | None = None
    last_sequence: int = -1
    protection: str | None = None


class SpeculationCoordinator:
    """One-turn, one-draft prototype with private bounded PCM buffering.

    A validator must return a complete safe speech string or None. Draft text
    and frames are ephemeral. There is no disk, network, device, ledger, or
    production-session integration in this module.
    """

    def __init__(
        self,
        *,
        llm: LLMClient,
        tts: TTSStream,
        audio: AudioTransport,
        budget: BudgetAdapter,
        validate_response: Callable[[str], str | None],
        max_buffer_bytes: int = 512 * 1024,
        max_history_turns: int = 8,
        pcm_frame_bytes: int = 2,
        max_transcript_chars: int = 4096,
        max_response_chars: int = 8192,
    ) -> None:
        if (max_buffer_bytes <= 0 or max_history_turns < 0 or pcm_frame_bytes <= 0
                or max_transcript_chars <= 0 or max_response_chars <= 0):
            raise ValueError("buffer, history and PCM frame limits must be positive")
        self._llm = llm
        self._tts = tts
        self._audio = audio
        self._budget = budget
        self._validate_response = validate_response
        self._max_buffer_bytes = max_buffer_bytes
        self._max_history_turns = max_history_turns
        self._pcm_frame_bytes = pcm_frame_bytes
        self._max_transcript_chars = max_transcript_chars
        self._max_response_chars = max_response_chars
        self._generation = 0
        self._turn: _Turn | None = None
        self._history: list[ConversationTurn] = []
        self._lock = asyncio.Lock()
        self._stopped = False
        self._audio_cleanup_pending = 0

    @property
    def history(self) -> tuple[ConversationTurn, ...]:
        return tuple(self._history)

    @property
    def current_draft(self) -> SpeculativeDraft | None:
        return self._turn.draft if self._turn else None

    @property
    def state(self) -> TurnSpeculationState | None:
        turn = self._turn
        if turn is None:
            return None
        draft = turn.draft
        return TurnSpeculationState(
            turn_id=turn.turn_id,
            generation=turn.generation,
            status=turn.status,
            draft_id=draft.draft_id if draft else None,
            draft_attempted=turn.draft_attempted,
            committed=turn.committed,
            playback_count=turn.playback_count,
            buffered_bytes=draft.buffered_bytes if draft else 0,
            reason_code=turn.reason_code,
        )

    async def begin_turn(self) -> tuple[str, int]:
        async with self._lock:
            if self._stopped or self._audio_cleanup_pending:
                raise RuntimeError("coordinator is stopped; reset before starting another turn")
            if self._turn and not self._turn.completed:
                raise RuntimeError("only one active turn is allowed")
            turn_id = secrets.token_hex(16)
            turn = _Turn(turn_id, self._generation)
            if hasattr(self._budget, 'protect'):
                # Only fake providers are supported by the durable adapter. Its
                # estimator serializes JSON; NUL takes six bytes when escaped,
                # giving a conservative bound for every valid Unicode scalar.
                worst = self._llm.estimate_usage('\0' * self._max_transcript_chars,
                                                 tuple(self._history))
                self._budget.check_final_bounds(worst, self._max_response_chars)
                turn.protection = await self._budget.protect(turn_id, self._generation)
            self._turn = turn
            return turn_id, self._generation

    async def handle_event(self, event: TranscriptEvent) -> None:
        """Handle one event. EOT is the sole event that can commit audio."""
        finalize_now: tuple[_Turn, str] | None = None
        async with self._lock:
            turn = self._turn
            if (turn is None or self._stopped or event.generation != self._generation
                    or event.generation != turn.generation or event.turn_id != turn.turn_id
                    or turn.completed or turn.eot_received
                    or event.sequence <= turn.last_sequence):
                return
            turn.last_sequence = event.sequence
            if event.kind is TranscriptEventKind.ERROR:
                await self._cancel_draft(turn, "stt_error")
                turn.status = TurnStatus.FAILED
                turn.reason_code = event.error_code or "stt_error"
                turn.completed = True
                await self._release_protection(turn)
                return
            if event.kind is TranscriptEventKind.CLOSED:
                # A stream that closes before authoritative EOT cannot leave a
                # speculative draft alive. Treat it as a failed turn; never
                # synthesize or release from an incomplete provider stream.
                await self._cancel_draft(turn, "stream_closed")
                turn.status = TurnStatus.FAILED
                turn.reason_code = "stream_closed"
                turn.completed = True
                await self._release_protection(turn)
                return
            if event.kind is TranscriptEventKind.CONNECTED:
                return
            if event.kind is TranscriptEventKind.SPEECH_STARTED:
                return
            if event.kind is TranscriptEventKind.TURN_RESUMED:
                await self._cancel_draft(turn, "turn_resumed")
                if not turn.completed:
                    turn.status = TurnStatus.LISTENING
                    turn.reason_code = "turn_resumed"
                return
            if event.kind in {TranscriptEventKind.INTERIM, TranscriptEventKind.REVISION}:
                if turn.draft and normalize_transcript(event.text or "").startswith(
                    normalize_transcript(turn.draft.source_transcript)
                ):
                    # A growing prefix may keep private work alive, never commit it.
                    pass
                elif turn.draft and normalize_transcript(event.text or "") != normalize_transcript(
                    turn.draft.source_transcript
                ):
                    await self._cancel_draft(turn, "transcript_diverged")
                if event.draft_eligible and not turn.draft_attempted:
                    self._start_draft(turn, event.text or "")
                return
            if event.kind is TranscriptEventKind.FINAL_SEGMENT:
                # A finalized word/segment does not establish whole-turn EOT.
                return
            if event.kind is TranscriptEventKind.EAGER_END_OF_TURN:
                self._start_draft(turn, event.text or "")
                return
            if event.kind is TranscriptEventKind.END_OF_TURN:
                turn.eot_received = True
                final_text = event.text or ""
                if len(final_text) > self._max_transcript_chars:
                    await self._cancel_draft(turn, "transcript_limit")
                    turn.status = TurnStatus.FAILED
                    turn.reason_code = "transcript_limit"
                    turn.completed = True
                    await self._release_protection(turn)
                    return
                draft = turn.draft
                draft_matches = bool(
                    draft and not draft.cancelled and turn.draft_attempted
                    and normalize_transcript(final_text)
                    == normalize_transcript(draft.source_transcript)
                    and draft.generation == self._generation
                )
                if draft_matches and draft.task and not draft.task.done():
                    # Keep the one in-flight draft. EOT waits for its bounded
                    # private preparation instead of starting duplicate LLM/TTS.
                    turn.eot_task = asyncio.create_task(
                        self._finish_after_draft(turn, final_text, draft.task)
                    )
                    return
                finalize_now = (turn, final_text)
        if finalize_now is not None:
            await self._finalize_eot(*finalize_now)

    async def _finish_after_draft(self, turn: _Turn, final_text: str,
                                  draft_task: asyncio.Task[None]) -> None:
        try:
            await asyncio.shield(draft_task)
        except asyncio.CancelledError:
            return
        await self._finalize_eot(turn, final_text)

    async def _finalize_eot(self, turn: _Turn, final_text: str) -> None:
        release_payload: tuple[_Turn, str, str, tuple[bytes, ...], str] | None = None
        fallback_task: asyncio.Task[None] | None = None
        async with self._lock:
            if (not self._is_current(turn) or self._stopped or turn.completed
                    or not turn.eot_received or turn.generation != self._generation):
                return
            draft = turn.draft
            if (draft and not draft.cancelled and draft.ready and turn.draft_attempted
                    and normalize_transcript(final_text)
                    == normalize_transcript(draft.source_transcript)
                    and draft.generation == self._generation):
                await self._release_protection(turn)
                turn.committed = True
                turn.status = TurnStatus.COMMITTED
                release_payload = (
                    turn, final_text, draft.response_text or "",
                    tuple(draft.audio_frames), draft.draft_id,
                )
            else:
                await self._cancel_draft(turn, "draft_miss")
                turn.status = TurnStatus.FALLBACK
                fallback_task = asyncio.create_task(
                    self._sequential_fallback(turn, final_text)
                )
                turn.fallback_task = fallback_task
        if release_payload is not None:
            await self._release(*release_payload)
        if fallback_task is not None:
            try:
                await asyncio.shield(fallback_task)
            except asyncio.CancelledError:
                if not fallback_task.done():
                    raise

    def _start_draft(self, turn: _Turn, transcript: str) -> None:
        if (turn.draft_attempted or turn.completed or not transcript.strip()
                or len(transcript) > self._max_transcript_chars):
            return
        turn.draft_attempted = True
        draft = SpeculativeDraft(turn_id=turn.turn_id, generation=turn.generation,
                                 source_transcript=transcript)
        turn.draft = draft
        turn.status = TurnStatus.DRAFTING
        history = tuple(self._history)
        draft.task = asyncio.create_task(self._prepare_draft(turn, draft, history))

    async def _prepare_draft(self, turn: _Turn, draft: SpeculativeDraft,
                             history: Sequence[ConversationTurn]) -> None:
        try:
            draft.token.raise_if_cancelled()
            response = await self._collect_llm(draft.source_transcript, history,
                                               draft.token, turn.turn_id, draft.draft_id)
            draft.token.raise_if_cancelled()
            safe_response = self._validate_response(response)
            if (not safe_response or not safe_response.strip()
                    or len(safe_response) > self._max_response_chars):
                draft.error_code = "response_rejected"
                return
            frames, size = await self._collect_tts(
                safe_response, draft.token, turn.turn_id, draft.draft_id
            )
            draft.token.raise_if_cancelled()
            if self._is_current(turn) and not turn.completed and not draft.cancelled:
                draft.response_text = safe_response
                draft.audio_frames.extend(frames)
                draft.buffered_bytes = size
                draft.ready = bool(frames)
                if draft.ready:
                    turn.status = TurnStatus.DRAFT_READY
        except asyncio.CancelledError:
            draft.error_code = draft.error_code or "cancelled"
        except Exception as exc:  # sanitized class code only
            draft.error_code = f"draft_{type(exc).__name__.lower()}"

    async def _sequential_fallback(self, turn: _Turn, transcript: str) -> None:
        try:
            turn.token.raise_if_cancelled()
            history = tuple(self._history)
            response = await self._collect_llm(transcript, history, turn.token,
                                               turn.turn_id, f"fallback-{turn.turn_id}")
            turn.token.raise_if_cancelled()
            safe_response = self._validate_response(response)
            if (not safe_response or not safe_response.strip()
                    or len(safe_response) > self._max_response_chars):
                turn.status = TurnStatus.FAILED
                turn.reason_code = "response_rejected"
                turn.completed = True
                return
            frames, _ = await self._collect_tts(
                safe_response, turn.token, turn.turn_id, f"fallback-{turn.turn_id}"
            )
            turn.token.raise_if_cancelled()
            if not frames:
                turn.status = TurnStatus.FAILED
                turn.reason_code = "empty_audio"
                turn.completed = True
                return
            # No await between validity check and marking the one-use commit.
            if not self._is_current(turn) or turn.generation != self._generation:
                return
            turn.committed = True
            turn.status = TurnStatus.COMMITTED
            await self._release(turn, transcript, safe_response, frames,
                                f"fallback-{turn.turn_id}")
        except asyncio.CancelledError:
            turn.status = TurnStatus.CANCELLED
            turn.reason_code = "cancelled"
            turn.completed = True
        except Exception as exc:
            turn.status = TurnStatus.FAILED
            turn.reason_code = f"fallback_{type(exc).__name__.lower()}"
            turn.completed = True
        finally:
            await self._release_protection(turn)

    async def _collect_llm(self, transcript: str, history: Sequence[ConversationTurn],
                           token: CancellationToken, turn_id: str,
                           draft_id: str) -> str:
        usage = self._llm.estimate_usage(transcript, history)
        request = BudgetRequest(BudgetProvider.LLM, turn_id,
                                f"{draft_id}:llm", usage)
        await self._reserve_and_claim(request, token)
        chunks: list[str] = []
        total_chars = 0
        async for chunk in self._llm.stream_response(transcript, history, token, draft_id):
            token.raise_if_cancelled()
            if chunk:
                total_chars += len(chunk)
                if total_chars > self._max_response_chars:
                    raise BufferError("response_buffer_limit")
                chunks.append(chunk)
        return "".join(chunks)

    async def _collect_tts(self, text: str, token: CancellationToken,
                           turn_id: str, draft_id: str) -> tuple[list[bytes], int]:
        request = BudgetRequest(
            BudgetProvider.TTS, turn_id, f"{draft_id}:tts",
            BudgetUnits(characters=len(text), utf8_bytes=len(text.encode("utf-8"))),
        )
        await self._reserve_and_claim(request, token)
        frames: list[bytes] = []
        total = 0
        async for frame in self._tts.stream_pcm(text, token, draft_id):
            token.raise_if_cancelled()
            if not frame or len(frame) % self._pcm_frame_bytes:
                raise ValueError("invalid_pcm_frame")
            total += len(frame)
            if total > self._max_buffer_bytes:
                raise BufferError("audio_buffer_limit")
            frames.append(bytes(frame))
        return frames, total

    async def _reserve_and_claim(self, request: BudgetRequest,
                                 token: CancellationToken) -> BudgetCapability:
        token.raise_if_cancelled()
        turn = self._turn
        if (turn is not None and turn.protection is not None
                and request.turn_id == turn.turn_id
                and request.operation_id.startswith(f'fallback-{turn.turn_id}:')):
            capability = await self._budget.reserve_final(turn.protection, turn.generation, request)
        else:
            capability = await self._budget.reserve(request)
        # Reservation is conservatively consumed even if cancellation arrives
        # before submission. The capability is claimed once immediately before
        # invoking the fake provider boundary.
        token.raise_if_cancelled()
        if not await self._budget.claim(capability, request):
            raise BudgetExhausted("budget_capability_invalid_or_reused")
        token.raise_if_cancelled()
        return capability

    async def _release(self, turn: _Turn, transcript: str, response: str,
                       frames: Sequence[bytes], draft_id: str) -> None:
        if (not self._is_current(turn) or turn.token.cancelled or self._stopped
                or turn.generation != self._generation or turn.release_started):
            return
        # Mark before transport await: duplicate EOT/callbacks cannot replay.
        turn.release_started = True
        try:
            await self._audio.handoff(tuple(frames), turn.token, turn.turn_id, draft_id)
            if turn.token.cancelled or not self._is_current(turn):
                return
            turn.playback_count += 1
            turn.status = TurnStatus.COMPLETE
            turn.completed = True
            self._history.append(ConversationTurn(transcript, response))
            if len(self._history) > self._max_history_turns:
                del self._history[:len(self._history) - self._max_history_turns]
        except asyncio.CancelledError:
            turn.status = TurnStatus.CANCELLED
            turn.reason_code = "playback_cancelled"
            turn.completed = True
        except Exception as exc:
            turn.status = TurnStatus.FAILED
            turn.reason_code = f"playback_{type(exc).__name__.lower()}"
            turn.completed = True
        finally:
            if turn.draft:
                turn.draft.discard_audio()

    async def _cancel_draft(self, turn: _Turn, reason: str) -> None:
        draft = turn.draft
        if draft is None or draft.cancelled:
            return
        draft.cancelled = True
        draft.error_code = reason
        draft.token.cancel(reason)
        if draft.task and not draft.task.done():
            draft.task.cancel()
        draft.discard_audio()

    async def _release_protection(self, turn: _Turn) -> None:
        if turn.protection is not None:
            await self._budget.release(turn.protection, turn.turn_id, turn.generation)
            turn.protection = None

    def _is_current(self, turn: _Turn) -> bool:
        return self._turn is turn and turn.generation == self._generation

    async def wait_for_draft(self, timeout: float = 2.0) -> bool:
        turn = self._turn
        if turn is None or turn.draft is None or turn.draft.task is None:
            return False
        try:
            await asyncio.wait_for(asyncio.shield(turn.draft.task), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return False
        return turn.draft.ready

    async def reset(self) -> None:
        turn_to_stop: _Turn | None = None
        async with self._lock:
            turn = self._turn
            self._generation += 1
            self._stopped = False
            self._history.clear()
            self._turn = None
            if turn:
                turn.token.cancel("reset")
                await self._cancel_draft(turn, "reset")
                await self._release_protection(turn)
                if turn.fallback_task and not turn.fallback_task.done():
                    turn.fallback_task.cancel()
                if turn.eot_task and not turn.eot_task.done():
                    turn.eot_task.cancel()
                turn_to_stop = turn
                self._audio_cleanup_pending += 1
        if turn_to_stop is not None:
            try:
                await self._audio.stop(turn_to_stop.turn_id)
            finally:
                async with self._lock:
                    self._audio_cleanup_pending -= 1

    async def stop(self) -> None:
        turn_to_stop: _Turn | None = None
        async with self._lock:
            self._stopped = True
            turn = self._turn
            self._generation += 1
            if turn:
                turn.token.cancel("stop")
                await self._cancel_draft(turn, "stop")
                await self._release_protection(turn)
                if turn.fallback_task and not turn.fallback_task.done():
                    turn.fallback_task.cancel()
                if turn.eot_task and not turn.eot_task.done():
                    turn.eot_task.cancel()
                turn.status = TurnStatus.CANCELLED
                turn.reason_code = "stop"
                turn.completed = True
                turn_to_stop = turn
                self._audio_cleanup_pending += 1
        if turn_to_stop is not None:
            try:
                await self._audio.stop(turn_to_stop.turn_id)
            finally:
                async with self._lock:
                    self._audio_cleanup_pending -= 1

