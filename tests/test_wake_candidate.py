"""Accounted loopback wake candidates, with no response-provider objects."""
import asyncio
import json

import pytest
from websockets.asyncio.server import serve

from santa.cloud_dashboard.budget import BudgetLedger, BudgetError
from santa.cloud_dashboard.transcript_wake import AuthoritativeWakeGate
from santa.cloud_dashboard.wake_candidate import transcribe_wake_candidate
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport


@pytest.mark.parametrize(('eager', 'final', 'expected', 'question'), [
    ('Hi Olaf', 'Hi Olaf', True, ''),
    ('Hi Olaf', 'Hey Olaf, tell me a story?', True, 'tell me a story?'),
    ('Hi Olaf', 'I like snow', False, ''),
    ('Hi Olaf', 'high Olaf', False, ''),
])
def test_accounted_wake_requires_final(tmp_path, eager, final, expected, question):
    async def scenario():
        received = []
        async def handler(socket):
            received.append(socket.request.path)
            received.append(len(await socket.recv()))
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            for sequence, kind, text in [(1, 'EagerEndOfTurn', eager),
                                         (2, 'TurnResumed', ''), (3, 'EndOfTurn', final)]:
                await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                    'turn_index': 0, 'event': kind, 'transcript': text}))
            await socket.wait_closed()
        async with serve(handler, '127.0.0.1', 0, compression=None) as server:
            config = FluxConfig(endpoint=f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v2/listen',
                                mip_opt_out=True)
            ledger = BudgetLedger(tmp_path / 'wake.sqlite')
            allowance = ledger.authorize(scope='mock', provider='stt', requests=1,
                                         input_units=1000, output_units=3000, confirmed=True)
            budget = StreamBudget(ledger)
            cap = budget.reserve(allowance, session='wake', generation=1,
                max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=3000,
                destination=config.websocket_url(), model=config.model)
            with pytest.raises(BudgetError):
                budget.claim_transport(cap, session='wake', generation=1,
                    destination=config.websocket_url().replace('&mip_opt_out=true', ''), model=config.model)
            stream = make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
                capability=cap, session='wake', generation=1, current_generation=lambda: 1,
                api_key='dummy', config=config)
            async def frames():
                yield bytes(2560)
                await asyncio.Event().wait()
            result = await transcribe_wake_candidate(stream, frames(), AuthoritativeWakeGate(1),
                current_generation=lambda: 1, valid_audio=lambda: True, timeout=2)
            assert (result.accepted, result.question) == (expected, question)
            assert 'mip_opt_out=true' in received[0] and received[1] == 2560
            assert ledger.status(allowance)['used_requests'] == 1
    asyncio.run(scenario())


def test_wake_candidate_rejects_live_scope_before_transport_use(tmp_path, monkeypatch):
    """The isolated gate is not a live authorization or live STT entry point."""
    class NeverConnect:
        connected = False
        async def connect(self, _url, _headers):
            self.connected = True
            raise AssertionError('transport must not be invoked')
        async def send_binary(self, _data): raise AssertionError('transport must not be invoked')
        async def send_text(self, _data): raise AssertionError('transport must not be invoked')
        async def receive(self): raise AssertionError('transport must not be invoked')
        async def close(self): pass

    async def scenario():
        ledger = BudgetLedger(tmp_path / 'scope.sqlite3')
        allowance = ledger.authorize(scope='mock', provider='stt', requests=1,
                                     input_units=1000, output_units=3000, confirmed=True)
        budget = StreamBudget(ledger)
        config = FluxConfig(endpoint='ws://127.0.0.1:8765/v2/listen', mip_opt_out=True)
        capability = budget.reserve(allowance, session='wake', generation=1,
            max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=3000,
            destination=config.websocket_url(), model=config.model)
        transport = NeverConnect()
        stream = make_accounted_flux(transport=transport, budget=budget,
            capability=capability, session='wake', generation=1,
            current_generation=lambda: 1, api_key='local-test-only', config=config)
        # Simulate a live-scope adapter at the boundary without creating a live
        # allowance or opening a socket.
        monkeypatch.setattr(StreamBudget, 'scope', 'live')
        with pytest.raises(ValueError, match='accounted mock stream'):
            await transcribe_wake_candidate(stream, (), AuthoritativeWakeGate(1),
                current_generation=lambda: 1, valid_audio=lambda: True)
        assert not transport.connected
        assert ledger.status(allowance)['used_requests'] == 1  # mock reservation only

    asyncio.run(scenario())
