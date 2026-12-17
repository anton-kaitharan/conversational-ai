import array
import importlib.util
import sys
import subprocess
import threading
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.cloud_dashboard.budget import _LIVE_CONSENT  # Trusted offline fixtures only.
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from santa.cloud_dashboard.api import create_app
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.budget import BudgetLedger
from santa.cloud_dashboard.live_config import configuration_status


class FakeMic:
    source_rate = 16000
    channels = 1
    dropped_frames = 0
    def __init__(self, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def discard_pending(self): return 0
    def pending_blocks(self): return 0
    def read_with_diagnostics(self, timeout):
        time.sleep(.003)
        block = array.array('f', [.04] * 1024)
        return block, block, {'rms_after_gain': .04}


def wait_for(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate(): return True
        time.sleep(.01)
    return False


def start_capture(control):
    state = control.snapshot()
    result = control.capture('start', state['generation'])
    if not wait_for(lambda: control.snapshot()['capture_phase'] == 'capturing'):
        raise AssertionError(control.snapshot())
    return result['capture_id']


def finish_capture(control, capture_id):
    state = control.snapshot()
    return control.capture('finish', state['generation'], capture_id)


def api_capture(client, control, action, capture_id=None):
    state = control.snapshot()
    return client.post('/api/capture', json={'action': action, 'generation': state['generation'],
                        'capture_id': capture_id}, headers={'Origin': 'http://127.0.0.1:3000'})


class CloudDashboardTests(unittest.TestCase):
    def setUp(self):
        self.control = SessionController(capture_factory=FakeMic)
        self.client = TestClient(create_app(self.control), base_url='http://testserver')
        self.headers = {'Origin': 'http://127.0.0.1:3000'}

    def tearDown(self):
        self.control.shutdown()
        self.client.close()

    def test_manual_capture_and_reset_with_mock_pipeline(self):
        self.assertEqual(self.client.post('/api/start', json={}, headers=self.headers).status_code, 200)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        first = api_capture(self.client, self.control, 'start')
        self.assertEqual(first.status_code, 200)
        capture_id = first.json()['capture_id']
        self.assertTrue(wait_for(lambda: self.control.snapshot()['capture_phase'] == 'capturing'))
        time.sleep(.04)
        self.assertEqual(api_capture(self.client, self.control, 'finish', capture_id).status_code, 200)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['turns'] == 1))
        result = self.control.snapshot()
        self.assertEqual([x['role'] for x in result['history']], ['visitor', 'olaf'])
        self.assertTrue(result['mock'])
        self.assertEqual(self.client.post('/api/reset', json={}, headers=self.headers).status_code, 200)
        self.assertEqual(self.control.snapshot()['history'], [])

    def test_origin_host_and_config_restrictions(self):
        self.assertEqual(self.client.post('/api/start', json={}).status_code, 403)
        self.assertEqual(self.client.post('/api/start', json={}, headers={'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/api/status', headers={'Host': 'evil.example'}).status_code, 403)
        self.assertEqual(self.client.post('/api/config', json={'gain': 9}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post('/api/config', json={'token': 'x'}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post('/api/config', json={'mode': 'live'}, headers=self.headers).status_code, 409)
        self.assertTrue(self.control.snapshot()['mock'])
        self.client.post('/api/config', json={'input_device': 2, 'output_device': 4, 'gain': 4.0}, headers=self.headers)
        self.client.post('/api/config', json={'mode': 'mock'}, headers=self.headers)
        self.assertEqual((self.control.config()['input_device'], self.control.config()['output_device'],
                          self.control.config()['gain']), (2, 4, 4.0))
        self.assertEqual(self.client.post('/api/config', json={'gain': 1.0},
                         headers={'Origin': 'http://127.0.0.1:3001'}).status_code, 200)

    def test_provider_status_loads_dotenv_without_returning_secrets(self):
        import json
        values = {'GROQ_API_KEY': 'never-print-groq-secret', 'FISH_API_KEY': 'never-print-fish-secret',
                  'GROQ_STT_MODEL': 'whisper-large-v3-turbo', 'GROQ_LLM_MODEL': 'openai/gpt-oss-20b',
                  'FISH_MODEL_ID': 's3-pro-free', 'FISH_VOICE_ID': '9008533e334c4452839ab9df2fe5a078'}
        with patch.dict('os.environ', values), patch('santa.config.load_dotenv') as load:
            response = self.client.get('/api/config')
        self.assertEqual(response.status_code, 200)
        load.assert_called_once()
        body = response.json()
        self.assertTrue(body['live_configuration']['credentials_present_in_process']['groq'])
        self.assertTrue(body['live_configuration']['credentials_present_in_process']['fish'])
        self.assertTrue(body['live_configuration']['allowed_configuration'])
        serialized = json.dumps(body)
        self.assertNotIn(values['GROQ_API_KEY'], serialized)
        self.assertNotIn(values['FISH_API_KEY'], serialized)
        self.assertFalse(body['live_enabled'])

    def test_reset_clears_recoverable_error(self):
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        self.control._error = 'Previous recording was too quiet.'
        self.assertEqual(self.client.post('/api/reset', json={}, headers=self.headers).status_code, 200)
        self.assertEqual(self.control.snapshot()['error'], '')

    def test_audio_checks_reject_invalid_and_active_session(self):
        self.assertEqual(self.client.post('/api/audio-check/unknown', json={}, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.post('/api/audio-check/speech', json={}, headers=self.headers).status_code, 409)
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        self.assertEqual(self.client.post('/api/audio-check/speaker', json={}, headers=self.headers).status_code, 409)

    def test_rejected_quiet_capture_reports_numeric_reason(self):
        class QuietMic(FakeMic):
            def read_with_diagnostics(self, timeout):
                time.sleep(.003)
                block = array.array('f', [.0001] * 1024)
                return block, block, {'rms_after_gain': .0001}
        control = SessionController(capture_factory=QuietMic)
        try:
            control.start()
            self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
            capture_id = start_capture(control)
            time.sleep(.04)
            finish_capture(control, capture_id)
            self.assertTrue(wait_for(lambda: bool(control.snapshot()['error'])))
            d = control.snapshot()['capture_diagnostics']
            self.assertEqual(d['rejection_reason'], 'too_quiet')
            self.assertGreater(d['duration_ms'], 250)
            self.assertLess(d['rms'], .0036)
            self.assertEqual(d['dropped_frames'], 0)
        finally: control.shutdown()

    def test_audio_check_prevents_session_start(self):
        started, release = threading.Event(), threading.Event()
        def check(*_):
            started.set()
            release.wait(2)
        try:
            with patch.object(self.control.audio_checks, '_run', side_effect=check):
                self.assertEqual(self.client.post('/api/audio-check/noise', json={}, headers=self.headers).status_code, 200)
                self.assertTrue(started.wait(2))
                self.assertEqual(self.client.post('/api/start', json={}, headers=self.headers).status_code, 409)
                self.assertEqual(self.client.post('/api/config', json={'gain': 1.0}, headers=self.headers).status_code, 409)
        finally: release.set()

    def test_cached_mock_playback_uses_only_fixed_local_sample(self):
        from santa.cloud_dashboard.controller import mock_providers
        with patch('pathlib.Path.is_file', return_value=True), \
             patch('pathlib.Path.stat', return_value=SimpleNamespace(st_size=4)), \
             patch('pathlib.Path.read_bytes', return_value=b'wav!') as read, \
             patch('santa.audio.cloud_runtime.SoundDevicePlayback') as player:
            _, _, tts, playback = mock_providers(cached_playback=True, output_device=4)
            result = tts.synthesize('Mock response', cancel=threading.Event())
            self.assertEqual(result.wav, b'wav!')
            self.assertIs(playback, player.return_value)
            player.assert_called_once_with(4)
            read.assert_called_once_with()

    def test_calibration_reports_numeric_results_without_audio_storage(self):
        from contextlib import nullcontext
        from santa.cloud_dashboard.audio_checks import AudioChecks
        class CheckMic:
            source_rate, channels, dropped_frames = 16000, 1, 0
            def __init__(self, **_): pass
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read_with_diagnostics(self, timeout):
                return [], [], {'sample_count': 320, 'raw_rms': .01, 'rms_after_gain': .02,
                               'peak_after_gain': .08, 'clipping_percent': 0.0}
        checks = AudioChecks()
        config = {'input_device': 2, 'output_device': 4, 'gain': 2.0}
        for kind in ('noise', 'speech'):
            with patch('santa.audio.session_lock.SessionLock', return_value=nullcontext()), \
                 patch('santa.audio.capture.MicrophoneCapture', CheckMic), \
                 patch('santa.cloud_dashboard.audio_checks.time.monotonic', side_effect=[0, 1, 6]):
                checks._run(kind, config)
            result = checks.snapshot()
            self.assertEqual(result['state'], 'complete')
            self.assertNotIn('audio', result)
            self.assertAlmostEqual(result['rms'], .02)
        self.assertAlmostEqual(result['separation_db'], 0.0)

    def test_websocket_and_duplicate_start(self):
        with self.client.websocket_connect('/api/events', headers=self.headers) as socket:
            self.assertEqual(socket.receive_json()['state'], 'STOPPED')
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertEqual(self.client.post('/api/start', json={}, headers=self.headers).status_code, 409)
        self.client.post('/api/stop', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'STOPPED'))
        self.assertEqual(self.control.snapshot()['rms'], 0.0)

    def test_manual_capture_requires_explicit_single_use_start_finish(self):
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        started = api_capture(self.client, self.control, 'start')
        self.assertEqual(started.status_code, 200)
        capture_id = started.json()['capture_id']
        self.assertEqual(len(capture_id), 32)
        duplicate_start = api_capture(self.client, self.control, 'start')
        self.assertEqual(duplicate_start.status_code, 409)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['capture_phase'] == 'capturing'))
        time.sleep(.04)
        wrong = api_capture(self.client, self.control, 'finish', '0' * 32)
        self.assertEqual(wrong.status_code, 409)
        finished = api_capture(self.client, self.control, 'finish', capture_id)
        self.assertEqual(finished.status_code, 200)
        duplicate_finish = api_capture(self.client, self.control, 'finish', capture_id)
        self.assertEqual(duplicate_finish.status_code, 409)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['turns'] == 1))
        events = self.control.snapshot()['events']
        turn_events = [event for event in events if event.get('turn_id') == capture_id]
        self.assertEqual(sum(event['event'] == 'capture_finalized' for event in turn_events), 1)
        self.assertEqual(sum(event['event'] == 'turn_completed' for event in turn_events), 1)
        self.assertNotIn('text', str(turn_events))

    def test_stale_generation_and_websocket_reconnect_cannot_start_capture(self):
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        old_generation = self.control.snapshot()['generation']
        started = api_capture(self.client, self.control, 'start')
        self.assertEqual(started.status_code, 200)
        capture_id = started.json()['capture_id']
        self.assertTrue(wait_for(lambda: self.control.snapshot()['capture_phase'] == 'capturing'))
        with self.client.websocket_connect('/api/events', headers=self.headers) as socket:
            self.assertEqual(socket.receive_json()['state'], 'CAPTURING')
        # Reconnecting is observational; only an explicit start may capture.
        self.assertEqual(self.control.snapshot()['capture_phase'], 'capturing')
        self.assertEqual(self.control.snapshot()['turns'], 0)
        self.control.reset()
        self.assertTrue(wait_for(lambda: self.control.snapshot()['generation'] != old_generation))
        response = self.client.post('/api/capture', json={'action': 'finish', 'generation': old_generation,
            'capture_id': capture_id}, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.control.snapshot()['capture_phase'], 'idle')
        self.assertEqual(self.control.snapshot()['turns'], 0)

    def test_concurrent_capture_start_has_only_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        self.client.post('/api/start', json={}, headers=self.headers)
        self.assertTrue(wait_for(lambda: self.control.snapshot()['state'] == 'LISTENING'))
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(api_capture, self.client, self.control, 'start') for _ in range(2)]
            responses = [future.result() for future in futures]
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        self.assertTrue(wait_for(lambda: self.control.snapshot()['capture_phase'] == 'capturing'))
        self.assertEqual(sum(event['event'] == 'capture_started' for event in self.control.snapshot()['events']), 1)

    def test_websocket_rejects_untrusted_origin(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/api/events', headers={'Origin': 'https://evil.example'}):
                pass

    def test_no_local_neural_imports(self):
        root = Path(__file__).resolve().parents[1]
        code = ("import sys; sys.path.insert(0, 'src'); import santa.cloud_dashboard.api; "
                "assert not {'torch', 'faster_whisper', 'kokoro', 'onnxruntime'}.intersection(sys.modules)")
        subprocess.run([sys.executable, '-c', code], cwd=root, check=True, timeout=10)

    def test_live_startup_requires_all_allowance_arguments(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, str(root / 'scripts' / 'olaf_api.py'), '--enable-live'],
                                cwd=root, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('all three live allowance IDs', result.stderr)

    def test_reset_during_stt_prevents_later_provider_work(self):
        entered = threading.Event()
        class STT:
            def transcribe(self, wav, *, cancel):
                entered.set(); cancel.wait(2)
                return SimpleNamespace(text='stale', latency_seconds=0)
        llm, tts, playback = Mock(), Mock(), Mock()
        control = SessionController(capture_factory=FakeMic, providers=(STT(), llm, tts, playback))
        try:
            control.start()
            self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
            capture_id = start_capture(control)
            time.sleep(.04); finish_capture(control, capture_id)
            self.assertTrue(entered.wait(2))
            control.reset()
            self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
            self.assertEqual(control.snapshot()['history'], [])
            llm.respond.assert_not_called(); tts.synthesize.assert_not_called()
        finally:
            control.shutdown()

    def test_dropped_manual_frames_do_not_reach_providers(self):
        class DroppingMic(FakeMic):
            def __init__(self, **kwargs): self.reads = 0; self.dropped_frames = 0
            def read_with_diagnostics(self, timeout):
                self.reads += 1
                if self.reads == 5: self.dropped_frames += 1024
                return super().read_with_diagnostics(timeout)
        stt, llm, tts, playback = Mock(), Mock(), Mock(), Mock()
        control = SessionController(capture_factory=DroppingMic, providers=(stt, llm, tts, playback))
        try:
            control.start()
            self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
            capture_id = start_capture(control)
            time.sleep(.04); finish_capture(control, capture_id)
            self.assertTrue(wait_for(lambda: bool(control.snapshot()['error'])))
            stt.transcribe.assert_not_called(); llm.respond.assert_not_called(); tts.synthesize.assert_not_called()
        finally:
            control.shutdown()

    def test_mock_ledger_integration_survives_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'budgets.sqlite3')
            ids = {provider: ledger.authorize(scope='mock', provider=provider, requests=1,
                input_units=20000, output_units=512 if provider == 'llm' else 10 if provider == 'stt' else 0,
                confirmed=True, _consent=_LIVE_CONSENT) for provider in ('stt', 'llm', 'tts')}
            control = SessionController(capture_factory=FakeMic, mock_ledger=ledger, mock_allowances=ids)
            try:
                control.start()
                self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
                capture_id = start_capture(control)
                time.sleep(.04); finish_capture(control, capture_id)
                self.assertTrue(wait_for(lambda: control.snapshot()['turns'] == 1))
                control.reset()
                for ident in ids.values(): self.assertEqual(ledger.status(ident)['used_requests'], 1)
                status = control.budget_status()
                self.assertTrue(status['tracking'])
                self.assertEqual(status['allowances']['tts']['used_requests'], 1)
            finally: control.shutdown()

    def test_live_configuration_never_exposes_credentials(self):
        status = configuration_status({'GROQ_API_KEY': 'secret-groq', 'FISH_API_KEY': 'secret-fish'})
        self.assertTrue(status['credentials_present_in_process']['groq'])
        self.assertTrue(status['credentials_present_in_process']['fish'])
        self.assertFalse(status['live_enabled'])
        self.assertNotIn('secret-', repr(status))

    def test_no_http_route_can_authorize_an_allowance(self):
        result = self.client.post('/api/budget', json={'requests': 999}, headers=self.headers)
        self.assertEqual(result.status_code, 405)
        self.assertFalse(self.client.get('/api/budget').json()['application_allowance']['tracking'])

    def test_live_budget_visible_over_rest_and_websocket_without_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'limits.sqlite3')
            ident = ledger.authorize(scope='live', provider='tts', requests=1, input_units=50,
                                     output_units=100, confirmed=True, _consent=_LIVE_CONSENT)
            control = SessionController(live_ledger=ledger, live_allowances={'tts': ident})
            with TestClient(create_app(control), base_url='http://testserver') as client:
                body = client.get('/api/budget').json()
                self.assertEqual(body['live_application_allowance']['allowances']['tts']['remaining_requests'], 1)
                self.assertNotIn(ident, repr(body))
                with client.websocket_connect('/api/events', headers=self.headers) as socket:
                    event = socket.receive_json()
                    self.assertFalse(event['budget']['live_enabled'])
                    self.assertNotIn(ident, repr(event))


if __name__ == '__main__': unittest.main()
