from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.speculation import (
    BudgetExhausted,
    BudgetProvider,
    BudgetRequest,
    BudgetScope,
    BudgetUnits,
    CancellationToken,
    SpeculationCoordinator,
    TranscriptEvent,
    TranscriptEventKind as Kind,
    TurnStatus,
    normalize_transcript,
)
from santa.speculation.fakes import (
    FakeAudioTransport,
    FakeBudgetAdapter,
    FakeLLMClient,
    FakeSTTStream,
    FakeTTSStream,
)


def event(turn_id: str, generation: int, sequence: int, kind: Kind,
          text: str | None = None, *, eligible: bool = False,
          stability: float | None = None,
          error_code: str | None = None) -> TranscriptEvent:
    return TranscriptEvent(turn_id, generation, sequence, kind, text,
                           stability=stability, draft_eligible=eligible,
                           error_code=error_code)


def make(*, response: str = "Ho, that sounds lovely!", frames: tuple[bytes, ...] = (b"\0\0" * 16,),
         max_buffer: int = 1024, llm: FakeLLMClient | None = None,
         tts: FakeTTSStream | None = None,
         audio: FakeAudioTransport | None = None,
         budget: FakeBudgetAdapter | None = None,
         validator=lambda text: text.strip() if text.strip() else None):
    llm = llm or FakeLLMClient(response=response)
    tts = tts or FakeTTSStream(frames=frames)
    audio = audio or FakeAudioTransport()
    coordinator = SpeculationCoordinator(
        llm=llm, tts=tts, audio=audio, validate_response=validator,
        budget=budget or FakeBudgetAdapter(),
        max_buffer_bytes=max_buffer,
    )
    return coordinator, llm, tts, audio


def run(coro):
    return asyncio.run(coro)


def test_exact_ready_draft_commits_once_and_enters_history_only_after_handoff():
    async def scenario():
        c, llm, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "Hello Olaf", eligible=True))
        assert await c.wait_for_draft()
        assert c.history == ()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, " hello   Olaf "))
        await c.handle_event(event(turn, gen, 3, Kind.END_OF_TURN, "hello Olaf"))
        assert len(llm.calls) == 1
        assert [r.provider for r in c._budget.reserved] == [BudgetProvider.LLM, BudgetProvider.TTS]
        assert len(c._budget.claimed) == 2
        assert len(audio.handoffs) == 1
        assert c.state.status is TurnStatus.COMPLETE
        assert len(c.history) == 1
        assert c.history[0].user_text == " hello   Olaf "
    run(scenario())


def test_explicit_eager_event_starts_one_draft_and_turn_resumed_cancels_it():
    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLMClient(response="synthetic response", gate=gate)
        c, _, tts, audio = make(llm=llm)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.SPEECH_STARTED))
        await c.handle_event(event(turn, gen, 2, Kind.EAGER_END_OF_TURN, "Hello Olaf"))
        await asyncio.sleep(0)
        await c.handle_event(event(turn, gen, 3, Kind.TURN_RESUMED))
        gate.set()
        await asyncio.sleep(0)
        assert c.state.status is TurnStatus.LISTENING
        assert c.state.draft_attempted
        assert not tts.calls and not audio.handoffs
        await c.handle_event(event(turn, gen, 4, Kind.END_OF_TURN, "Hello Olaf, how are you?"))
        assert len(llm.calls) == 2  # cancelled draft plus separately reserved fallback
        assert len(tts.calls) == 1 and len(audio.handoffs) == 1
    run(scenario())


def test_eot_waits_for_matching_inflight_draft_without_duplicate_provider_work():
    async def scenario():
        tts = FakeTTSStream(gate=asyncio.Event())
        c, llm, _, audio = make(tts=tts)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.EAGER_END_OF_TURN, "Hello Olaf"))
        await tts.started.wait()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "Hello Olaf"))
        # The authoritative event schedules completion of the existing draft.
        assert c._turn.eot_task is not None and not c._turn.eot_task.done()
        tts.gate.set()
        await asyncio.wait_for(c._turn.eot_task, 0.5)
        assert len(llm.calls) == 1 and len(tts.calls) == 1
        assert len(audio.handoffs) == 1 and len(c.history) == 1
    run(scenario())


