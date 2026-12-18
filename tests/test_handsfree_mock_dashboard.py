"""Loopback-only hands-free lifecycle through the actual dashboard controller."""
import time
import wave

from fastapi.testclient import TestClient

from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.mock_streaming import HandsFreeSyntheticMicrophone, MockStreamingRuntime


HEADERS = {'Origin': 'http://127.0.0.1:8768'}


def wait_for(predicate, timeout=12.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(.01)
    return False


def test_one_simulated_wake_drives_ten_automatic_mock_turns_and_inactivity_reset(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, handsfree_mock=True,
                                   inactivity_timeout_seconds=1.5)
    control = runtime.controller
    app = create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768)
    try:
        with TestClient(app, base_url='http://testserver') as client:
            config = client.get('/api/config', headers=HEADERS).json()
            assert config['live_enabled'] is False
            assert config['capture'] == 'manual'
            assert config['audio']['capture_mode'] == 'manual'
            assert config['inactivity_timeout_seconds'] == 1.5
            assert config['handsfree_mock_available'] is True
            selected = client.post('/api/config', json={
                'engine': 'speculative_streaming', 'capture_mode': 'automatic', 'mode': 'mock'},
                headers=HEADERS)
            assert selected.status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            idle = client.get('/api/status', headers=HEADERS).json()
            assert idle['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert runtime.fixture.metrics()['synthetic_pcm_bytes'] == 0
            assert client.post('/api/capture', json={'action': 'start', 'generation': idle['generation']},
                               headers=HEADERS).status_code == 409

            wake = client.post('/api/mock/wake', json={'phrase': 'Hi Olaf'}, headers=HEADERS)
            assert wake.status_code == 200 and wake.json()['status'] == 'queued'
            assert wait_for(lambda: control.snapshot()['handsfree_completed_turns'] == 10,
                            timeout=40.0)
            active = client.get('/api/status', headers=HEADERS).json()
            assert active['handsfree_wake_count'] == 1
            assert active['turns'] == 10
            assert len(active['history']) == 16  # bounded to eight conversational pairs
            assert active['history'][0]['role'] == 'visitor'
            assert 'what is my favourite colour' in active['history'][0]['text'].casefold()
            assert active['history'][1]['role'] == 'olaf'
            assert 'blue' in active['history'][1]['text'].casefold()
            assert active['provider_attempts'] == {'stt': 10, 'llm': 10, 'tts': 10}
            assert active['playback_handoffs'] == 10
            assert runtime.fixture.metrics()['loopback_connections'] == 10
            assert runtime.fixture.metrics()['synthetic_pcm_bytes'] > 0
            assert active['capture_mode'] == 'automatic'
            assert active['state'] in {'COOLDOWN', 'LISTENING'}

            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD', timeout=5.0)
            expired = control.snapshot()
            assert expired['turns'] == 0 and expired['history'] == []
            assert expired['interim_transcript'] is None
            assert expired['authoritative_transcript'] is None
            assert expired['provider_attempts'] == {'stt': 10, 'llm': 10, 'tts': 10}
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'STOPPED')
            assert control.snapshot()['resource_cleanup'] == 'released'
    finally:
        runtime.close_mock_resources()


def test_handsfree_is_not_available_without_an_injected_mock_wake_detector():
    from santa.cloud_dashboard.controller import SessionController
    control = SessionController()
    try:
        with TestClient(create_app(control), base_url='http://testserver') as client:
            response = client.post('/api/config', json={
                'capture_mode': 'automatic', 'engine': 'sequential', 'mode': 'mock'},
                headers={'Origin': 'http://127.0.0.1:8766'})
            assert response.status_code == 409
            assert 'local wake-word detector' in response.json()['detail']
            assert control.snapshot()['state'] == 'STOPPED'
    finally:
        control.shutdown()


