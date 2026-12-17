"""Controller-level tests for the opt-in, mock-only speculative runner bridge."""
import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.server import serve

from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.streaming_bridge import StreamingSessionBridge
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport
from test_cloud_dashboard_api import FakeMic, wait_for
from test_coordinator_fish_authorization import setup, wav
from test_coordinator_groq_authorization import response


HEADERS = {'Origin': 'http://127.0.0.1:3000'}


def _event(sequence, name, text='hello'):
    return json.dumps({'type': 'TurnInfo', 'sequence_id': sequence, 'turn_index': 0,
                       'event': name, 'transcript': text})


def _controller_factory(tmp_path, histories, calls, *, fish_provider=None, llm_provider=None):
    async def factory(_controller_generation):
        llm_calls, fish_calls = [], []
        fish_impl = fish_provider or (lambda _request: wav())
        llm_impl = llm_provider or (lambda _request: response())
        ledger, llm_id, tts_id, coordinator, playback = setup(tmp_path, fish_impl)
        coordinator._groq_fake = lambda request: (llm_calls.append(request), calls['llm'].append(request),
                                                    llm_impl(request))[2]
        coordinator._fish_fake = lambda request: (fish_calls.append(request), calls['tts'].append(request),
                                                    fish_impl(request))[2]

        async def flux_server(socket):
            while True:
                incoming = await socket.recv()
                if isinstance(incoming, str) and json.loads(incoming)['type'] == 'ForceEndTurn':
                    break
                if isinstance(incoming, bytes):
                    calls['pcm'].append(incoming)
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(_event(1, 'EagerEndOfTurn'))
            await socket.send(_event(2, 'EndOfTurn'))
            assert json.loads(await socket.recv()) == {'type': 'CloseStream'}

        server = await serve(flux_server, '127.0.0.1', 0, compression=None)
        port = server.sockets[0].getsockname()[1]

        async def stream_factory(turn_id, generation):
            allowance = ledger.authorize(scope='mock', provider='stt', requests=1,
                input_units=15000, output_units=15000, confirmed=True)
            config = FluxConfig(endpoint=f'ws://127.0.0.1:{port}/v2/listen')
            budget = StreamBudget(ledger)
            capability = budget.reserve(allowance, session=turn_id, generation=generation,
                max_audio_ms=15000, max_bytes=480000, max_lifetime_ms=10000,
                destination=config.websocket_url(), model=config.model)
            return make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
                capability=capability, session=turn_id, generation=generation,
                current_generation=lambda: generation, api_key='controller-test-key', config=config)

        async def close_server():
            server.close()
            await server.wait_closed()

        histories.append((coordinator, playback, ledger, llm_id, tts_id))
        return StreamingSessionBridge(coordinator, stream_factory, close_resources=close_server)
    return factory


def test_fastapi_controller_runs_accounted_speculative_turn(tmp_path):
    calls = {'llm': [], 'tts': [], 'pcm': []}
    histories = []
    control = SessionController(capture_factory=FakeMic,
        streaming_factory=_controller_factory(tmp_path, histories, calls))
    with TestClient(create_app(control), base_url='http://testserver') as client:
        selected = client.post('/api/config', json={'engine': 'speculative_streaming'}, headers=HEADERS)
        assert selected.status_code == 200, selected.text
        assert selected.json()['engine'] == 'speculative_streaming'
        started = client.post('/api/start', json={}, headers=HEADERS)
        assert started.status_code == 200
        assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
        state = client.get('/api/status', headers=HEADERS).json()
        assert state['engine'] == 'speculative_streaming' and state['mock']
        with client.websocket_connect('/api/events', headers=HEADERS) as socket:
            observed = socket.receive_json()
            assert observed['turns'] == 0 and observed['capture_phase'] == 'idle'
        begin = client.post('/api/capture', json={'action': 'start',
            'generation': state['generation']}, headers=HEADERS)
        assert begin.status_code == 200
        capture_id = begin.json()['capture_id']
        assert wait_for(lambda: control.snapshot()['capture_phase'] == 'capturing')
        time.sleep(.06)
        assert client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS).status_code == 409
        done = client.post('/api/capture', json={'action': 'finish',
            'generation': state['generation'], 'capture_id': capture_id}, headers=HEADERS)
        assert done.status_code == 200
        if not wait_for(lambda: control.snapshot()['turns'] == 1, timeout=8):
            pytest.fail(json.dumps(control.snapshot(), indent=2))
        result = client.get('/api/status', headers=HEADERS).json()
        assert result['state'] == 'LISTENING'
        assert result['engine'] == 'speculative_streaming'
        assert result['interim_transcript'] == 'hello'
        assert result['authoritative_transcript'] == 'hello'
        assert result['committed'] is True
        assert result['playback_status'] == 'complete'
        assert result['provider_attempts'] == {'stt': 1, 'llm': 1, 'tts': 1}
        assert result['draft_status'] == 'complete'
        assert len(result['history']) == 2
        assert [entry['role'] for entry in result['history']] == ['visitor', 'olaf']
        assert len(calls['llm']) == len(calls['tts']) == 1
        assert len(calls['pcm']) >= 1
        coordinator, playback, ledger, llm_allowance, tts_allowance = histories[0]
        assert (len(coordinator.history), len(playback.handoffs)) == (1, 1)
        assert ledger.status(llm_allowance)['used_requests'] == 1
        assert ledger.status(tts_allowance)['used_requests'] == 1
        with client.websocket_connect('/api/events', headers=HEADERS) as socket:
            observed = socket.receive_json()
            assert observed['engine'] == 'speculative_streaming'
            assert observed['committed'] is True
            assert observed['turns'] == 1
        stopped = client.post('/api/stop', json={}, headers=HEADERS)
        assert stopped.status_code == 200, stopped.text
        final = client.get('/api/status', headers=HEADERS).json()
        assert final['state'] == 'STOPPED'
        assert final['resource_cleanup'] == 'released'
        assert control._loop_thread is None
        assert client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS).status_code == 200


