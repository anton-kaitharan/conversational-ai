"""Local-only tests of the concrete websockets transport and authorization gate."""
import asyncio
import json
import time
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from websockets.asyncio.server import serve

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.cloud_dashboard.live_budget import LiveLimits
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.accounted_flux import _AccountedTransport
from santa.speculation.accounted_session import AccountedSpeculationSession
from santa.speculation.contracts import CancellationToken, TranscriptEventKind
from santa.speculation.deepgram_flux import FLUX_ENDPOINT, FluxConfig
from santa.speculation.stream_budget import LiveStreamBudget, StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport


def reserve(tmp_path, destination, *, requests=1, lifetime=3000, max_bytes=32000,
            operation_timeout=.5):
    ledger = BudgetLedger(tmp_path / 'websocket.sqlite3', timeout_seconds=.1)
    allowance = ledger.authorize(scope='mock', provider='stt', requests=requests,
        input_units=10000 * requests, output_units=10000 * requests, confirmed=True)
    budget = StreamBudget(ledger)
    config = FluxConfig(endpoint=destination)
    cap = budget.reserve(allowance, session='synthetic-turn', generation=3,
        max_audio_ms=1000, max_bytes=max_bytes, max_lifetime_ms=lifetime,
        destination=config.websocket_url(), model=config.model)
    adapter = make_accounted_flux(transport=DeepgramWebSocketTransport(operation_timeout=operation_timeout,
        close_timeout=.5), budget=budget, capability=cap, session='synthetic-turn', generation=3,
        current_generation=lambda: 3, api_key='dummy-loopback-key', config=config)
    return ledger, allowance, budget, cap, adapter


def stream_row(ledger, cap):
    with ledger._open() as db:
        return db.execute('SELECT status,accepted_bytes,handed_bytes,elapsed_ms,reason '
                          'FROM streaming_sessions WHERE reservation_id=?', (cap.reservation_id,)).fetchone()


def test_real_websocket_loopback_auth_pcm_and_flux_events(tmp_path):
    async def scenario():
        received = {}
        accepted = asyncio.Event()

        async def handler(socket):
            received['authorization'] = socket.request.headers.get('Authorization')
            received['user_agent'] = socket.request.headers.get('User-Agent')
            received['audio'] = await socket.recv()
            received['control'] = await socket.recv()
            accepted.set()
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            for sequence, event, transcript in (
                (1, 'StartOfTurn', 'Hello Olaf'),
                (2, 'EagerEndOfTurn', 'Hello Olaf'),
                (3, 'EndOfTurn', 'Hello Olaf'),
            ):
                await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                    'turn_index': 0, 'event': event, 'transcript': transcript}))
            received['close'] = await socket.recv()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            endpoint = f'ws://127.0.0.1:{port}/v2/listen'
            ledger, allowance, _budget, cap, adapter = reserve(tmp_path, endpoint)
            token = CancellationToken()
            await adapter.open(token)
            await adapter.send_audio(b'\0\0' * 1280, token)
            await adapter.end_audio(token)
            events = [event async for event in adapter.events()]
            await asyncio.wait_for(accepted.wait(), .5)
            await adapter.close()
            assert [event.kind for event in events] == [
                TranscriptEventKind.CONNECTED,
                TranscriptEventKind.SPEECH_STARTED,
                TranscriptEventKind.EAGER_END_OF_TURN,
                TranscriptEventKind.END_OF_TURN,
            ]
            assert received == {
                'authorization': 'Token dummy-loopback-key',
                'user_agent': 'ConversationalOlaf/1.0',
                'audio': b'\0\0' * 1280,
                'control': '{"type": "ForceEndTurn"}',
                'close': '{"type": "CloseStream"}',
            }
            assert stream_row(ledger, cap)[:3] == ('closed', 2560, 2560)
            assert ledger.status(allowance)['used_requests'] == 1
            with pytest.raises(BudgetError):
                _budget.claim(cap, session='synthetic-turn', generation=3,
                    destination=adapter.config.websocket_url(), model='flux-general-en')
    asyncio.run(scenario())


