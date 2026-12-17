"""Acceptance for the explicit local-only experimental dashboard launcher."""
import time

from fastapi.testclient import TestClient

from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.mock_streaming import MockStreamingRuntime


HEADERS = {'Origin': 'http://127.0.0.1:3000'}


def _wait(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(.01)
    return False


def test_explicit_mock_runtime_completes_accounted_local_turn(tmp_path):
    runtime = MockStreamingRuntime(tmp_path)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks()),
                        base_url='http://testserver') as client:
            config = client.get('/api/config', headers=HEADERS).json()
            assert config['engine'] == 'sequential'
            assert config['engine_capabilities']['sequential']['available'] is True
            assert config['engine_capabilities']['speculative_streaming']['available'] is True
            assert config['engine_capabilities']['speculative_streaming']['experimental_mock_streaming_enabled'] is True
            assert config['engine_capabilities']['external_provider_execution_enabled'] is False
            assert config['live_enabled'] is False
            assert config['engine_options'] == ['sequential', 'speculative_streaming']

            changed = client.post('/api/config', json={'engine': 'speculative_streaming'}, headers=HEADERS)
            assert changed.status_code == 200 and changed.json()['engine'] == 'speculative_streaming'
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'LISTENING')
            generation = control.snapshot()['generation']
            started = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
            assert started.status_code == 200
            capture_id = started.json()['capture_id']
            assert _wait(lambda: control.snapshot()['capture_phase'] == 'capturing')
            time.sleep(.36)
            busy_switch = client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS)
            assert busy_switch.status_code == 409
            ended = client.post('/api/capture', json={'action': 'finish', 'generation': generation,
                'capture_id': capture_id}, headers=HEADERS)
            assert ended.status_code == 200
            assert _wait(lambda: control.snapshot()['turns'] == 1)

            state = client.get('/api/status', headers=HEADERS).json()
            assert state['history'][0]['role'] == 'visitor'
            assert state['history'][1]['role'] == 'olaf'
            assert state['committed'] is True
            assert state['provider_attempts'] == {'stt': 1, 'llm': 1, 'tts': 1}
            assert state['speculation']['eager_end_of_turn_events'] == 1
            assert state['speculation']['authoritative_end_of_turn_events'] == 1
            assert state['speculation']['speculation_hits'] == 1
            assert state['pcm_transport']['accepted_bytes'] > 0
            assert state['pcm_transport']['accepted_bytes'] == state['pcm_transport']['handed_bytes']
            assert state['pcm_transport']['status'] == 'closed'
            assert state['speculation']['eot_to_playback_handoff_ms'] is not None
            assert runtime.fixture.metrics()['synthetic_pcm_bytes'] > 0
            assert runtime.fixture.metrics()['loopback_connections'] == 1
            mock_budget = client.get('/api/budget', headers=HEADERS).json()['application_allowance']
            assert mock_budget['mode'] == 'mock' and mock_budget['tracking'] is True
            assert mock_budget['allowances']['llm']['used_requests'] == 1
            assert mock_budget['allowances']['tts']['used_requests'] == 1

            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert control.snapshot()['resource_cleanup'] == 'released'
            assert client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS).status_code == 200
    finally:
        runtime.close_fixtures()


def test_standard_controller_reports_streaming_unavailable():
    control = SessionController()
    with TestClient(create_app(control), base_url='http://testserver') as client:
        config = client.get('/api/config', headers=HEADERS).json()
        assert config['engine'] == 'sequential'
        assert config['engine_options'] == ['sequential']
        assert config['engine_capabilities']['speculative_streaming']['available'] is False
        assert config['engine_capabilities']['external_provider_execution_enabled'] is False
        assert 'explicit mock streaming launcher option' in config['engine_capabilities']['speculative_streaming']['reason']


def test_shutdown_hook_closes_fixture_and_deletes_ephemeral_ledger(tmp_path):
    runtime = MockStreamingRuntime(tmp_path)
    ledger_path = runtime.ledger.path
    app = create_app(runtime.controller, shutdown_hooks=runtime.shutdown_hooks())
    with TestClient(app, base_url='http://testserver'):
        assert ledger_path.exists()
    assert not ledger_path.exists()
    assert runtime.fixture._thread.is_alive() is False