def test_speculative_engine_requires_backend_and_sequential_stays_default():
    control = SessionController(capture_factory=FakeMic)
    with TestClient(create_app(control), base_url='http://testserver') as client:
        config = client.get('/api/config', headers=HEADERS).json()
        assert config['engine'] == 'sequential'
        assert config['engine_options'] == ['sequential']
        denied = client.post('/api/config', json={'engine': 'speculative_streaming'}, headers=HEADERS)
        assert denied.status_code == 409
        assert control.config()['engine'] == 'sequential'


def test_streaming_bridge_rejects_unaccounted_stream_before_submission(tmp_path):
    async def scenario():
        calls = []
        _, _, _, coordinator, _ = setup(tmp_path, lambda request: calls.append(request) or wav())
        bridge = StreamingSessionBridge(coordinator, lambda _turn, _generation: object())
        with pytest.raises(RuntimeError, match='accounted Flux stream'):
            await bridge.run_turn((b'\x00\x00',))
        assert coordinator._turn is None
        assert calls == []
    asyncio.run(scenario())


def test_reset_during_fish_synthesis_invalidates_turn_and_keeps_session_reusable(tmp_path):
    fish_started, fish_release, fish_finished = threading.Event(), threading.Event(), threading.Event()

    def blocked_fish(_request):
        fish_started.set()
        fish_release.wait(3)
        fish_finished.set()
        return wav()

    calls = {'llm': [], 'tts': [], 'pcm': []}
    histories = []
    control = SessionController(capture_factory=FakeMic,
        streaming_factory=_controller_factory(tmp_path, histories, calls, fish_provider=blocked_fish))
    with TestClient(create_app(control), base_url='http://testserver') as client:
        assert client.post('/api/config', json={'engine': 'speculative_streaming'},
                           headers=HEADERS).status_code == 200
        assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
        assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
        generation = control.snapshot()['generation']
        begin = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
        assert begin.status_code == 200
        capture_id = begin.json()['capture_id']
        assert wait_for(lambda: control.snapshot()['capture_phase'] == 'capturing')
        time.sleep(.06)
        ended = client.post('/api/capture', json={'action': 'finish', 'generation': generation,
            'capture_id': capture_id}, headers=HEADERS)
        assert ended.status_code == 200
        assert fish_started.wait(4)
        reset = client.post('/api/reset', json={}, headers=HEADERS)
        assert reset.status_code == 200, reset.text
        fish_release.set()
        assert fish_finished.wait(2)
        assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
        status = client.get('/api/status', headers=HEADERS).json()
        assert status['turns'] == 0 and status['history'] == []
        coordinator, playback, ledger, llm_id, tts_id = histories[0]
        assert coordinator.history == () and playback.handoffs == []
        assert ledger.status(llm_id)['used_requests'] == 1
        assert ledger.status(tts_id)['used_requests'] == 1
        assert len(calls['llm']) == len(calls['tts']) == 1
        assert status['remaining_protected_capacity']['llm']['protected_requests'] == 0
        assert status['remaining_protected_capacity']['tts']['protected_requests'] == 0
        stopped = client.post('/api/stop', json={}, headers=HEADERS)
        assert stopped.status_code == 200, stopped.text
        assert control.snapshot()['resource_cleanup'] == 'released'


