"""Isolated mock-first speculation coordinator; not wired into production."""

from __future__ import annotations

import asyncio
import io
import secrets
import threading
import time
import unicodedata
import wave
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
    end_of_turn_monotonic_ns: int | None = None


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
        groq_config=None,
        groq_fake_transport=None,
        fish_fake_transport=None,
        fish_streaming: bool = False,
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
        if (groq_config is None) != (groq_fake_transport is None):
            raise ValueError('Groq mock mode requires both configuration and fake transport')
        if groq_config is not None:
            from .durable_budget import DurableMockBudget
            if not isinstance(budget, DurableMockBudget) or not callable(groq_fake_transport):
                raise ValueError('Groq mock mode requires a durable mock budget and fake transport')
            groq_config.validate()
        self._groq_config = groq_config
        self._groq_fake = groq_fake_transport
        if fish_fake_transport is not None and (not callable(fish_fake_transport) or groq_config is None):
            raise ValueError('Fish mock mode requires validated Groq mock mode and a fake transport')
        if type(fish_streaming) is not bool:
            raise ValueError('Fish streaming selection must be boolean')
        self._fish_fake = fish_fake_transport
        self._fish_streaming = fish_streaming
        self._session_id = secrets.token_hex(16)
        self._pending_groq = {}
        self._pending_fish = {}
        self._metrics_lock = threading.Lock()
        self._metrics = {name: 0 for name in (
            'speculative_llm_attempts', 'final_llm_attempts', 'speculative_tts_attempts',
            'final_tts_attempts', 'llm_request_bytes', 'reserved_completion_tokens',
            'reported_input_tokens', 'reported_completion_tokens', 'reported_reasoning_tokens',
            'tts_characters', 'tts_utf8_bytes', 'submitted_llm_request_bytes',
            'submitted_llm_completion_limit', 'submitted_tts_characters',
            'submitted_tts_utf8_bytes', 'speculation_hits', 'speculation_misses',
            'cancelled_drafts')}
        self._metrics.update({'eager_end_of_turn_events': 0,
                              'authoritative_end_of_turn_events': 0,
                              'eot_to_playback_handoff_ms': None})
        self._draft_usage = {}
        self._wasted_drafts = set()

    @property
    def telemetry(self) -> dict[str, int | float | None]:
        """In-memory operational counts; no visitor content or billing claims."""
        with self._metrics_lock:
            result = dict(self._metrics)
            result['wasted_speculative_llm_attempts'] = sum(
                self._draft_usage.get(draft, {}).get('llm', 0) for draft in self._wasted_drafts)
            result['wasted_speculative_tts_attempts'] = sum(
                self._draft_usage.get(draft, {}).get('tts', 0) for draft in self._wasted_drafts)
            for field in ('llm_bytes', 'llm_tokens', 'tts_chars', 'tts_bytes'):
                result[f'wasted_speculative_{field}'] = sum(
                    self._draft_usage.get(draft, {}).get(field, 0) for draft in self._wasted_drafts)
            return result

    def _record_attempt(self, provider: str, final: bool, draft_id: str,
                        inputs: int, outputs: int) -> None:
        with self._metrics_lock:
            self._metrics[f'{"final" if final else "speculative"}_{provider}_attempts'] += 1
            if provider == 'llm':
                self._metrics['submitted_llm_request_bytes'] += inputs
                self._metrics['submitted_llm_completion_limit'] += outputs
            else:
                self._metrics['submitted_tts_characters'] += inputs
                self._metrics['submitted_tts_utf8_bytes'] += outputs
            if not final:
                usage = self._draft_usage.setdefault(draft_id, {})
                usage[provider] = usage.get(provider, 0) + 1

    def _record_reservation(self, provider: str, final: bool, draft_id: str,
                            inputs: int, outputs: int) -> None:
        with self._metrics_lock:
            if provider == 'llm':
                self._metrics['llm_request_bytes'] += inputs
                self._metrics['reserved_completion_tokens'] += outputs
                fields = ('llm_bytes', 'llm_tokens')
            else:
                self._metrics['tts_characters'] += inputs
                self._metrics['tts_utf8_bytes'] += outputs
                fields = ('tts_chars', 'tts_bytes')
            if not final:
                usage = self._draft_usage.setdefault(draft_id, {})
                usage[fields[0]] = usage.get(fields[0], 0) + inputs
                usage[fields[1]] = usage.get(fields[1], 0) + outputs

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
                # JSON's default ASCII escaping uses up to twelve bytes for an
                # astral Unicode scalar (a surrogate pair), rather than six.
                if self._groq_config is not None:
                    from santa.dialogue.groq import prepare_request, PROMPT
                    messages = [{'role': 'system', 'content': PROMPT}]
                    for old in self._history:
                        messages.extend([{'role': 'user', 'content': old.user_text},
                                         {'role': 'assistant', 'content': old.assistant_text}])
                    messages.append({'role': 'user', 'content': '\U0010ffff' * self._max_transcript_chars})
                    _, size, tokens = prepare_request(self._groq_config, messages)
                    worst = BudgetUnits(input_bytes=size, completion_tokens=tokens)
                else:
                    candidates = [self._llm.estimate_usage(char * self._max_transcript_chars,
                                                           tuple(self._history))
                                  for char in ('\0', '\U0010ffff')]
                    worst = BudgetUnits(input_bytes=max(x.input_bytes for x in candidates),
                                        completion_tokens=max(x.completion_tokens for x in candidates))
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
                with self._metrics_lock:
                    self._metrics['eager_end_of_turn_events'] += 1
                self._start_draft(turn, event.text or "")
                return
            if event.kind is TranscriptEventKind.END_OF_TURN:
                turn.eot_received = True
                turn.end_of_turn_monotonic_ns = time.monotonic_ns()
                with self._metrics_lock:
                    self._metrics['authoritative_end_of_turn_events'] += 1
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
                with self._metrics_lock:
                    self._metrics['speculation_hits'] += 1
                turn.committed = True
                turn.status = TurnStatus.COMMITTED
                release_payload = (
                    turn, final_text, draft.response_text or "",
                    tuple(draft.audio_frames), draft.draft_id,
                )
            else:
                if turn.draft_attempted:
                    with self._metrics_lock:
                        self._metrics['speculation_misses'] += 1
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
        if self._groq_config is not None and self._fish_fake is not None:
            # Do not start the LLM when final holds leave no capacity for a
            # speculative provider pair. The snapshot is advisory: each actual
            # reservation remains atomic and may still fail under concurrency.
            try:
                snapshot = self._budget.capacity_snapshot()
                for provider in ('llm', 'tts'):
                    capacity = snapshot[provider]
                    if any(capacity[f'remaining_{unit}'] <= capacity[f'protected_{unit}']
                           for unit in ('requests', 'input', 'output')):
                        turn.reason_code = 'speculative_capacity_unavailable'
                        return
            except Exception:
                turn.reason_code = 'speculative_capacity_unavailable'
                return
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
        if self._groq_config is not None:
            return await self._collect_groq(transcript, history, token, turn_id, draft_id)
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

    async def _collect_groq(self, transcript: str, history: Sequence[ConversationTurn],
                            token: CancellationToken, turn_id: str, draft_id: str) -> str:
        """Exact-payload durable authorization against an injected fake only."""
        from santa.cloud_dashboard.mock_authorization import MockAuthorization, MockRequest, MockTransport
        from santa.dialogue.groq import PROMPT, URL, Session, prepare_request
        token.raise_if_cancelled()
        turn = self._turn
        if turn is None or turn.turn_id != turn_id or not self._is_current(turn):
            raise asyncio.CancelledError('stale turn')
        messages = [{'role': 'system', 'content': PROMPT}]
        for old in history:
            messages.extend([{'role': 'user', 'content': old.user_text},
                             {'role': 'assistant', 'content': old.assistant_text}])
        messages.append({'role': 'user', 'content': transcript})
        body, size, tokens = prepare_request(self._groq_config, messages)
        final = draft_id == f'fallback-{turn_id}'
        ledger = self._budget.ledger
        if final:
            reservation = ledger.convert_final(turn.protection, generation=turn.generation,
                turn_id=turn_id, provider='llm', input_units=size, output_units=tokens, payload=body)
        else:
            reservation = ledger.reserve(self._budget.allowances[BudgetProvider.LLM],
                scope='mock', provider='llm', input_units=size, output_units=tokens)
        self._record_reservation('llm', final, draft_id, size, tokens)
        request = MockRequest(self._session_id, turn.generation, turn_id, draft_id,
            'final' if final else 'speculative', 'llm', self._groq_config.model, URL, 'POST', body)
        authorization = MockAuthorization(ledger)
        capability = authorization.bind(reservation, request)
        self._pending_groq[id(token)] = (authorization, capability, request)
        cancel = threading.Event()
        try:
            # Yield gives cancellation a chance to invalidate the committed but
            # unclaimed capability before any fake transport invocation.
            await asyncio.sleep(0)
            token.raise_if_cancelled()
            def fake_provider(req):
                self._record_attempt('llm', final, draft_id, size, tokens)
                return self._groq_fake(req)
            boundary = MockTransport(authorization, fake_provider,
                lambda session, generation, current_turn, current_draft:
                    session == self._session_id and generation == self._generation
                    and current_turn == turn_id and current_draft == draft_id
                    and self._is_current(turn) and not token.cancelled)
            def opener(outgoing, timeout):
                if outgoing.data != body or outgoing.get_method() != 'POST':
                    raise ValueError('Groq mock request changed after authorization')
                return boundary.submit(capability, request)
            def execute():
                provider = Session(self._groq_config, opener=opener)
                return provider._request(messages, transcript, provider._revision, cancel,
                                         endpoint='http://127.0.0.1:1/mock-groq')
            result = await asyncio.to_thread(execute)
            token.raise_if_cancelled()
            with self._metrics_lock:
                for key, value in (('reported_input_tokens', result.input_tokens),
                                   ('reported_completion_tokens', result.output_tokens),
                                   ('reported_reasoning_tokens', result.reasoning_tokens)):
                    if value is not None:
                        self._metrics[key] += value
            if not result.validation.accepted:
                raise ValueError('Groq response rejected by safety validation')
            return result.text
        finally:
            cancel.set()
            pending = self._pending_groq.pop(id(token), None)
            if pending is not None:
                pending[0].invalidate(pending[1], pending[2])

    async def _collect_tts(self, text: str, token: CancellationToken,
                           turn_id: str, draft_id: str) -> tuple[list[bytes], int]:
        if self._fish_fake is not None:
            return await self._collect_fish(text, token, turn_id, draft_id)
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

    async def _collect_fish(self, text: str, token: CancellationToken,
                            turn_id: str, draft_id: str) -> tuple[list[bytes], int]:
        """Bind validated text to a durable mock capability before fake synthesis."""
        from santa.cloud_dashboard.mock_authorization import MockAuthorization, MockRequest, MockTransport
        from santa.tts.fish_audio import ENDPOINT, MODEL_ID, VOICE_ID, serialize_tts_request
        from santa.tts.fish_streaming import RATE
        token.raise_if_cancelled()
        turn = self._turn
        if turn is None or turn.turn_id != turn_id or not self._is_current(turn):
            raise asyncio.CancelledError('stale turn')
        body = serialize_tts_request(text, VOICE_ID, streaming=self._fish_streaming, sample_rate=RATE)
        inputs, outputs = len(text), len(text.encode('utf-8'))
        final = draft_id == f'fallback-{turn_id}'
        ledger = self._budget.ledger
        if final:
            reservation = ledger.convert_final(turn.protection, generation=turn.generation,
                turn_id=turn_id, provider='tts', input_units=inputs, output_units=outputs, payload=body)
        else:
            reservation = ledger.reserve(self._budget.allowances[BudgetProvider.TTS],
                scope='mock', provider='tts', input_units=inputs, output_units=outputs)
        self._record_reservation('tts', final, draft_id, inputs, outputs)
        # The voice is bound by the exact serialized payload, while the model
        # is separately bound in the request metadata.
        request = MockRequest(self._session_id, turn.generation, turn_id, draft_id,
            'final' if final else 'speculative', 'tts', MODEL_ID, ENDPOINT, 'POST', body)
        authorization = MockAuthorization(ledger)
        capability = authorization.bind(reservation, request)
        self._pending_fish[id(token)] = (authorization, capability, request)
        try:
            await asyncio.sleep(0)
            token.raise_if_cancelled()
            def fake_provider(req):
                self._record_attempt('tts', final, draft_id, inputs, outputs)
                return self._fish_fake(req)
            boundary = MockTransport(authorization, fake_provider,
                lambda session, generation, current_turn, current_draft:
                    session == self._session_id and generation == self._generation
                    and current_turn == turn_id and current_draft == draft_id
                    and self._is_current(turn) and not token.cancelled)
            output = await asyncio.to_thread(boundary.submit, capability, request)
            token.raise_if_cancelled()
            if self._fish_streaming:
                chunks = (output,) if isinstance(output, bytes) else output
                if not isinstance(chunks, (tuple, list)):
                    raise ValueError('Invalid fake Fish PCM chunks')
                assembled = bytearray()
                for chunk in chunks:
                    token.raise_if_cancelled()
                    if not isinstance(chunk, bytes) or len(assembled) + len(chunk) > self._max_buffer_bytes:
                        raise ValueError('Invalid or oversized fake Fish PCM')
                    assembled.extend(chunk)
                pcm = bytes(assembled)
            else:
                if not isinstance(output, bytes) or len(output) > self._max_buffer_bytes + 65536:
                    raise ValueError('Invalid or oversized fake Fish WAV')
                try:
                    with wave.open(io.BytesIO(output), 'rb') as audio:
                        if (audio.getnchannels() != 1 or audio.getsampwidth() != 2
                                or audio.getframerate() != RATE or audio.getcomptype() != 'NONE'):
                            raise ValueError('Unsupported fake Fish WAV format')
                        expected = audio.getnframes() * 2
                        pcm = audio.readframes(self._max_buffer_bytes // 2 + 1)
                        if len(pcm) != expected:
                            raise ValueError('Incomplete or oversized fake Fish WAV')
                except (wave.Error, EOFError):
                    raise ValueError('Invalid fake Fish WAV') from None
            if not pcm or len(pcm) % self._pcm_frame_bytes or len(pcm) > self._max_buffer_bytes:
                raise ValueError('Invalid or oversized fake Fish PCM')
            return [pcm], len(pcm)
        finally:
            pending = self._pending_fish.pop(id(token), None)
            if pending is not None:
                pending[0].invalidate(pending[1], pending[2])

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
        if turn.end_of_turn_monotonic_ns is not None:
            elapsed_ms = max(0.0, (time.monotonic_ns() - turn.end_of_turn_monotonic_ns) / 1_000_000)
            with self._metrics_lock:
                self._metrics['eot_to_playback_handoff_ms'] = round(elapsed_ms, 3)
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
        with self._metrics_lock:
            self._metrics['cancelled_drafts'] += 1
            self._wasted_drafts.add(draft.draft_id)
        draft.error_code = reason
        draft.token.cancel(reason)
        self._invalidate_groq(draft.token)
        self._invalidate_fish(draft.token)
        if draft.task and not draft.task.done():
            draft.task.cancel()
        draft.discard_audio()

    def _invalidate_groq(self, token: CancellationToken) -> None:
        pending = self._pending_groq.get(id(token))
        if pending is not None:
            pending[0].invalidate(pending[1], pending[2])

    def _invalidate_fish(self, token: CancellationToken) -> None:
        pending = self._pending_fish.get(id(token))
        if pending is not None:
            pending[0].invalidate(pending[1], pending[2])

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
                self._invalidate_groq(turn.token)
                self._invalidate_fish(turn.token)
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
                self._invalidate_groq(turn.token)
                self._invalidate_fish(turn.token)
                await self._cancel_draft(turn, "stop")
                await self._release_protection(turn)
                if turn.fallback_task and not turn.fallback_task.done():
                    turn.fallback_task.cancel()
                if turn.eot_task and not turn.eot_task.done():
                    turn.eot_task.cancel()
                # Cleanup must not erase an already-recorded terminal result
                # (notably a pre-EOT stream failure) as operator cancellation.
                if not turn.completed:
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

