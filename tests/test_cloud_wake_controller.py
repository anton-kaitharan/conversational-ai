"""Offline cloud-wake controller acceptance through accounted loopback Flux."""
import time
import asyncio
import threading
import array

from fastapi.testclient import TestClient
import pytest

from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.mock_streaming import MockStreamingRuntime, HandsFreeSyntheticMicrophone, LocalFluxFixture

HEADERS = {'Origin': 'http://127.0.0.1:8768'}


def wait_for(predicate, seconds=18):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    return None


def test_silence_never_opens_wake_connection(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    runtime.handsfree_driver.scripted = False
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            time.sleep(.3)
            result = control.snapshot()
            assert result['wake_diagnostics']['attempts'] == 0
            assert result['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert runtime.wake_fixture.metrics()['loopback_connections'] == 0
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_mock_resources()


def test_dashboard_cloud_wake_controls_sync_diagnostics_and_cannot_bypass_gate(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True,
                                   wake_transcripts=('unrelated background speech',))
    runtime.handsfree_driver.scripted = False
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            config = client.get('/api/config').json()
            assert config['live_enabled'] is False
            assert config['cloud_wake_mock_available'] is True
            assert config['audio']['mode'] == 'mock'
            response = client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS)
            assert response.status_code == 200
            assert response.json()['capture_mode'] == 'cloud_wake_mock'
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            # One controller-owned listener; parallel starts cannot create a
            # second candidate/stream pipeline.
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 409
            # Dashboard state and budget diagnostics are read from the actual controller.
            status = client.get('/api/status').json()
            assert status['state'] == 'WAITING_FOR_WAKE_WORD'
            assert status['capture_mode'] == 'cloud_wake_mock'
            assert status['wake_diagnostics']['attempts'] == 0
            assert status['wake_diagnostics']['allowance']['used_requests'] == 0
            assert status['wake_diagnostics']['allowance']['remaining_requests'] == 10
            assert status['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert status['history'] == [] and status['playback_handoffs'] == 0
            with client.websocket_connect('/api/events', headers=HEADERS) as socket:
                event = socket.receive_json()
                assert event['state'] == 'WAITING_FOR_WAKE_WORD'
                assert event['wake_diagnostics']['attempts'] == 0
                assert event['wake_diagnostics']['allowance']['remaining_requests'] == 10

            # UI endpoints cannot simulate/submit conversation while in wake mode.
            assert client.post('/api/mock/wake', json={'phrase': 'Hi Olaf'}, headers=HEADERS).status_code == 409
            assert client.post('/api/capture', json={'action': 'start', 'generation': status['generation']},
                               headers=HEADERS).status_code == 409
            assert client.post('/api/config', json={'capture_mode': 'manual'}, headers=HEADERS).status_code == 409
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert control.snapshot()['resource_cleanup'] == 'released'
            assert client.post('/api/config', json={'capture_mode': 'manual'}, headers=HEADERS).status_code == 200
            assert client.get('/api/status').json()['capture_mode'] == 'manual'
    finally:
        runtime.close_mock_resources()


def test_dashboard_cannot_select_live_cloud_wake_even_with_live_factory(tmp_path):
    """A generic live response factory must not authorize the wake-only route."""
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    control = runtime.controller
    # This fake is deliberately inert; it proves mode validation is independent
    # of whether another live pipeline has been injected.
    control._live_factory = lambda _device: (_ for _ in ()).throw(AssertionError('must not execute'))
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            response = client.post('/api/config', json={
                'mode': 'live', 'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS)
            assert response.status_code == 409
            assert control.config()['mode'] == 'mock'
            assert control.config()['capture_mode'] == 'manual'
            assert client.get('/api/config').json()['live_enabled'] is True
            assert control.snapshot()['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert runtime.ledger.status(runtime.wake_allowance)['used_requests'] == 0
            assert runtime.ledger.status(runtime.allowances['llm'])['used_requests'] == 0
            assert runtime.ledger.status(runtime.allowances['tts'])['used_requests'] == 0
    finally:
        runtime.close_mock_resources()


@pytest.mark.parametrize(('transcripts', 'expected'), [
    (('Hello there', 'Hi Olaf, tell me a story?'), 'tell me a story?'),
    (('Hi Olaf',), 'Hello Olaf, please greet me.'),
])
def test_cloud_wake_acceptance(tmp_path, transcripts, expected):
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True, wake_transcripts=transcripts)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['wake_diagnostics']['accepted'] == 1)
            assert wait_for(lambda: control.snapshot()['turns'] == 1)
            result = control.snapshot()
            assert result['history'][0]['text'] == expected
            assert result['wake_diagnostics']['attempts'] == len(transcripts)
            assert result['wake_diagnostics']['audio_ms'] > 0
            assert result['wake_diagnostics']['connection_ms'] > 0
            assert result['wake_diagnostics']['rejected'] == len(transcripts) - 1
            assert result['provider_attempts']['stt'] == 0
            assert result['provider_attempts']['llm'] == result['provider_attempts']['tts'] == 1
            assert result['playback_handoffs'] == 1
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert control.snapshot()['resource_cleanup'] == 'released'
    finally:
        runtime.close_mock_resources()


def test_ten_followups_and_inactivity_clear(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True,
                                   inactivity_timeout_seconds=5.0)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['turns'] == 11, 75), repr(control.snapshot())
            result = control.snapshot()
            assert result['wake_diagnostics']['accepted'] == 1
            assert result['wake_diagnostics']['attempts'] == 1
            assert result['provider_attempts'] == {'stt': 10, 'llm': 11, 'tts': 11}
            assert result['playback_handoffs'] == 11
            # Stop scheduling new fixture candidates after inactivity to inspect isolation.
            runtime.handsfree_driver.scripted = False
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD', 10)
            assert control.snapshot()['history'] == []
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_mock_resources()


def test_rejected_candidates_exhaust_budget_without_response(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True,
                                   wake_transcripts=('unrelated conversation',),
                                   wake_eager_transcript='Hi Olaf')
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['wake_diagnostics']['rejected'] >= 1)
            status = client.get('/api/status').json()
            assert status['wake_diagnostics']['rejection_reasons']['wake_phrase_not_recognized'] >= 1
            result = control.snapshot()
            assert result['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert result['history'] == [] and result['playback_handoffs'] == 0
            assert runtime.ledger.status(runtime.allowances['llm'])['used_requests'] == 0
            assert runtime.ledger.status(runtime.allowances['tts'])['used_requests'] == 0
            assert wait_for(lambda: control.snapshot()['state'] == 'BUDGET_EXHAUSTED', 40)
            result = control.snapshot()
            assert result['wake_diagnostics']['attempts'] == 10
            assert result['wake_diagnostics']['allowance']['remaining_requests'] == 0
            assert result['history'] == [] and result['playback_handoffs'] == 0
            assert runtime.ledger.status(runtime.allowances['llm'])['used_requests'] == 0
            assert runtime.ledger.status(runtime.allowances['tts'])['used_requests'] == 0
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_mock_resources()


@pytest.mark.parametrize('action', ['reset', 'stop'])
def test_cancellation_during_wake_transcription(tmp_path, monkeypatch, action):
    entered = threading.Event()
    cancelled = threading.Event()
    async def blocked(*args, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    monkeypatch.setattr('santa.cloud_dashboard.wake_candidate.transcribe_wake_candidate', blocked)
    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert entered.wait(5)
            runtime.handsfree_driver.scripted = False
            assert client.post('/api/' + action, json={}, headers=HEADERS).status_code == 200
            assert cancelled.wait(3)
            assert wait_for(lambda: control.snapshot()['state'] == (
                'STOPPED' if action == 'stop' else 'WAITING_FOR_WAKE_WORD'))
            result = control.snapshot()
            assert result['history'] == [] and result['playback_handoffs'] == 0
            assert result['provider_attempts']['llm'] == result['provider_attempts']['tts'] == 0
            assert runtime.ledger.status(runtime.wake_allowance)['used_requests'] == 1
            if action == 'reset':
                assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_mock_resources()


def test_dropped_wake_audio_cannot_start_response(tmp_path):
    class DroppingMic(HandsFreeSyntheticMicrophone):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.blocks = 0

        def read_with_diagnostics(self, timeout):
            speaking = self._speech_samples > 0
            result = super().read_with_diagnostics(timeout)
            if speaking:
                self.blocks += 1
                if self.blocks == 5:
                    self.dropped_frames += 320
            return result

    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    runtime.controller._capture_factory = DroppingMic
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['wake_diagnostics']['failure'] == 'dropped_audio')
            result = control.snapshot()
            assert result['provider_attempts']['llm'] == result['provider_attempts']['tts'] == 0
            assert result['history'] == [] and result['playback_handoffs'] == 0
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_mock_resources()


def test_disconnect_before_wake_eot_cannot_start_response(tmp_path):
    class DisconnectingFixture(LocalFluxFixture):
        async def _handle(self, socket):
            await socket.recv()
            await socket.close()

    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    runtime.wake_fixture.close()
    runtime.wake_fixture = DisconnectingFixture(natural_eot=True)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'ERROR')
            result = control.snapshot()
            assert result['wake_diagnostics']['failure'] == 'wake_transcription_failed'
            assert result['provider_attempts']['llm'] == result['provider_attempts']['tts'] == 0
            assert result['history'] == [] and result['playback_handoffs'] == 0
    finally:
        runtime.close_mock_resources()


def test_wake_pcm_overflow_fails_without_response(tmp_path):
    class OversizedMic(HandsFreeSyntheticMicrophone):
        def read_with_diagnostics(self, timeout):
            speaking = self._speech_samples > 0
            block, raw, levels = super().read_with_diagnostics(timeout)
            if speaking:
                block = array.array('f', block * 40)
                raw = array.array('f', raw * 40)
            return block, raw, levels

    runtime = MockStreamingRuntime(tmp_path, cloud_wake_mock=True)
    runtime.controller._capture_factory = OversizedMic
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={'engine': 'speculative_streaming',
                'capture_mode': 'cloud_wake_mock'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'ERROR')
            result = control.snapshot()
            assert result['wake_diagnostics']['failure'] == 'wake_transcription_failed'
            assert result['provider_attempts']['llm'] == result['provider_attempts']['tts'] == 0
            assert result['history'] == [] and result['playback_handoffs'] == 0
    finally:
        runtime.close_mock_resources()