def test_loopback_capability_cannot_be_retargeted_to_deepgram(tmp_path):
    async def scenario():
        endpoint = 'ws://127.0.0.1:19001/v2/listen'
        ledger, _allowance, budget, cap, _adapter = reserve(tmp_path, endpoint)
        remote_url = FluxConfig().websocket_url()
        with pytest.raises(BudgetError):
            budget.claim_transport(cap, session='synthetic-turn', generation=3,
                destination=remote_url, model='flux-general-en')
        with pytest.raises(BudgetError):
            budget.reserve(_allowance, session='new', generation=3,
                max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=3000,
                destination='ws://localhost:19001/v2/listen?model=flux-general-en&encoding=linear16&sample_rate=16000&keyterm=Olaf',
                model='flux-general-en')
    asyncio.run(scenario())


def test_live_transport_budget_requires_enabled_existing_live_scope(tmp_path):
    ledger = BudgetLedger(tmp_path / 'disabled-live.sqlite3')
    ids = {provider: ledger.authorize(scope='mock', provider=provider, requests=1,
        input_units=1000, output_units=1000, confirmed=True)
        for provider in ('stt', 'llm', 'tts')}
    with pytest.raises(BudgetError, match='missing or mismatched'):
        LiveLimits(ledger, ids, remote_enabled=False)
    limits = object.__new__(LiveLimits)
    limits.remote_enabled = True
    limits.ledger = ledger
    limits.allowances = {'stt': ids['stt']}
    with pytest.raises(BudgetError, match='explicitly enabled'):
        # The LiveLimits type alone is insufficient; its STT ID must be an
        # existing live-scope allowance. This disposable DB contains mock only.
        limits.remote_enabled = False
        LiveStreamBudget(limits)
    limits.remote_enabled = True
    with pytest.raises(BudgetError, match='existing live-scope'):
        LiveStreamBudget(limits)


def test_mock_scope_is_rejected_before_remote_websocket_connect(tmp_path):
    async def scenario():
        ledger, _allowance, budget, cap, _adapter = reserve(tmp_path, FLUX_ENDPOINT)
        url = FluxConfig().websocket_url()
        *_, permit = budget.claim_transport(cap, session='synthetic-turn', generation=3,
            destination=url, model='flux-general-en')
        client = DeepgramWebSocketTransport()
        with patch('santa.speculation.websocket_transport._NoRedirectConnect') as connect:
            with pytest.raises(BudgetError, match='destination'):
                await client.connect_authorized(url, {'Authorization': 'Token dummy'}, permit)
            connect.assert_not_called()
        with pytest.raises(BudgetError):
            await client.connect(url, {'Authorization': 'Token dummy'})
        with ledger._open() as db:
            assert db.execute('SELECT status FROM streaming_sessions').fetchone() == ('connecting',)
    asyncio.run(scenario())


def test_live_accounted_transport_rejects_injected_unbound_transport():
    class LiveBudgetStub:
        scope = 'live'

        def claim_transport(self, *_args, **_kwargs):
            return 1000, 32000, 1000, object()

        def update(self, *_args, **_kwargs):
            return None

    class UnboundTransport:
        def __init__(self):
            self.connect_calls = 0

        async def connect(self, *_args, **_kwargs):
            self.connect_calls += 1

        async def close(self):
            return None

    async def scenario():
        network = UnboundTransport()
        wrapped = _AccountedTransport(network, LiveBudgetStub(),
                                      SimpleNamespace(reservation_id='synthetic'), 'turn', 1,
                                      lambda: 1, time.monotonic)
        with pytest.raises(BudgetError, match='concrete authorized'):
            await wrapped.connect(FluxConfig().websocket_url(),
                                  {'Authorization': 'Token dummy'})
        assert network.connect_calls == 0
    asyncio.run(scenario())


def test_cancel_blocked_loopback_receive_closes_and_accounts(tmp_path):
    async def scenario():
        accepted = asyncio.Event()

        async def handler(socket):
            accepted.set()
            await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen')
            await adapter.open(CancellationToken())
            waiting = asyncio.create_task(anext(adapter.events()))
            await asyncio.wait_for(accepted.wait(), .5)
            started = time.monotonic()
            await asyncio.wait_for(adapter.cancel(), .5)
            elapsed = time.monotonic() - started
            await asyncio.gather(waiting, return_exceptions=True)
            assert elapsed < .5
            assert stream_row(ledger, cap)[0] == 'cancelled'
    asyncio.run(scenario())


