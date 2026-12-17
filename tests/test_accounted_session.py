"""Deterministic stream/coordinator cancellation integration tests."""
import asyncio

import pytest

from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.accounted_session import AccountedSpeculationSession
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind as Kind
from santa.speculation.deepgram_flux import DeepgramFluxAdapter
from santa.speculation.fakes import FakeLLMClient, FakeTTSStream
from test_stream_budget import Socket, make as stream_make, reserve, record
from test_speculation_durable import make as coordinator_make


class BlockingSocket(Socket):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.gate = asyncio.Event()

    async def send_binary(self, data):
        self.started.set()
        await self.gate.wait()
        if not self.closed:
            self.sent.append(data)


def scenario_setup(tmp_path, stage):
    ledger, li, ti, coordinator, llm, audio = coordinator_make(tmp_path / 'llm', requests=2)
    if stage == 'llm':
        llm.gate = asyncio.Event()
    if stage == 'tts':
        coordinator._tts.gate = asyncio.Event()
    sl, allowance, budget = stream_make(tmp_path / 'stt')
    return ledger, li, ti, coordinator, llm, audio, sl, allowance, budget


@pytest.mark.parametrize('stage', ['llm', 'tts', 'ready'])
@pytest.mark.parametrize('failure', ['write', 'disconnect', 'backpressure', 'deadline'])
def test_stream_failure_cancels_speculation_without_playback(tmp_path, stage, failure):
    async def scenario():
        ledger, li, ti, coordinator, llm, audio, sl, allowance, budget = scenario_setup(tmp_path, stage)
        turn, gen = await coordinator.begin_turn()
        cap = reserve(budget, allowance, session=turn, generation=gen,
                      lifetime=500 if failure == 'deadline' else 5000)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session=turn, generation=gen, current_generation=lambda: gen, api_key='fake')
        session = AccountedSpeculationSession(coordinator, adapter)
        await session.open()
        await session.dispatch(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        if stage == 'llm': await llm.started.wait()
        elif stage == 'tts': await coordinator._tts.started.wait()
        else: assert await coordinator.wait_for_draft()
        if failure == 'deadline':
            await asyncio.wait_for(adapter.transport.terminal_event.wait(), 2)
            await asyncio.wait_for(session._monitor, 2)
        elif failure == 'disconnect':
            await session.read_events()
        else:
            if failure == 'write': sock.fail = True
            frame = b'\0\0' * (40000 if failure == 'backpressure' else 1280)
            with pytest.raises((OSError, BufferError)):
                await session.send_audio(frame)
        await asyncio.sleep(0)
        assert not audio.handoffs and coordinator.history == ()
        assert coordinator.state.status.value == 'failed'
        assert coordinator._turn.protection is None
        assert sl.status(allowance)['used_requests'] == 1
        assert sock.closed
    asyncio.run(scenario())


def test_authoritative_eot_wins_if_dispatched_before_later_stream_failure(tmp_path):
    async def scenario():
        _, _, _, c, _, audio, _, allowance, budget = scenario_setup(tmp_path, 'ready')
        turn, gen = await c.begin_turn()
        cap = reserve(budget, allowance, session=turn, generation=gen)
        adapter = make_accounted_flux(transport=Socket(), budget=budget, capability=cap,
            session=turn, generation=gen, current_generation=lambda: gen, api_key='fake')
        session = AccountedSpeculationSession(c, adapter)
        await session.open()
        await session.dispatch(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        assert await c.wait_for_draft()
        await session.dispatch(TranscriptEvent(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        await session.fail()
        assert len(audio.handoffs) == 1 and len(c.history) == 1
        await session.stop()
    asyncio.run(scenario())


def test_failure_before_eot_rejects_late_eot_and_provider_completion(tmp_path):
    async def scenario():
        _, _, _, c, llm, audio, _, allowance, budget = scenario_setup(tmp_path, 'llm')
        turn, gen = await c.begin_turn()
        cap = reserve(budget, allowance, session=turn, generation=gen)
        adapter = make_accounted_flux(transport=Socket(), budget=budget, capability=cap,
            session=turn, generation=gen, current_generation=lambda: gen, api_key='fake')
        session = AccountedSpeculationSession(c, adapter)
        await session.open()
        await session.dispatch(TranscriptEvent(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
        await asyncio.wait_for(llm.started.wait(), 1)
        await session.fail()
        llm.gate.set()
        await session.dispatch(TranscriptEvent(turn, gen, 2, Kind.END_OF_TURN, 'hello'))
        await asyncio.sleep(0)
        assert not audio.handoffs and c.history == ()
        assert c.state.status.value == 'failed'
        assert len(llm.calls) == 1
        await session.stop()
    asyncio.run(scenario())


@pytest.mark.parametrize('action', ['cancel', 'stop', 'reset', 'deadline'])
def test_blocked_write_cancellation_is_bounded_and_counted(tmp_path, action):
    async def scenario():
        _, _, _, coordinator, _, audio, sl, allowance, budget = scenario_setup(tmp_path, 'ready')
        turn, gen = await coordinator.begin_turn()
        cap = reserve(budget, allowance, session=turn, generation=gen,
                      lifetime=60 if action == 'deadline' else 5000)
        sock = BlockingSocket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session=turn, generation=gen, current_generation=lambda: gen, api_key='fake')
        session = AccountedSpeculationSession(coordinator, adapter)
        await session.open()
        task = asyncio.create_task(session.send_audio(b'\0\0' * 1280))
        await asyncio.wait_for(sock.started.wait(), 1)
        if action == 'cancel': task.cancel()
        elif action in ('stop', 'reset'): await asyncio.wait_for(getattr(session, action)(), 1)
        results = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 1)
        assert isinstance(results[0], BaseException)
        await asyncio.sleep(0)
        assert sock.closed and not sock.sent and not audio.handoffs
        assert record(sl, cap)[1:3] == (2560, 0)
        assert sl.status(allowance)['used_requests'] == 1
        with pytest.raises((RuntimeError, asyncio.CancelledError)):
            await session.send_audio(b'\0\0' * 1280)
        if action != 'reset': assert coordinator.history == ()
        await session.stop()
    asyncio.run(scenario())


def test_unaccounted_stream_is_rejected(tmp_path):
    _, _, _, coordinator, _, _, _, _, _ = scenario_setup(tmp_path, 'ready')
    with pytest.raises(TypeError, match='Accounted Flux'):
        AccountedSpeculationSession(coordinator, DeepgramFluxAdapter(Socket(), 'turn', 0, 'fake'))
