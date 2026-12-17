"""Accounted Flux + real request builders + durable fake provider boundary."""
import asyncio
import json
import sqlite3
import threading

import pytest

from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.accounted_session import AccountedSpeculationSession
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind as Kind
from santa.speculation.deepgram_flux import FLUX_ENDPOINT
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.contracts import BudgetExhausted
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream
from santa.dialogue.groq import PROMPT, prepare_request
from test_coordinator_fish_authorization import setup, wav
from test_coordinator_groq_authorization import response
from test_stream_budget import Socket
from test_deepgram_flux_mock import FakeWebSocket, fixture


async def open_session(tmp_path, *, tts_requests=3, llm_fake=None):
    llm_calls, tts_calls = [], []
    ledger, li, ti, coordinator, audio = setup(
        tmp_path, lambda req: (tts_calls.append(req), wav())[1], tts_requests=tts_requests)
    def groq(req):
        llm_calls.append(req)
        return llm_fake(req) if llm_fake else response()
    coordinator._groq_fake = groq
    stt = ledger.authorize(scope='mock', provider='stt', requests=1,
                           input_units=1000, output_units=5000, confirmed=True)
    turn, gen = await coordinator.begin_turn()
    budget = StreamBudget(ledger)
    capability = budget.reserve(stt, session=turn, generation=gen, max_audio_ms=1000,
        max_bytes=32000, max_lifetime_ms=5000, destination=FLUX_ENDPOINT, model='flux-general-en')
    adapter = make_accounted_flux(transport=Socket(), budget=budget, capability=capability,
        session=turn, generation=gen, current_generation=lambda: gen, api_key='fake')
    session = AccountedSpeculationSession(coordinator, adapter)
    await session.open()
    await session.send_audio(b'\0\0' * 1280)
    return ledger, li, ti, coordinator, audio, llm_calls, tts_calls, session, turn, gen


def ev(turn, gen, number, kind, text=None):
    return TranscriptEvent(turn, gen, number, kind, text)


@pytest.mark.parametrize('case', ['hit', 'diverge', 'resumed', 'insufficient'])
def test_integrated_draft_and_authoritative_fallback(tmp_path, case):
    async def scenario():
        ledger, li, ti, c, audio, llms, tts, session, turn, gen = await open_session(
            tmp_path, tts_requests=1 if case == 'insufficient' else 3)
        if case == 'insufficient':
            # Final TTS hold consumes the only slot, so no draft starts.
            await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        else:
            await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert await c.wait_for_draft()
        assert not audio.handoffs and c.history == ()
        if case == 'resumed':
            await session.dispatch(ev(turn, gen, 2, Kind.TURN_RESUMED))
        final = 'hello' if case == 'hit' else 'hello again'
        await session.dispatch(ev(turn, gen, 3, Kind.END_OF_TURN, final))
        await session.dispatch(ev(turn, gen, 4, Kind.END_OF_TURN, final))
        expected = (1, 1) if case in ('hit', 'insufficient') else (2, 2)
        assert (len(llms), len(tts)) == expected
        assert len(audio.handoffs) == 1 and len(c.history) == 1
        assert c.history[0].user_text == final and c._turn.protection is None
        assert ledger.status(li)['used_requests'] == len(llms)
        assert ledger.status(ti)['used_requests'] == len(tts)
        assert ledger.status(li)['used_input'] == sum(len(x.payload) for x in llms)
        assert ledger.status(ti)['used_input'] == sum(len(json.loads(x.payload)['text']) for x in tts)
        assert ledger.status(ti)['used_output'] == sum(len(json.loads(x.payload)['text'].encode()) for x in tts)
        metrics = c.telemetry
        assert metrics['speculative_llm_attempts'] == (0 if case == 'insufficient' else 1)
        assert metrics['speculative_tts_attempts'] == (0 if case == 'insufficient' else 1)
        assert metrics['final_llm_attempts'] == (0 if case == 'hit' else 1)
        assert metrics['final_tts_attempts'] == (0 if case == 'hit' else 1)
        assert metrics['llm_request_bytes'] == sum(len(x.payload) for x in llms)
        assert metrics['submitted_llm_request_bytes'] == sum(len(x.payload) for x in llms)
        assert metrics['submitted_llm_completion_limit'] == len(llms) * 128
        assert metrics['submitted_tts_characters'] == sum(len(json.loads(x.payload)['text']) for x in tts)
        assert metrics['submitted_tts_utf8_bytes'] == sum(len(json.loads(x.payload)['text'].encode()) for x in tts)
        assert metrics['reserved_completion_tokens'] == len(llms) * 128
        assert metrics['reported_input_tokens'] == len(llms) * 10
        assert metrics['reported_completion_tokens'] == len(llms) * 5
        assert metrics['speculation_hits'] == (1 if case == 'hit' else 0)
        assert metrics['speculation_misses'] == (0 if case == 'hit' else 1)
        assert metrics['wasted_speculative_llm_attempts'] == (0 if case in ('hit', 'insufficient') else 1)
        with ledger._open() as db:
            assert db.execute("SELECT COUNT(*) FROM final_capacity WHERE state='held'").fetchone()[0] == 0
            assert db.execute('SELECT accepted_bytes,handed_bytes FROM streaming_sessions').fetchone() == (2560, 2560)
        capacity = c._budget.capacity_snapshot()
        assert capacity['llm']['protected_requests'] == capacity['tts']['protected_requests'] == 0
        assert capacity['llm']['remaining_requests'] == 3 - len(llms)
        await session.stop()
    asyncio.run(scenario())