def test_loopback_handshake_timeout_is_bounded_and_recorded(tmp_path):
    async def scenario():
        accepted = asyncio.Event()

        async def stalled_handshake(reader, writer):
            accepted.set()
            try:
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(stalled_handshake, '127.0.0.1', 0)
        try:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen', lifetime=2000)
            started = time.monotonic()
            with pytest.raises(RuntimeError, match='connection failed'):
                await adapter.open(CancellationToken())
            await asyncio.wait_for(accepted.wait(), .5)
            assert time.monotonic() - started < 1
            assert stream_row(ledger, cap)[0] == 'failed'
        finally:
            server.close()
            await server.wait_closed()
    asyncio.run(scenario())


def test_duplicate_authorized_connect_is_rejected(tmp_path):
    async def scenario():
        async def handler(socket):
            await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            _ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen')
            await adapter.open(CancellationToken())
            transport = adapter.transport.transport
            permit = adapter.transport.permit
            # The claim has already consumed the capability; adapter/transport
            # cannot open a second connection with that authorization.
            await adapter.close()
            with pytest.raises(BudgetError):
                await transport.connect_authorized(adapter.config.websocket_url(),
                    {'Authorization': 'Token dummy-loopback-key'}, permit)
            assert transport._closed
    asyncio.run(scenario())


def test_cancel_during_stalled_loopback_audio_send_is_bounded(tmp_path):
    async def scenario():
        accepted = asyncio.Event()

        async def handler(socket):
            accepted.set()
            await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen')
            await adapter.open(CancellationToken())
            await asyncio.wait_for(accepted.wait(), .5)
            transport = adapter.transport.transport
            entered = asyncio.Event()

            async def blocked_send(_data):
                entered.set()
                await asyncio.Future()

            transport._connection.send = blocked_send
            pending = asyncio.create_task(adapter.send_audio(b'\0\0' * 1280, CancellationToken()))
            await asyncio.wait_for(entered.wait(), .5)
            started = time.monotonic()
            await asyncio.wait_for(adapter.cancel(), .5)
            await asyncio.gather(pending, return_exceptions=True)
            assert time.monotonic() - started < .5
            assert stream_row(ledger, cap)[0] == 'cancelled'
    asyncio.run(scenario())


def test_cancel_during_loopback_handshake_cleans_up(tmp_path):
    async def scenario():
        accepted = asyncio.Event()
        peer_closed = asyncio.Event()

        async def stalled_handshake(reader, writer):
            accepted.set()
            await reader.read()
            peer_closed.set()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(stalled_handshake, '127.0.0.1', 0)
        try:
            port = server.sockets[0].getsockname()[1]
            _ledger, _allowance, _budget, _cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen', lifetime=2500)
            task = asyncio.create_task(adapter.open(CancellationToken()))
            await asyncio.wait_for(accepted.wait(), .5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, .5)
            await asyncio.wait_for(peer_closed.wait(), .5)
        finally:
            server.close()
            await server.wait_closed()
    asyncio.run(scenario())


def test_receive_operation_timeout_is_distinct_from_stream_lifetime(tmp_path):
    async def scenario():
        async def handler(socket):
            await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen', lifetime=2000, operation_timeout=.05)
            await adapter.open(CancellationToken())
            events = [event async for event in adapter.events()]
            assert len(events) == 1 and events[0].kind is TranscriptEventKind.ERROR
            row = stream_row(ledger, cap)
            assert row[0] == 'failed' and row[-1] == 'read_timeout'
    asyncio.run(scenario())


def test_unexpected_loopback_close_is_reported_and_accounted(tmp_path):
    async def scenario():
        async def handler(socket):
            assert isinstance(await socket.recv(), bytes)
            await socket.close(code=1011, reason='synthetic fixture failure')

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen')
            await adapter.open(CancellationToken())
            await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
            events = [event async for event in adapter.events()]
            assert len(events) == 1 and events[0].kind is TranscriptEventKind.CLOSED
            assert stream_row(ledger, cap)[0] == 'failed'
            assert stream_row(ledger, cap)[-1] == 'disconnect'
    asyncio.run(scenario())


def test_write_operation_timeout_counts_attempt_but_not_handoff(tmp_path):
    async def scenario():
        async def handler(socket):
            await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            ledger, _allowance, _budget, cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{port}/v2/listen', lifetime=2000, operation_timeout=.05)
            await adapter.open(CancellationToken())
            connection = adapter.transport.transport._connection

            async def stalled_send(_data):
                await asyncio.Future()

            connection.send = stalled_send
            with pytest.raises(TimeoutError):
                await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
            row = stream_row(ledger, cap)
            assert row[0] == 'failed' and row[1:3] == (2560, 0)
            assert row[-1] == 'write_timeout'
    asyncio.run(scenario())