def test_stop_during_claimed_groq_turn_is_bounded_and_discards_late_response(tmp_path):
    llm_started, llm_release, llm_finished = threading.Event(), threading.Event(), threading.Event()

    def blocked_llm(_request):
        llm_started.set()
        llm_release.wait(3)
        llm_finished.set()
        return response()

    calls = {'llm': [], 'tts': [], 'pcm': []}
    histories = []
    control = SessionController(capture_factory=FakeMic,
        streaming_factory=_controller_factory(tmp_path, histories, calls, llm_provider=blocked_llm))
    with TestClient(create_app(control), base_url='http://testserver') as client:
        assert client.post('/api/config', json={'engine': 'speculative_streaming'},
                           headers=HEADERS).status_code == 200
        assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
        assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
        generation = control.snapshot()['generation']
        begin = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
        assert begin.status_code == 200
        capture_id = begin.json()['capture_id']
        assert wait_for(lambda: control.snapshot()['capture_phase'] == 'capturing')
        time.sleep(.06)
        ended = client.post('/api/capture', json={'action': 'finish', 'generation': generation,
            'capture_id': capture_id}, headers=HEADERS)
        assert ended.status_code == 200
        assert llm_started.wait(4)
        before = time.monotonic()
        stopped = client.post('/api/stop', json={}, headers=HEADERS)
        stop_elapsed = time.monotonic() - before
        assert stopped.status_code == 200, stopped.text
        llm_release.set()
        assert llm_finished.wait(2)
        status = client.get('/api/status', headers=HEADERS).json()
        assert stop_elapsed < 4.0
        assert status['state'] == 'STOPPED' and status['resource_cleanup'] == 'released'
        assert status['history'] == [] and status['turns'] == 0
        coordinator, playback, ledger, llm_id, tts_id = histories[0]
        assert coordinator.history == () and playback.handoffs == []
        assert ledger.status(llm_id)['used_requests'] == 1
        assert ledger.status(tts_id)['used_requests'] == 0
        assert len(calls['llm']) == 1 and not calls['tts']


def test_dropped_capture_frames_are_rejected_before_flux_or_provider_submission(tmp_path):
    drop_now = threading.Event()

    class DroppingMic(FakeMic):
        def __init__(self, **kwargs):
            self.dropped_frames = 0

        def read_with_diagnostics(self, timeout):
            result = super().read_with_diagnostics(timeout)
            if drop_now.is_set():
                self.dropped_frames += 1024
            return result

    calls = {'llm': [], 'tts': [], 'pcm': []}
    histories = []
    control = SessionController(capture_factory=DroppingMic,
        streaming_factory=_controller_factory(tmp_path, histories, calls))
    with TestClient(create_app(control), base_url='http://testserver') as client:
        assert client.post('/api/config', json={'engine': 'speculative_streaming'},
                           headers=HEADERS).status_code == 200
        assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
        assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
        generation = control.snapshot()['generation']
        begin = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
        assert begin.status_code == 200
        capture_id = begin.json()['capture_id']
        assert wait_for(lambda: control.snapshot()['capture_phase'] == 'capturing')
        drop_now.set()
        time.sleep(.04)
        done = client.post('/api/capture', json={'action': 'finish', 'generation': generation,
            'capture_id': capture_id}, headers=HEADERS)
        assert done.status_code == 200
        assert wait_for(lambda: control.snapshot()['capture_phase'] == 'idle')
        status = client.get('/api/status', headers=HEADERS).json()
        assert status['capture_diagnostics']['dropped_frames'] > 0
        assert status['capture_diagnostics']['rejection_reason'] == 'dropped_audio'
        assert status['turns'] == 0 and status['history'] == []
        assert calls['llm'] == calls['tts'] == calls['pcm'] == []
        coordinator, _playback, ledger, llm_id, tts_id = histories[0]
        assert coordinator.history == ()
        assert ledger.status(llm_id)['used_requests'] == ledger.status(tts_id)['used_requests'] == 0
        assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