def test_integrated_divergence_while_claimed_llm_is_running(tmp_path):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        def block(_):
            started.set(); release.wait(2); return response()
        ledger, li, ti, c, audio, llms, tts, session, turn, gen = await open_session(tmp_path, llm_fake=block)
        await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await asyncio.to_thread(started.wait, 1)
        c._groq_fake = lambda req: (llms.append(req), response())[1]
        await session.dispatch(ev(turn, gen, 2, Kind.REVISION, 'different question'))
        release.set()
        await session.dispatch(ev(turn, gen, 3, Kind.END_OF_TURN, 'hello again'))
        assert (len(llms), len(tts), len(audio.handoffs), len(c.history)) == (2, 1, 1, 1)
        assert ledger.status(li)['used_requests'] == 2 and ledger.status(ti)['used_requests'] == 1
        await session.stop()
    asyncio.run(scenario())


def test_integrated_stream_failure_after_draft_discards_audio(tmp_path):
    async def scenario():
        _, _, _, c, audio, llms, tts, session, turn, gen = await open_session(tmp_path)
        await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft()
        await session.fail()
        await session.dispatch(ev(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        assert (len(llms), len(tts)) == (1, 1)
        assert not audio.handoffs and c.history == () and c._turn.protection is None
    asyncio.run(scenario())


@pytest.mark.parametrize('stage', ['llm', 'tts'])
def test_integrated_stream_failure_during_provider_work(tmp_path, stage):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        def block(_):
            started.set(); release.wait(2)
            return response() if stage == 'llm' else wav()
        ledger, li, ti, c, audio, llms, tts, session, turn, gen = await open_session(
            tmp_path, llm_fake=block if stage == 'llm' else None)
        if stage == 'tts':
            c._fish_fake = lambda req: (tts.append(req), block(req))[1]
        await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await asyncio.to_thread(started.wait, 1)
        await session.fail()
        release.set()
        await asyncio.sleep(0)
        await session.dispatch(ev(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        assert c.history == () and not audio.handoffs and c._turn.protection is None
        assert ledger.status(li)['used_requests'] == 1
        assert ledger.status(ti)['used_requests'] == (1 if stage == 'tts' else 0)
    asyncio.run(scenario())


def test_final_groq_payload_exceeds_hold_fails_closed(tmp_path):
    async def scenario():
        ledger, li, ti, c, audio, llms, tts, session, turn, gen = await open_session(tmp_path)
        # Simulate a changed bound after protection to exercise the actual
        # serialized request check, rather than the transcript-length guard.
        c._max_transcript_chars = 12000
        await session.dispatch(ev(turn, gen, 1, Kind.END_OF_TURN, 'x' * 11000))
        assert not llms and not tts and not audio.handoffs and c.history == ()
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 0
        assert c.state.status.value == 'failed' and c._turn.protection is None
        await session.stop()
    asyncio.run(scenario())


def test_database_lock_fails_before_any_provider_attempt(tmp_path):
    async def scenario():
        ledger, _, _, c, audio = setup(tmp_path, lambda req: wav())
        ledger.timeout_seconds = .05
        lock = sqlite3.connect(ledger.path, isolation_level=None)
        try:
            lock.execute('BEGIN IMMEDIATE')
            with pytest.raises(BudgetExhausted):
                await c.begin_turn()
        finally:
            lock.rollback(); lock.close()
        assert c.state is None and c.telemetry['speculative_llm_attempts'] == 0
        assert not audio.handoffs
    asyncio.run(scenario())


def test_concurrent_sessions_cannot_share_protected_final_capacity(tmp_path):
    async def scenario():
        ledger, _, _, first, _ = setup(tmp_path, lambda req: wav(), tts_requests=1)
        second = SpeculationCoordinator(llm=FakeLLMClient(), tts=FakeTTSStream(),
            audio=FakeAudioTransport(), budget=first._budget, validate_response=lambda t: t,
            max_transcript_chars=100, max_response_chars=100,
            groq_config=first._groq_config, groq_fake_transport=lambda req: response(),
            fish_fake_transport=lambda req: wav())
        results = await asyncio.gather(first.begin_turn(), second.begin_turn(), return_exceptions=True)
        assert sum(isinstance(item, BudgetExhausted) for item in results) == 1
        assert sum(isinstance(item, tuple) for item in results) == 1
        await first.stop(); await second.stop()
        assert ledger.status(first._budget.allowances[next(p for p in first._budget.allowances if p.value == 'tts')])['used_requests'] == 0
    asyncio.run(scenario())


def test_final_preflight_covers_astral_unicode_json_escapes(tmp_path):
    async def scenario():
        _, _, _, c, audio = setup(tmp_path, lambda req: wav())
        def size(char):
            return prepare_request(c._groq_config, [
                {'role': 'system', 'content': PROMPT},
                {'role': 'user', 'content': char * 100},
            ])[1]
        assert size('\U0010ffff') > size('\0')
        from santa.speculation.contracts import BudgetProvider
        c._budget.bounds[BudgetProvider.LLM] = (size('\0'), 128)
        with pytest.raises(BudgetExhausted, match='configured_final_bounds_insufficient'):
            await c.begin_turn()
        assert not audio.handoffs
    asyncio.run(scenario())


def test_real_flux_event_mapping_reaches_authorized_provider_commit(tmp_path):
    async def scenario():
        calls = []
        ledger, li, ti, c, audio = setup(tmp_path, lambda req: (calls.append(('tts', req)), wav())[1])
        c._groq_fake = lambda req: (calls.append(('llm', req)), response())[1]
        stt = ledger.authorize(scope='mock', provider='stt', requests=1,
                               input_units=1000, output_units=5000, confirmed=True)
        turn, gen = await c.begin_turn()
        capability = StreamBudget(ledger).reserve(stt, session=turn, generation=gen,
            max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
            destination=FLUX_ENDPOINT, model='flux-general-en')
        socket = FakeWebSocket([
            {'type': 'Connected', 'sequence_id': 0},
            fixture('EagerEndOfTurn', 1, transcript='hello'),
            fixture('EndOfTurn', 2, transcript='hello'),
        ])
        stream = make_accounted_flux(transport=socket, budget=StreamBudget(ledger),
            capability=capability, session=turn, generation=gen,
            current_generation=lambda: gen, api_key='fake')
        session = AccountedSpeculationSession(c, stream)
        await session.open()
        await session.send_audio(b'\0\0' * 1280)
        await session.read_events()
        if c._turn.eot_task:
            await asyncio.wait_for(c._turn.eot_task, 2)
        assert [x[0] for x in calls] == ['llm', 'tts']
        assert len(audio.handoffs) == 1 and len(c.history) == 1
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 1
        await session.stop()
    asyncio.run(scenario())


@pytest.mark.parametrize('action', ['stop', 'reset'])
def test_stop_or_reset_during_final_provider_does_not_wait_for_io(tmp_path, action):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        def block(_):
            started.set(); release.wait(2); return response()
        _, _, _, c, audio, llms, tts, session, turn, gen = await open_session(tmp_path, llm_fake=block)
        pending = asyncio.create_task(session.dispatch(ev(turn, gen, 1, Kind.END_OF_TURN, 'hello')))
        assert await asyncio.to_thread(started.wait, 1)
        try:
            await asyncio.wait_for(getattr(session, action)(), .5)
            release.set()
            await asyncio.wait_for(asyncio.gather(pending, return_exceptions=True), 1)
            assert not audio.handoffs and c.history == ()
            assert len(llms) == 1 and not tts
        finally:
            release.set()
    asyncio.run(scenario())