def test_fake_budget_is_atomic_provider_bound_and_one_use():
    async def scenario():
        limit = {BudgetProvider.STT: BudgetUnits(requests=1, audio_ms=15000,
                                                 estimated_billable_ms=15000)}
        budget = FakeBudgetAdapter(limits=limit)
        request = BudgetRequest(BudgetProvider.STT, "turn-1", "stream-1",
                                BudgetUnits(audio_ms=15000,
                                            estimated_billable_ms=15000))
        capability = await budget.reserve(request)
        assert await budget.claim(capability, request)
        assert not await budget.claim(capability, request)
        forged = type(capability)(capability.capability_id)
        assert not await budget.claim(forged, request)
        with pytest.raises(BudgetExhausted, match="stt_allowance_exhausted"):
            await budget.reserve(BudgetRequest(
                BudgetProvider.STT, "turn-2", "stream-2",
                BudgetUnits(audio_ms=1, estimated_billable_ms=1),
            ))
        # Reservations are spent even if a later caller is cancelled/fails.
        assert len(budget.reserved) == 1 and len(budget.claimed) == 1
    run(scenario())


def test_concurrent_fake_budget_reservations_cannot_overspend():
    async def scenario():
        budget = FakeBudgetAdapter(limits={
            BudgetProvider.LLM: BudgetUnits(requests=1, input_bytes=100,
                                           completion_tokens=100),
        })
        def request(operation: str) -> BudgetRequest:
            return BudgetRequest(BudgetProvider.LLM, "turn", operation,
                                 BudgetUnits(input_bytes=10, completion_tokens=10))

        results = await asyncio.gather(
            budget.reserve(request("a")), budget.reserve(request("b")),
            return_exceptions=True,
        )
        assert sum(not isinstance(result, Exception) for result in results) == 1
        assert sum(isinstance(result, BudgetExhausted) for result in results) == 1
        assert len(budget.reserved) == 1
    run(scenario())


def test_provider_budget_request_must_reserve_at_least_one_request():
    with pytest.raises(ValueError, match="include request count"):
        BudgetRequest(BudgetProvider.LLM, "turn", "operation",
                      BudgetUnits(requests=0, input_bytes=20))


def test_mock_budget_adapter_cannot_authorize_live_scope():
    async def scenario():
        budget = FakeBudgetAdapter()
        request = BudgetRequest(
            BudgetProvider.LLM, "turn", "live-operation",
            BudgetUnits(input_bytes=10, completion_tokens=10),
            scope=BudgetScope.LIVE,
        )
        with pytest.raises(BudgetExhausted, match="cannot_authorize_live"):
            await budget.reserve(request)
        assert not budget.reserved and not budget.claimed
    run(scenario())


def test_budget_exhaustion_fails_closed_before_mock_provider_submission():
    async def scenario():
        budget = FakeBudgetAdapter(limits={
            BudgetProvider.LLM: BudgetUnits(requests=0),
            BudgetProvider.TTS: BudgetUnits(requests=0),
        })
        c, llm, tts, audio = make(budget=budget)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.EAGER_END_OF_TURN, "synthetic"))
        await asyncio.sleep(0)
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "synthetic"))
        assert not llm.calls and not tts.calls and not audio.handoffs
        assert not budget.claimed
        assert c.state.status is TurnStatus.FAILED
    run(scenario())


@pytest.mark.parametrize("draft,final", [
    ("I like this", "I don't like this"),
    ("I want a gift", "I don't want a gift"),
    ("Hello Olaf", "Hello Olaf, how are you?"),
])
def test_divergence_or_prefix_extension_discards_private_draft_then_uses_sequential_fallback(draft, final):
    async def scenario():
        c, llm, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, draft, eligible=True))
        assert await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.REVISION, final))
        assert not audio.handoffs
        await c.handle_event(event(turn, gen, 3, Kind.END_OF_TURN, final))
        assert len(llm.calls) == 2
        assert len(audio.handoffs) == 1
        assert c.history[0].user_text == final
    run(scenario())


def test_final_segment_is_not_authoritative_end_of_turn():
    async def scenario():
        c, _, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "Tell me a story", eligible=True))
        assert await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.FINAL_SEGMENT, "Tell me a story", stability=1.0))
        assert not audio.handoffs
        assert c.history == ()
        assert c.state.status is TurnStatus.DRAFT_READY
    run(scenario())


