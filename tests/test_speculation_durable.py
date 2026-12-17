"""Offline coordinator integration using disposable durable allowances."""
import asyncio

import pytest

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.speculation.contracts import BudgetExhausted, TranscriptEvent, TranscriptEventKind as K
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.durable_budget import DurableMockBudget
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream


def make(tmp_path, requests=2, *, llm_fail=False):
    ledger = BudgetLedger(tmp_path / 'test.sqlite')
    llm_id = ledger.authorize(scope='mock', provider='llm', requests=requests, input_units=20000,
                              output_units=256 * requests, confirmed=True)
    tts_id = ledger.authorize(scope='mock', provider='tts', requests=requests, input_units=20000,
                              output_units=40000, confirmed=True)
    budget = DurableMockBudget(ledger, llm_id, tts_id, final_llm_bytes=8000,
                               final_llm_tokens=128, final_tts_chars=8192,
                               final_tts_bytes=32768)
    llm = FakeLLMClient(response='A safe reply.', fail=llm_fail)
    tts, audio = FakeTTSStream(), FakeAudioTransport()
    coordinator = SpeculationCoordinator(llm=llm, tts=tts, audio=audio, budget=budget,
                                         validate_response=lambda text: text.strip(),
                                         max_transcript_chars=100, max_response_chars=100)
    return ledger, llm_id, tts_id, coordinator, llm, audio


def run(coro):
    return asyncio.run(coro)


def event(turn, generation, seq, kind, text=None):
    return TranscriptEvent(turn, generation, seq, kind, text)


def test_hit_releases_hold_without_extra_charge(tmp_path):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, K.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft()
        assert not audio.handoffs
        await c.handle_event(event(turn, gen, 2, K.END_OF_TURN, 'hello'))
        assert len(audio.handoffs) == 1 and len(c.history) == 1
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 1
        assert c._turn.protection is None
    run(scenario())


def test_insufficient_speculation_preserves_final_fallback(tmp_path):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path, requests=1)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, K.EAGER_END_OF_TURN, 'hello'))
        assert not await c.wait_for_draft()
        assert not llm.calls and not audio.handoffs
        await c.handle_event(event(turn, gen, 2, K.END_OF_TURN, 'hello there'))
        assert len(llm.calls) == 1 and len(audio.handoffs) == 1
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 1
    run(scenario())


@pytest.mark.parametrize('action', ['stop', 'reset', 'error'])
def test_cleanup_releases_holds_and_keeps_consumed_requests(tmp_path, action):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, K.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft()
        if action == 'error':
            await c.handle_event(event(turn, gen, 2, K.CLOSED))
        else:
            await getattr(c, action)()
        assert not audio.handoffs
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 1
        # Released final slots can be held again after cleanup.
        new = ledger.protect_final(scope='mock', generation=99, turn_id='new',
                                   llm=(li, 8000, 128), tts=(ti, 8192, 32768))
        assert ledger.release_final(new, generation=99, turn_id='new') == 2
        assert ledger.release_final(new, generation=99, turn_id='new') == 0
    run(scenario())


def test_insufficient_final_capacity_prevents_turn(tmp_path):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path, requests=1)
        ledger.reserve(li, scope='mock', provider='llm', input_units=1, output_units=1)
        with pytest.raises(BudgetExhausted):
            await c.begin_turn()
        assert not llm.calls and not audio.handoffs
    run(scenario())


def test_resumed_turn_keeps_hold_for_final(tmp_path):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, K.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft()
        hold = c._turn.protection
        await c.handle_event(event(turn, gen, 2, K.TURN_RESUMED))
        assert c._turn.protection == hold and not audio.handoffs
        await c.handle_event(event(turn, gen, 3, K.END_OF_TURN, 'hello friend'))
        assert len(audio.handoffs) == 1
        assert ledger.status(li)['used_requests'] == ledger.status(ti)['used_requests'] == 2
    run(scenario())


def test_provider_failure_does_not_refund_and_releases_remaining_hold(tmp_path):
    async def scenario():
        ledger, li, ti, c, llm, audio = make(tmp_path, requests=1, llm_fail=True)
        turn, gen = await c.begin_turn()
        await c.handle_event(event(turn, gen, 1, K.END_OF_TURN, 'hello'))
        assert ledger.status(li)['used_requests'] == 1
        assert ledger.status(ti)['used_requests'] == 0
        assert c._turn.protection is None and not audio.handoffs
    run(scenario())


def test_restart_keeps_active_hold_and_rejects_stale_cleanup(tmp_path):
    async def scenario():
        ledger, li, ti, c, _, _ = make(tmp_path, requests=1)
        turn, gen = await c.begin_turn()
        protection = c._turn.protection
        restarted = BudgetLedger(ledger.path)
        with pytest.raises(BudgetError):
            restarted.release_final(protection, generation=gen + 1, turn_id=turn)
        with pytest.raises(BudgetError):
            restarted.reserve(li, scope='mock', provider='llm', input_units=1, output_units=1)
        await c.stop()
        assert restarted.release_final(protection, generation=gen, turn_id=turn) == 0
    run(scenario())


def test_concurrent_sessions_cannot_share_final_capacity(tmp_path):
    async def scenario():
        ledger, li, ti, first, _, _ = make(tmp_path, requests=1)
        second_budget = DurableMockBudget(ledger, li, ti, final_llm_bytes=8000,
            final_llm_tokens=128, final_tts_chars=8192, final_tts_bytes=32768)
        second = SpeculationCoordinator(llm=FakeLLMClient(), tts=FakeTTSStream(),
            audio=FakeAudioTransport(), budget=second_budget, validate_response=lambda t: t,
            max_transcript_chars=100, max_response_chars=100)
        await first.begin_turn()
        with pytest.raises(BudgetExhausted):
            await second.begin_turn()
        await first.stop()
        await second.begin_turn()
        await second.stop()
    run(scenario())
