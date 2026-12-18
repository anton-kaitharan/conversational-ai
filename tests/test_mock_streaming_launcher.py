"""Acceptance for the explicit local-only experimental dashboard launcher."""
import time
import array
import io
import math
import threading
import wave

from fastapi.testclient import TestClient

from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.mock_streaming import MockStreamingRuntime


class _PhysicalMic:
    dropped_frames = 0
    dropped_blocks = 0
    opened = 0
    closed = 0
    source_rate = 16000
    channels = 1

    def __init__(self, *, gain=1.0, **_kwargs):
        self.gain = gain
        self._queue = 0
        self._index = 0

    def __enter__(self): type(self).opened += 1; return self
    def __exit__(self, *_args): type(self).closed += 1
    def discard_pending(self): self._queue = 0; return 0
    def pending_blocks(self): return self._queue
    def read_with_diagnostics(self, timeout):
        time.sleep(min(timeout, .064))
        values = array.array('f')
        for _ in range(1024):
            values.append(.04 * math.sin(2 * math.pi * 220 * self._index / 16000) * self.gain)
            self._index += 1
        return values, array.array('f', values), {'rms_after_gain': .028}


class _PhysicalPlayer:
    def __init__(self): self.calls = []; self.last_info = None; self.stops = 0
    def play(self, wav, *, cancel):
        assert not cancel.is_set()
        with wave.open(io.BytesIO(wav), 'rb') as source:
            assert (source.getframerate(), source.getnchannels(), source.getsampwidth()) == (44100, 1, 2)
            duration = source.getnframes() / source.getframerate()
        self.calls.append(wav)
        self.last_info = {'sample_rate': 44100, 'channels': 1, 'duration_seconds': duration,
                          'peak': .3, 'clipping_percent': 0.0, 'underruns': 0}
        return time.monotonic()
    def stop(self): self.stops += 1


def _write_cached_wav(root):
    path = root / '.cache' / 'fish-audio-validation' / 'fish_sample_1.wav'
    path.parent.mkdir(parents=True)
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(44100)
        output.writeframes(b'\x00\x00' * 4410)
    return path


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


def test_physical_mock_runtime_routes_capture_to_committed_cached_playback(tmp_path, monkeypatch):
    import santa.audio.capture
    monkeypatch.setattr(santa.audio.capture, 'MicrophoneCapture', _PhysicalMic)
    _write_cached_wav(tmp_path)
    player = _PhysicalPlayer()
    runtime = MockStreamingRuntime(tmp_path, physical_audio=True, input_device=2,
                                   output_device=4, gain=4.0, playback=player)
    control = runtime.controller
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8767),
                        base_url='http://testserver') as client:
            assert client.get('/api/config', headers=HEADERS).json()['live_enabled'] is False
            assert client.get('/api/config', headers=HEADERS).json()['audio'] == {
                'input_device': 2, 'output_device': 4, 'gain': 4.0, 'cached_playback': False,
                    'mode': 'mock', 'engine': 'sequential', 'capture_mode': 'manual'}
            assert client.post('/api/config', json={'engine': 'speculative_streaming'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'LISTENING')
            generation = control.snapshot()['generation']
            started = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
            capture_id = started.json()['capture_id']
            assert _wait(lambda: control.snapshot()['capture_phase'] == 'capturing')
            time.sleep(.35)
            assert client.post('/api/capture', json={'action': 'finish', 'generation': generation,
                'capture_id': capture_id}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['turns'] == 1)
            status = control.snapshot()
            assert status['physical_audio_mock'] is True
            assert status['provider_attempts'] == {'stt': 1, 'llm': 1, 'tts': 1}
            assert status['committed'] is True
            assert len(status['history']) == 2
            assert len(player.calls) == 1
            assert status['physical_playback_count'] == 1
            assert status['physical_playback_status'] == 'complete'
            assert status['physical_playback_underruns'] == 0
            assert status['physical_playback_cleanup'] == 'released'
            assert runtime.fixture.metrics()['synthetic_pcm_bytes'] > 0
            assert status['pcm_transport']['accepted_bytes'] == status['pcm_transport']['handed_bytes']
            assert _wait(lambda: control.snapshot()['state'] == 'LISTENING', timeout=2)

            # A live capture cannot switch engines. Reset invalidates that capture,
            # and a later stop/restart reopens the same adapter without stale audio.
            generation = control.snapshot()['generation']
            started = client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
            capture_id = started.json()['capture_id']
            assert _wait(lambda: control.snapshot()['capture_phase'] == 'capturing')
            assert client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS).status_code == 409
            assert client.post('/api/reset', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'LISTENING')
            assert control.snapshot()['turns'] == 0
            assert client.post('/api/capture', json={'action': 'finish', 'generation': generation,
                'capture_id': capture_id}, headers=HEADERS).status_code == 409
            generation = control.snapshot()['generation']
            client.post('/api/capture', json={'action': 'start', 'generation': generation}, headers=HEADERS)
            assert _wait(lambda: control.snapshot()['capture_phase'] == 'capturing')
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'STOPPED')
            assert control.snapshot()['resource_cleanup'] == 'released'
            assert _PhysicalMic.opened == _PhysicalMic.closed
            assert client.post('/api/config', json={'engine': 'sequential'}, headers=HEADERS).status_code == 200
            assert client.post('/api/config', json={'engine': 'speculative_streaming'}, headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'LISTENING')
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert _wait(lambda: control.snapshot()['state'] == 'STOPPED')
            assert _PhysicalMic.opened == _PhysicalMic.closed
    finally:
        runtime.close_fixtures()