def test_missing_scores_remain_missing_and_never_infer_draft_eligibility():
    async def scenario():
        c, llm, _, _ = make()
        turn, gen = await c.begin_turn()
        e = event(turn, gen, 1, Kind.INTERIM, "A partial")
        assert e.stability is None and e.confidence is None
        await c.handle_event(e)
        await asyncio.sleep(0)
        assert not llm.calls
        # A provider may explicitly mark an event eligible even when it has no
        # numeric score; the adapter signal is preserved rather than fabricated.
        await c.handle_event(event(turn, gen, 2, Kind.REVISION, "A partial", eligible=True))
        assert await c.wait_for_draft()
        assert llm.calls
    run(scenario())


def test_stale_generation_and_event_from_old_turn_are_ignored_after_reset():
    async def scenario():
        c, llm, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.reset()
        new_turn, new_gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "stale", eligible=True))
        await c.handle_event(event(new_turn, gen, 2, Kind.END_OF_TURN, "stale"))
        assert not llm.calls and not audio.handoffs and c.history == ()
        assert c.state.generation == new_gen
    run(scenario())


def test_reset_cancels_draft_before_tts_starts():
    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLMClient(response="reply", gate=gate)
        c, _, tts, audio = make(llm=llm)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "question", eligible=True))
        await asyncio.sleep(0)
        await c.reset()
        gate.set()
        await asyncio.sleep(0)
        assert len(llm.calls) == 1
        assert not tts.calls and not audio.handoffs and c.history == ()
    run(scenario())


def test_reset_after_synthesis_discards_audio_without_playback_or_history():
    async def scenario():
        c, _, tts, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "question", eligible=True))
        assert await c.wait_for_draft()
        assert tts.calls and c.state.buffered_bytes > 0
        await c.reset()
        assert not audio.handoffs and c.history == ()
        assert c.current_draft is None
    run(scenario())


def test_reset_during_audio_handoff_cancels_without_history_or_leaked_frames():
    async def scenario():
        audio = FakeAudioTransport(gate=asyncio.Event())
        c, _, _, _ = make(audio=audio)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "question", eligible=True))
        assert await c.wait_for_draft()
        eot = asyncio.create_task(c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "question")))
        await asyncio.wait_for(audio.started.wait(), .5)
        await c.reset()
        await asyncio.wait_for(eot, .5)
        assert audio.stopped_turns == [turn]
        assert not audio.handoffs and c.history == ()
    run(scenario())


def test_reset_waits_for_audio_cleanup_without_holding_coordinator_lock():
    async def scenario():
        audio = FakeAudioTransport(stop_gate=asyncio.Event())
        c, _, _, _ = make(audio=audio)
        turn, _ = await c.begin_turn()
        reset_task = asyncio.create_task(c.reset())
        await asyncio.wait_for(audio.stop_started.wait(), .5)
        acquired = await asyncio.wait_for(c._lock.acquire(), .1)
        assert acquired
        c._lock.release()
        with pytest.raises(RuntimeError, match="stopped; reset"):
            await c.begin_turn()
        audio.stop_gate.set()
        await asyncio.wait_for(reset_task, .5)
        assert audio.stopped_turns == [turn]
        await c.begin_turn()
    run(scenario())


def test_buffer_saturation_and_malformed_pcm_never_reach_audio():
    async def scenario():
        too_big = FakeTTSStream(frames=(b"\0" * 8,))
        c, _, _, audio = make(tts=too_big, max_buffer=4)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "question", eligible=True))
        await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "question"))
        assert c.state.status is TurnStatus.FAILED
        assert not audio.handoffs and c.history == ()

        bad_pcm = FakeTTSStream(frames=(b"\x00",))
        c2, _, _, audio2 = make(tts=bad_pcm)
        turn2, gen2 = await c2.begin_turn()
        await c2.handle_event(event(turn2, gen2, 1, Kind.INTERIM, "q", eligible=True))
        await c2.wait_for_draft()
        await c2.handle_event(event(turn2, gen2, 2, Kind.END_OF_TURN, "q"))
        assert not audio2.handoffs
    run(scenario())


def test_rejected_full_response_never_reaches_tts():
    async def scenario():
        c, _, tts, audio = make(validator=lambda _text: None)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "question", eligible=True))
        await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "question"))
        assert not tts.calls and not audio.handoffs
        assert c.state.status is TurnStatus.FAILED
        assert c.history == ()
    run(scenario())


