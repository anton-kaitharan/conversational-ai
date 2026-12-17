"""Offline Fish coordinator authorization and private audio tests."""
import asyncio
import io
import json
import threading
import wave
from dataclasses import replace
from unittest.mock import patch

import pytest

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.cloud_dashboard.mock_authorization import MockAuthorization, MockTransport
from santa.dialogue.groq import Config
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind as Kind
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.durable_budget import DurableMockBudget
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream
from santa.tts.fish_audio import VOICE_ID, MODEL_ID, serialize_tts_request
from test_coordinator_groq_authorization import response


def wav(pcm=b'\x01\x00' * 80):
    out = io.BytesIO()
    with wave.open(out, 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(44100); f.writeframes(pcm)
    return out.getvalue()


def setup(tmp_path, fish, *, streaming=False, tts_requests=3):
    ledger = BudgetLedger(tmp_path / 'budget.sqlite')
    li = ledger.authorize(scope='mock', provider='llm', requests=3, input_units=50000,
                          output_units=384, confirmed=True)
    ti = ledger.authorize(scope='mock', provider='tts', requests=tts_requests, input_units=10000,
                          output_units=40000, confirmed=True)
    budget = DurableMockBudget(ledger, li, ti, final_llm_bytes=10000, final_llm_tokens=128,
                               final_tts_chars=1000, final_tts_bytes=4000)
    audio = FakeAudioTransport()
    c = SpeculationCoordinator(llm=FakeLLMClient(), tts=FakeTTSStream(), audio=audio,
        budget=budget, validate_response=lambda text: text.strip(), max_transcript_chars=100,
        max_response_chars=100, groq_config=Config('synthetic-key', max_completion_tokens=128),
        groq_fake_transport=lambda request: response(), fish_fake_transport=fish,
        fish_streaming=streaming)
    return ledger, li, ti, c, audio


@pytest.mark.parametrize('streaming', [False, True])
def test_authorized_fish_exact_body_and_private_audio(tmp_path, streaming):
    async def scenario():
        calls = []
        output = (b'\x01', b'\x00' * 159) if streaming else wav()
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: (calls.append(req), output)[1], streaming=streaming)
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft() and len(calls) == 1 and not audio.handoffs
        request = calls[0]
        text = json.loads(request.payload)['text']
        assert request.model == MODEL_ID and request.classification == 'speculative'
        assert request.payload == serialize_tts_request(text, VOICE_ID, streaming=streaming)
        assert ledger.status(ti)['used_input'] == len(text)
        assert ledger.status(ti)['used_output'] == len(text.encode('utf-8'))
        await c.handle_event(TranscriptEvent(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        assert len(audio.handoffs) == 1 and len(calls) == 1
    asyncio.run(scenario())


def test_mutation_and_replay_are_rejected(tmp_path):
    async def scenario():
        calls, captured = [], []
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: (calls.append(req), wav())[1])
        turn, gen = await c.begin_turn()
        original_bind, original_submit = MockAuthorization.bind, MockTransport.submit
        def bind(auth, reservation, request):
            cap = original_bind(auth, reservation, request)
            if request.provider == 'tts': captured.append((auth, cap, request))
            return cap
        def mutate(transport, cap, request):
            if request.provider == 'tts':
                request = replace(request, payload=request.payload + b' ')
            return original_submit(transport, cap, request)
        with patch.object(MockAuthorization, 'bind', bind), patch.object(MockTransport, 'submit', mutate):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        assert not calls and not audio.handoffs and ledger.status(ti)['used_requests'] == 1
        with pytest.raises(BudgetError): captured[0][0].claim(captured[0][1], captured[0][2])
    asyncio.run(scenario())


def test_successful_fish_capability_cannot_be_replayed(tmp_path):
    async def scenario():
        captured = []
        _, _, _, c, _ = setup(tmp_path, lambda req: wav())
        turn, gen = await c.begin_turn()
        original = MockAuthorization.bind
        def remember(auth, reservation, request):
            cap = original(auth, reservation, request)
            if request.provider == 'tts': captured.append((auth, cap, request))
            return cap
        with patch.object(MockAuthorization, 'bind', remember):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert await c.wait_for_draft()
        with pytest.raises(BudgetError): captured[0][0].claim(captured[0][1], captured[0][2])
    asyncio.run(scenario())


def test_cancel_before_claim_and_stale_generation_do_not_submit(tmp_path):
    async def scenario():
        calls = []
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: calls.append(req))
        turn, gen = await c.begin_turn()
        original = MockAuthorization.bind
        def bind_and_cancel(auth, reservation, request):
            cap = original(auth, reservation, request)
            if request.provider == 'tts': c._turn.draft.token.cancel('test')
            return cap
        with patch.object(MockAuthorization, 'bind', bind_and_cancel):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        assert not calls and not audio.handoffs and ledger.status(ti)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute("SELECT state FROM mock_request_bindings b JOIN reservations r ON r.id=b.reservation_id WHERE r.allowance_id=?", (ti,)).fetchone() == ('invalidated',)
        await c.reset()
        await c.handle_event(TranscriptEvent(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        assert not calls and c.history == ()
    asyncio.run(scenario())


def test_generation_change_before_fish_claim_rejects_submission(tmp_path):
    async def scenario():
        calls = []
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: calls.append(req))
        turn, gen = await c.begin_turn()
        original = MockTransport.submit
        def stale(transport, capability, request):
            if request.provider == 'tts':
                c._generation += 1
            return original(transport, capability, request)
        with patch.object(MockTransport, 'submit', stale):
            await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
            assert not await c.wait_for_draft()
        assert not calls and not audio.handoffs and ledger.status(ti)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute("SELECT state FROM mock_request_bindings b JOIN reservations r ON r.id=b.reservation_id WHERE r.allowance_id=?", (ti,)).fetchone() == ('invalidated',)
    asyncio.run(scenario())


@pytest.mark.parametrize('action', ['stop', 'reset', 'resumed', 'stream_failure'])
def test_cancel_after_claim_discards_late_audio(tmp_path, action):
    async def scenario():
        started, release = threading.Event(), threading.Event()
        def fake(_req):
            started.set(); release.wait(2); return wav()
        ledger, _, ti, c, audio = setup(tmp_path, fake)
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await asyncio.to_thread(started.wait, 1)
        if action in ('stop', 'reset'):
            await getattr(c, action)()
        elif action == 'resumed':
            await c.handle_event(TranscriptEvent(turn, gen, 2, Kind.TURN_RESUMED))
        else:
            await c.handle_event(TranscriptEvent(turn, gen, 2, Kind.CLOSED))
        release.set()
        await asyncio.sleep(.05)
        assert not audio.handoffs and c.history == ()
        assert ledger.status(ti)['used_requests'] == 1
        with ledger._open() as db:
            assert db.execute("SELECT state FROM mock_request_bindings b JOIN reservations r ON r.id=b.reservation_id WHERE r.allowance_id=?", (ti,)).fetchone() == ('claimed',)
    asyncio.run(scenario())


def test_utf8_accounting_and_authoritative_final_fallback(tmp_path):
    async def scenario():
        calls = []
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: (calls.append(req), wav())[1], tts_requests=1)
        def unicode_response(_request):
            events = [{'choices': [{'delta': {'content': 'Hello, friend! I love café snow.'}}]},
                      {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}]
            return io.BytesIO(b''.join(b'data: ' + json.dumps(x).encode() + b'\n\n'
                                      for x in events) + b'data: [DONE]\n\n')
        c._groq_fake = unicode_response
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.END_OF_TURN, 'hello'))
        assert len(calls) == 1 and calls[0].classification == 'final'
        text = json.loads(calls[0].payload)['text']
        assert ledger.status(ti)['used_input'] == len(text)
        assert ledger.status(ti)['used_output'] == len(text.encode('utf-8')) > len(text)
        assert len(audio.handoffs) == 1 and len(c.history) == 1
    asyncio.run(scenario())


def test_exhaustion_and_safety_rejection_prevent_fish_submission(tmp_path):
    async def scenario():
        calls = []
        ledger, _, ti, c, audio = setup(tmp_path, lambda req: calls.append(req), tts_requests=1)
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert not await c.wait_for_draft()
        assert not calls and ledger.status(ti)['used_requests'] == 0 and not audio.handoffs
        await c.stop()
    asyncio.run(scenario())


def test_safety_validator_rejection_prevents_fish_reservation(tmp_path):
    async def scenario():
        calls = []
        ledger, _, ti, c, _ = setup(tmp_path, lambda req: calls.append(req))
        c._validate_response = lambda text: None
        turn, gen = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert not await c.wait_for_draft()
        assert not calls and ledger.status(ti)['used_requests'] == 0
    asyncio.run(scenario())