def test_websocket_redirect_is_rejected_without_following_location(tmp_path):
    async def scenario():
        target_accepted = asyncio.Event()
        target = await asyncio.start_server(
            lambda _reader, writer: (target_accepted.set(), writer.close()),
            '127.0.0.1', 0)
        target_port = target.sockets[0].getsockname()[1]

        async def redirect(reader, writer):
            await reader.readuntil(b'\r\n\r\n')
            writer.write((f'HTTP/1.1 302 Found\r\nLocation: ws://127.0.0.1:{target_port}'
                '/v2/listen?model=flux-general-en&encoding=linear16&sample_rate=16000&keyterm=Olaf\r\n'
                'Content-Length: 0\r\nConnection: close\r\n\r\n').encode())
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        source = await asyncio.start_server(redirect, '127.0.0.1', 0)
        try:
            source_port = source.sockets[0].getsockname()[1]
            _ledger, _allowance, _budget, _cap, adapter = reserve(tmp_path,
                f'ws://127.0.0.1:{source_port}/v2/listen')
            with pytest.raises(RuntimeError, match='connection failed'):
                await adapter.open(CancellationToken())
            assert not target_accepted.is_set()
        finally:
            source.close(); target.close()
            await source.wait_closed(); await target.wait_closed()
    asyncio.run(scenario())


def test_concrete_flux_socket_runs_fake_groq_fish_pipeline(tmp_path):
    async def scenario():
        from test_coordinator_fish_authorization import setup, wav
        from test_coordinator_groq_authorization import response
        ready_for_final = threading.Event()
        llm_started = threading.Event()
        submissions = []

        async def handler(socket):
            assert socket.request.headers.get('Authorization') == 'Token dummy-loopback-key'
            assert isinstance(await socket.recv(), bytes)
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            sequence = 1
            for kind, transcript in (('EagerEndOfTurn', 'hello'), ('EndOfTurn', 'hello')):
                await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                    'turn_index': 0, 'event': kind, 'transcript': transcript}))
                sequence += 1
                if kind == 'EagerEndOfTurn':
                    assert await asyncio.to_thread(ready_for_final.wait, 1)
            assert await socket.recv() == '{"type": "CloseStream"}'

        ledger, llm_id, tts_id, coordinator, audio = setup(tmp_path,
            lambda req: (submissions.append(req), wav())[1])
        coordinator._groq_fake = lambda req: (llm_started.set(), submissions.append(req), response())[2]
        turn, generation = await coordinator.begin_turn()
        stt_id = ledger.authorize(scope='mock', provider='stt', requests=1,
            input_units=1000, output_units=5000, confirmed=True)

        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            config = FluxConfig(endpoint=f'ws://127.0.0.1:{port}/v2/listen')
            budget = StreamBudget(ledger)
            capability = budget.reserve(stt_id, session=turn, generation=generation,
                max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
                destination=config.websocket_url(), model=config.model)
            stream = make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
                capability=capability, session=turn, generation=generation,
                current_generation=lambda: generation, api_key='dummy-loopback-key', config=config)
            session = AccountedSpeculationSession(coordinator, stream)
            await session.open()
            reader = asyncio.create_task(session.read_events())
            await session.send_audio(b'\0\0' * 1280)
            assert await asyncio.to_thread(llm_started.wait, 1)
            assert await coordinator.wait_for_draft()
            assert not audio.handoffs and coordinator.history == ()
            ready_for_final.set()
            await asyncio.wait_for(reader, 2)
            assert session.dispatch_metrics['events'] >= 3
            assert session.dispatch_metrics['total_delay_ns'] > 0
            assert len(submissions) == 2
            assert len(audio.handoffs) == len(coordinator.history) == 1
            assert coordinator.history[0].user_text == 'hello'
            assert ledger.status(llm_id)['used_requests'] == 1
            assert ledger.status(tts_id)['used_requests'] == 1
            assert stream_row(ledger, capability)[1:3] == (2560, 2560)
            await session.stop()
    asyncio.run(scenario())