def test_stt_fake_is_bounded_and_transmits_only_supplied_synthetic_pcm():
    async def scenario():
        stream = FakeSTTStream("synthetic-turn", 4)
        token = CancellationToken()
        budget = FakeBudgetAdapter()
        request = BudgetRequest(
            BudgetProvider.STT, "synthetic-turn", "synthetic-stream",
            BudgetUnits(audio_ms=20, estimated_billable_ms=20),
        )
        capability = await budget.reserve(request)
        assert await budget.claim(capability, request)
        await stream.open(capability, token)
        await stream.send_audio(b"\0\0" * 160, token)
        assert stream.audio_bytes == 320
        expected = event("synthetic-turn", 4, 1, Kind.END_OF_TURN, "synthetic")
        await stream.emit(expected)
        await stream.close()
        received = [item async for item in stream.events()]
        assert received == [expected]
        assert stream.closed
    run(scenario())


def test_ids_unique_and_normalization_keeps_negation_and_tokens():
    async def scenario():
        c, _, _, _ = make()
        first = await c.begin_turn()
        await c.reset()
        second = await c.begin_turn()
        assert first[0] != second[0]
        assert normalize_transcript("I don't want it") != normalize_transcript("I want it")
        assert normalize_transcript("  Olaf,\thello! ") == "olaf, hello!"
    run(scenario())


def test_provider_error_marks_turn_failed_and_cancels_draft():
    async def scenario():
        c, llm, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "partial", eligible=True))
        await asyncio.sleep(0)
        await c.handle_event(event(turn, gen, 2, Kind.ERROR, error_code="stream_error"))
        await asyncio.sleep(0)
        assert c.state.status is TurnStatus.FAILED
        assert c.state.reason_code == "stream_error"
        assert c.history == () and not audio.handoffs
        assert len(llm.calls) <= 1
    run(scenario())


@pytest.mark.parametrize("failure", ["llm", "tts"])
def test_fake_provider_failures_do_not_release_audio_or_pollute_history(failure):
    async def scenario():
        llm = FakeLLMClient(response="reply", fail=failure == "llm")
        tts = FakeTTSStream(fail=failure == "tts")
        c, _, _, audio = make(llm=llm, tts=tts)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "hello", eligible=True))
        await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "hello"))
        assert not audio.handoffs and c.history == ()
        assert c.state.status is TurnStatus.FAILED
    run(scenario())


def test_only_one_speculative_draft_is_started_per_turn():
    async def scenario():
        c, llm, _, audio = make()
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "a", eligible=True))
        assert await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.REVISION, "a longer prefix", eligible=True))
        await c.handle_event(event(turn, gen, 3, Kind.REVISION, "a longer prefix indeed", eligible=True))
        assert len(llm.calls) == 1 and not audio.handoffs
    run(scenario())


def test_response_text_limit_bounds_untrusted_stream_buffer():
    async def scenario():
        llm = FakeLLMClient(response="x " * 30)
        c = SpeculationCoordinator(
            llm=llm, tts=FakeTTSStream(), audio=FakeAudioTransport(),
            budget=FakeBudgetAdapter(),
            validate_response=lambda text: text, max_response_chars=20,
        )
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "hello", eligible=True))
        assert not await c.wait_for_draft()
        await c.handle_event(event(turn, gen, 2, Kind.END_OF_TURN, "hello"))
        assert c.state.status is TurnStatus.FAILED
        assert not c.history
    run(scenario())


def test_stop_cancels_speculative_work_and_requires_reset_before_restart():
    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLMClient(response="reply", gate=gate)
        c, _, tts, audio = make(llm=llm)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, Kind.INTERIM, "hello", eligible=True))
        await asyncio.sleep(0)
        await c.stop()
        gate.set()
        await asyncio.sleep(0)
        assert not tts.calls and not audio.handoffs and c.history == ()
        assert c.state.status is TurnStatus.CANCELLED
        with pytest.raises(RuntimeError):
            await c.begin_turn()
        await c.reset()
        await c.begin_turn()
    run(scenario())


def test_reset_cancels_sequential_fallback_before_later_provider_stage():
    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLMClient(response="reply", gate=gate)
        c, _, tts, audio = make(llm=llm)
        turn, gen = await c.begin_turn()
        eot_task = asyncio.create_task(
            c.handle_event(event(turn, gen, 1, Kind.END_OF_TURN, "final question"))
        )
        await asyncio.sleep(0)
        await c.reset()
        gate.set()
        await asyncio.wait_for(eot_task, .5)
        assert not tts.calls and not audio.handoffs and c.history == ()
    run(scenario())

