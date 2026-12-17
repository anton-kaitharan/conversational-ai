"""Exact Groq mock requests through the isolated coordinator and SQLite."""
import asyncio
import io
import json
import threading
from unittest.mock import patch

from santa.cloud_dashboard.budget import BudgetLedger
from santa.cloud_dashboard.mock_authorization import MockAuthorization
from santa.dialogue.groq import Config
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind as Kind
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.durable_budget import DurableMockBudget
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream
from santa.speculation.fakes import FakeBudgetAdapter
import pytest


def response():
    events = [
        {'choices': [{'delta': {'content': 'Hello, friend! Snow makes me smile.'}}]},
        {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
         'usage': {'prompt_tokens': 10, 'completion_tokens': 5}},
    ]
    return io.BytesIO(b''.join(b'data: ' + json.dumps(x).encode() + b'\n\n' for x in events)
                      + b'data: [DONE]\n\n')


def setup(tmp_path, fake):
    ledger = BudgetLedger(tmp_path / 'budget.sqlite')
    li = ledger.authorize(scope='mock', provider='llm', requests=3, input_units=50000,
                          output_units=384, confirmed=True)
    ti = ledger.authorize(scope='mock', provider='tts', requests=3, input_units=10000,
                          output_units=40000, confirmed=True)
    budget = DurableMockBudget(ledger, li, ti, final_llm_bytes=10000, final_llm_tokens=128,
                               final_tts_chars=1000, final_tts_bytes=4000)
    audio = FakeAudioTransport()
    c = SpeculationCoordinator(llm=FakeLLMClient(), tts=FakeTTSStream(), audio=audio,
        budget=budget, validate_response=lambda text: text.strip(), max_transcript_chars=100,
        max_response_chars=100, groq_config=Config('synthetic-key', max_completion_tokens=128),
        groq_fake_transport=fake)
    return ledger, li, c, audio


def run(coro): return asyncio.run(coro)


def test_groq_mode_requires_durable_budget_and_explicit_fake():
    kwargs = dict(llm=FakeLLMClient(), tts=FakeTTSStream(), audio=FakeAudioTransport(),
                  budget=FakeBudgetAdapter(), validate_response=lambda text: text,
                  groq_config=Config('synthetic-key'), groq_fake_transport=lambda req: response())
    with pytest.raises(ValueError, match='durable mock budget'):
        SpeculationCoordinator(**kwargs)


def test_speculative_groq_is_bound_claimed_and_exactly_accounted(tmp_path):
    async def scenario():
        calls = []
        ledger, allowance, c, audio = setup(tmp_path, lambda req: (calls.append(req), response())[1])
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'Hello Olaf'))
        assert await c.wait_for_draft()
        assert len(calls) == 1 and not audio.handoffs
        req = calls[0]
        assert req.turn == turn and req.generation == gen and req.classification == 'speculative'
        assert ledger.status(allowance)['used_input'] == len(req.payload)
        assert ledger.status(allowance)['used_output'] == 128
        with ledger._open() as db:
            assert db.execute('SELECT state FROM mock_request_bindings').fetchone() == ('claimed',)
        await c.handle_event(TranscriptEvent(turn, gen, 2, Kind.END_OF_TURN, 'Hello Olaf'))
        assert len(calls) == 1 and len(audio.handoffs) == 1
    run(scenario())


def test_cancellation_before_claim_invalidates_and_never_invokes_fake(tmp_path):
    async def scenario():
        calls = []
        ledger, allowance, c, audio = setup(tmp_path, lambda req: calls.append(req))
        turn, gen = await c.begin_turn()
        original = MockAuthorization.bind
        def bind_and_cancel(auth, reservation, request):
            capability = original(auth, reservation, request)
            c._turn.draft.token.cancel('test_cancel')
            return capability
        with patch.object(MockAuthorization, 'bind', bind_and_cancel):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        assert not calls and not audio.handoffs
        assert ledger.status(allowance)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute('SELECT state FROM mock_request_bindings').fetchone() == ('invalidated',)
    run(scenario())


def test_stop_after_claim_discards_late_response(tmp_path):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        def fake(_request):
            started.set()
            release.wait(2)
            return response()
        ledger, allowance, c, audio = setup(tmp_path, fake)
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await asyncio.to_thread(started.wait, 1)
        await c.stop()
        release.set()
        await asyncio.sleep(.05)
        assert not audio.handoffs and c.history == ()
        assert ledger.status(allowance)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute('SELECT state FROM mock_request_bindings').fetchone() == ('claimed',)
    run(scenario())


def test_mutated_reconstructed_payload_never_reaches_fake(tmp_path):
    async def scenario():
        calls = []
        ledger, allowance, c, _ = setup(tmp_path, lambda req: calls.append(req))
        turn, gen = await c.begin_turn()
        from santa.dialogue import groq
        real = groq.prepare_request
        count = [0]
        def mutate(config, messages):
            count[0] += 1
            body, size, tokens = real(config, messages)
            if count[0] == 2:  # provider's reconstruction following preauthorization
                body += b' '
            return body, size, tokens
        with patch.object(groq, 'prepare_request', mutate):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        assert not calls and ledger.status(allowance)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute('SELECT state FROM mock_request_bindings').fetchone() == ('invalidated',)
    run(scenario())


def test_unsafe_groq_response_is_not_passed_to_fish_fixture(tmp_path):
    async def scenario():
        def unsafe(_request):
            events = [
                {'choices': [{'delta': {'content': 'Tell me your home address.'}}]},
                {'choices': [{'delta': {}, 'finish_reason': 'stop'}]},
            ]
            return io.BytesIO(b''.join(b'data: ' + json.dumps(x).encode() + b'\n\n'
                                      for x in events) + b'data: [DONE]\n\n')
        ledger, allowance, c, audio = setup(tmp_path, unsafe)
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert not await c.wait_for_draft()
        assert not c._tts.calls and not audio.handoffs
        assert ledger.status(allowance)['used_requests'] == 1
    run(scenario())