def test_handsfree_reset_invalidates_the_turn_and_returns_to_wake_mode(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, handsfree_mock=True,
                                   inactivity_timeout_seconds=5.0)
    control = runtime.controller
    app = create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768)
    try:
        with TestClient(app, base_url='http://testserver') as client:
            headers = {'Origin': 'http://127.0.0.1:8768'}
            selected = client.post('/api/config', json={
                'engine': 'speculative_streaming', 'capture_mode': 'automatic', 'mode': 'mock'},
                headers=headers)
            assert selected.status_code == 200
            assert client.post('/api/start', json={}, headers=headers).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            assert client.post('/api/mock/wake', json={'phrase': 'Hey Olaf'},
                               headers=headers).status_code == 200
            assert wait_for(lambda: control.snapshot()['handsfree_completed_turns'] == 1)

            # Reset races the scripted session's cooldown/next-turn boundary.
            # Generation invalidation must return to the wake state without
            # allowing another fixture turn to submit provider work.
            assert client.post('/api/reset', json={}, headers=headers).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            reset = control.snapshot()
            assert reset['generation'] == 2
            assert reset['turns'] == 0 and reset['history'] == []
            assert reset['interim_transcript'] is None
            assert reset['authoritative_transcript'] is None
            connections = runtime.fixture.metrics()['loopback_connections']
            time.sleep(.2)
            assert runtime.fixture.metrics()['loopback_connections'] == connections == 1
            assert control.snapshot()['handsfree_completed_turns'] == 0

            assert client.post('/api/stop', json={}, headers=headers).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'STOPPED')
            assert control.snapshot()['resource_cleanup'] == 'released'
    finally:
        runtime.close_mock_resources()


def test_handsfree_capture_adapter_streams_followups_without_record_controls(tmp_path, monkeypatch):
    # Exercise the physical-adapter route with synthetic capture and a fake
    # player. No physical device or remote provider is opened.
    microphones = []

    class TestMicrophone(HandsFreeSyntheticMicrophone):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            microphones.append(self)

    class TestPlayer:
        last_info = {'duration_seconds': .1, 'sample_rate': 44100, 'channels': 1}

        def __init__(self):
            self.calls = 0

        def play(self, wav, *, cancel):
            assert wav.startswith(b'RIFF') and not cancel.is_set()
            self.calls += 1
            return time.monotonic()

        def stop(self):
            pass

    cache = tmp_path / '.cache' / 'fish-audio-validation'
    cache.mkdir(parents=True)
    with wave.open(str(cache / 'fish_sample_1.wav'), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(44100)
        wav.writeframes(bytes(8820))
    monkeypatch.setattr('santa.audio.capture.MicrophoneCapture', TestMicrophone)
    player = TestPlayer()
    runtime = MockStreamingRuntime(tmp_path, physical_audio=True, handsfree_mock=True,
                                   input_device=2, output_device=6, playback=player)
    control = runtime.controller
    app = create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768)
    try:
        with TestClient(app, base_url='http://testserver') as client:
            assert client.post('/api/config', json={
                'engine': 'speculative_streaming', 'capture_mode': 'automatic'},
                headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            assert client.post('/api/mock/wake', json={'phrase': 'Hi Olaf'},
                               headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
            assert control.snapshot()['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            microphones[0].start_synthetic_turn()
            assert wait_for(lambda: control.snapshot()['turns'] == 1)
            assert wait_for(lambda: control.snapshot()['state'] == 'LISTENING')
            microphones[0].start_synthetic_turn()
            assert wait_for(lambda: control.snapshot()['turns'] == 2)
            assert player.calls == 2
            assert control.snapshot()['handsfree_wake_count'] == 1
            assert client.post('/api/stop', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'STOPPED')
    finally:
        runtime.close_mock_resources()


def test_handsfree_dropped_capture_never_commits_or_plays(tmp_path):
    class DroppingMicrophone(HandsFreeSyntheticMicrophone):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._speech_blocks = 0

        def read_with_diagnostics(self, timeout):
            speaking = self._speech_samples > 0
            result = super().read_with_diagnostics(timeout)
            if speaking:
                self._speech_blocks += 1
                if self._speech_blocks == 5:
                    self.dropped_frames += 320
            return result

    runtime = MockStreamingRuntime(tmp_path, handsfree_mock=True)
    control = runtime.controller
    control._capture_factory = DroppingMicrophone
    try:
        with TestClient(create_app(control, shutdown_hooks=runtime.shutdown_hooks(), port=8768),
                        base_url='http://testserver') as client:
            assert client.post('/api/config', json={
                'engine': 'speculative_streaming', 'capture_mode': 'automatic'},
                headers=HEADERS).status_code == 200
            assert client.post('/api/start', json={}, headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'WAITING_FOR_WAKE_WORD')
            assert client.post('/api/mock/wake', json={'phrase': 'Hi Olaf'},
                               headers=HEADERS).status_code == 200
            assert wait_for(lambda: control.snapshot()['state'] == 'ERROR')
            failed = control.snapshot()
            assert failed['turns'] == 0 and failed['history'] == []
            assert failed['playback_handoffs'] == 0
            assert failed['provider_attempts']['llm'] == 0
            assert failed['provider_attempts']['tts'] == 0
    finally:
        runtime.close_mock_resources()
