import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.cloud_dashboard.budget import _LIVE_CONSENT  # Trusted offline fixtures only.
from santa.audio.cloud_isolated import IsolatedFish, IsolatedLLM, _child, LLM_URL, FISH_URL
from santa.audio.cloud_runtime import Limits, make_providers
from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.cloud_dashboard.live_budget import LiveLimits
from santa.dialogue.groq import Config, PROMPT, serialize_request
from santa.tts.fish_audio import MODEL_ID, VOICE_ID


class LiveBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = BudgetLedger(Path(self.tmp.name) / 'ledger.sqlite3')
        self.ids = {provider: self.ledger.authorize(scope='live', provider=provider, requests=1,
                    input_units=100000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT) for provider in ('stt', 'llm', 'tts')}
        self.limits = LiveLimits(self.ledger, self.ids)

    def tearDown(self): self.tmp.cleanup()

    def test_mock_scope_cannot_authorize_live(self):
        mock_id = self.ledger.authorize(scope='mock', provider='stt', requests=1, input_units=1000,
                                        output_units=10, confirmed=True, _consent=_LIVE_CONSENT)
        with self.assertRaises(BudgetError): LiveLimits(self.ledger, {**self.ids, 'stt': mock_id})

    def test_unavailable_ledger_stops_before_worker(self):
        engine = IsolatedFish('fake', VOICE_ID, MODEL_ID, self.limits)
        engine._worker.run = Mock()
        self.ledger.path.unlink()
        with self.assertRaises(BudgetError): engine.synthesize('Hello', cancel=threading.Event())
        engine._worker.run.assert_not_called()

    def test_factory_requires_live_limits(self):
        limits = Limits(stt_requests=1, stt_seconds=1, stt_billed=10, llm_requests=1,
                        llm_input_bytes=1000, llm_output_tokens=512, tts_requests=1, tts_characters=100)
        with self.assertRaisesRegex(RuntimeError, 'Durable'): make_providers(limits, 'key', VOICE_ID, MODEL_ID)

    def test_llm_accounts_serialized_request_and_token_usage(self):
        engine = IsolatedLLM(Config('fake'), self.limits)
        history = [{'role': 'user', 'content': 'My colour is blue.'}, {'role': 'assistant', 'content': 'Lovely!'}]
        engine._history = list(history)
        result = SimpleNamespace(input_tokens=123, output_tokens=20, reasoning_tokens=3)
        engine._worker.run = Mock(return_value=(result, history))
        engine.respond('Hello Olaf', cancel=threading.Event())
        body = serialize_request(engine.config, [{'role': 'system', 'content': PROMPT}, *history,
                                               {'role': 'user', 'content': 'Hello Olaf'}])
        status = self.ledger.status(self.ids['llm'])
        self.assertEqual(status['used_input'], len(body))
        self.assertEqual(status['used_output'], 512)
        self.assertEqual((status['reported_input_tokens'], status['reported_output_tokens'],
                          status['reported_reasoning_tokens']), (123, 20, 3))
        con = sqlite3.connect(self.ledger.path)
        try:
            self.assertEqual(con.execute('SELECT input_tokens,output_tokens,reasoning_tokens FROM usage').fetchone(), (123,20,3))
        finally: con.close()
        engine.reset()
        with self.assertRaises(BudgetError): engine.respond('Hello again', cancel=threading.Event())
        engine._worker.run.assert_called_once()

    def test_buffered_fish_counts_characters_and_bytes_before_worker(self):
        engine = IsolatedFish('fake', VOICE_ID, MODEL_ID, self.limits)
        def worker(*args, **kwargs):
            state = self.ledger.status(self.ids['tts'])
            self.assertEqual((state['used_requests'], state['used_input'], state['used_output']), (1, 5, 6))
            return SimpleNamespace(wav=b'fake'), []
        engine._worker.run = Mock(side_effect=worker)
        engine.synthesize('Café!', cancel=threading.Event())
        with self.assertRaises(BudgetError): engine.synthesize('Hello', cancel=threading.Event())
        engine._worker.run.assert_called_once()

    def test_simultaneous_fish_call_does_not_double_reserve(self):
        engine = IsolatedFish('fake', VOICE_ID, MODEL_ID, self.limits)
        entered, release = threading.Event(), threading.Event()
        def worker(*args, **kwargs):
            entered.set(); release.wait(2)
            return SimpleNamespace(wav=b'fake'), []
        engine._worker.run = Mock(side_effect=worker)
        thread = threading.Thread(target=lambda: engine.synthesize('Hello', cancel=threading.Event()))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            with self.assertRaisesRegex(RuntimeError, 'already active'):
                engine.synthesize('Hello', cancel=threading.Event())
        finally:
            release.set(); thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.ledger.status(self.ids['tts'])['used_requests'], 1)

    def test_llm_cancelled_before_reservation(self):
        engine = IsolatedLLM(Config('fake'), self.limits)
        cancel = threading.Event(); cancel.set()
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            engine.respond('Hello', cancel=cancel)
        self.assertEqual(self.ledger.status(self.ids['llm'])['used_requests'], 0)

    def test_llm_interruption_keeps_reservation_without_usage(self):
        engine = IsolatedLLM(Config('fake'), self.limits)
        engine._worker.run = Mock(side_effect=TimeoutError('simulated interruption'))
        with self.assertRaises(TimeoutError): engine.respond('Hello', cancel=threading.Event())
        status = BudgetLedger(self.ledger.path).status(self.ids['llm'])
        self.assertEqual(status['used_requests'], 1)
        self.assertEqual(status['used_output'], 512)
        self.assertIsNone(status['reported_output_tokens'])
        with self.assertRaises(BudgetError): engine.respond('Hello', cancel=threading.Event())
        engine._worker.run.assert_called_once()

    def test_worker_start_failure_keeps_reserved_attempt(self):
        engine = IsolatedFish('fake', VOICE_ID, MODEL_ID, self.limits)
        engine._worker.run = Mock(side_effect=OSError('synthetic startup failure'))
        with self.assertRaises(OSError): engine.synthesize('Hello', cancel=threading.Event())
        self.assertEqual(self.ledger.status(self.ids['tts'])['used_requests'], 1)

    def test_live_network_transports_refuse_remote_without_submission(self):
        from santa.stt.groq import _open as stt_open
        from santa.dialogue.groq import _open as llm_open
        from santa.tts.fish_audio import _open as fish_open
        with patch('urllib.request.build_opener') as opener:
            for call, url in ((stt_open, 'https://api.groq.com/openai/v1/audio/transcriptions'),
                              (llm_open, 'https://api.groq.com/openai/v1/chat/completions'),
                              (fish_open, 'https://api.fish.audio/v1/tts')):
                with self.assertRaisesRegex(RuntimeError, 'disabled'):
                    call(urllib.request.Request(url), timeout=1)
            opener.assert_not_called()

    def test_bound_transport_rejects_mismatch_and_replay_before_open(self):
        from santa.cloud_dashboard.bound_transport import BoundOpener
        endpoint = 'http://127.0.0.1:8765/fixture'
        body = serialize_request(Config('fake'), [{'role':'system','content':PROMPT}, {'role':'user','content':'Hello'}])
        capability = self.ledger.reserve_bound(self.ids['llm'], provider='llm', input_units=len(body),
            output_units=512, payload=endpoint.encode() + b'\0' + body)
        binding = (str(self.ledger.path), capability, self.ledger.timeout_seconds)
        opener = BoundOpener(binding, 'llm', endpoint)
        with patch('urllib.request.build_opener') as build:
            with self.assertRaises(RuntimeError):
                opener(urllib.request.Request(endpoint, data=b'different', method='POST', headers={'Content-Type':'application/json'}), 1)
            build.assert_not_called()
            request = urllib.request.Request(endpoint, data=body, method='POST', headers={'Content-Type':'application/json'})
            opener(request, 1)
            self.assertEqual(build.call_count, 1)
            with self.assertRaises(BudgetError): opener(request, 1)
            self.assertEqual(build.call_count, 1)

    def test_remote_transport_requires_explicit_permit_and_one_use_capability(self):
        from santa.cloud_dashboard.bound_transport import BoundOpener
        endpoint = 'https://api.groq.com/openai/v1/chat/completions'
        body = serialize_request(Config('fake'), [{'role':'system','content':PROMPT}, {'role':'user','content':'Hello'}])
        capability = self.ledger.reserve_bound(self.ids['llm'], provider='llm', input_units=len(body),
            output_units=512, payload=endpoint.encode() + b'\0' + body)
        binding = (str(self.ledger.path), capability, self.ledger.timeout_seconds)
        request = urllib.request.Request(endpoint, data=body, method='POST', headers={'Content-Type':'application/json'})
        with patch('urllib.request.build_opener') as build:
            blocked = BoundOpener(binding, 'llm', endpoint)
            with self.assertRaises(RuntimeError): blocked(request, 1)
            build.assert_not_called()
            enabled = BoundOpener((*binding, True), 'llm', endpoint)
            with self.assertRaises(RuntimeError): enabled(urllib.request.Request(endpoint + '?other', data=body), 1)
            with self.assertRaises(RuntimeError): enabled(urllib.request.Request(endpoint, data=b'mismatch', headers={'Content-Type':'application/json'}), 1)
            build.assert_not_called()
            enabled(request, 1)
            with self.assertRaises(BudgetError): enabled(request, 1)
            self.assertEqual(build.call_count, 1)

    def test_fish_rejects_duplicate_json_before_claim_or_network(self):
        from santa.cloud_dashboard.bound_transport import BoundOpener
        endpoint = 'https://api.fish.audio/v1/tts'
        cap = self.limits.reserve_fish('Hello!', VOICE_ID, MODEL_ID, streaming=False, endpoint=endpoint)
        binding = (str(self.ledger.path), cap, self.ledger.timeout_seconds, True)
        body = ('{"text":"Other","text":"Hello!","reference_id":"' + VOICE_ID + '","format":"wav"}').encode()
        request = urllib.request.Request(endpoint, data=body, method='POST',
                  headers={'Content-Type': 'application/json', 'model': MODEL_ID})
        with patch('urllib.request.build_opener') as build:
            with self.assertRaises(RuntimeError): BoundOpener(binding, 'tts', endpoint)(request, 1)
            build.assert_not_called()
        db = sqlite3.connect(self.ledger.path)
        try: self.assertEqual(db.execute('SELECT claimed FROM request_bindings').fetchone()[0], 0)
        finally: db.close()

    def test_real_clients_use_bound_transport_with_mocked_remote_io(self):
        import io, wave
        from santa.audio.wav_pcm import wav_from_pcm
        from santa.stt.cancellable_worker import _request_process
        from santa.stt.groq import GroqSTTConfig
        from santa.dialogue.groq import URL
        from santa.tts.fish_audio import ENDPOINT
        raw_wav = wav_from_pcm(b'\0\0' * 16000)
        stt = GroqSTTConfig('fake')
        endpoint = 'https://api.groq.com/openai/v1/audio/transcriptions'
        stt_cap = self.limits.stt.reserve_audio(raw_wav, stt, endpoint)
        binding = lambda cap: (str(self.ledger.path), cap, self.ledger.timeout_seconds, True)
        sender = Mock()
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(b'{"text":"Hello Olaf"}')
            _request_process(sender, stt, raw_wav, endpoint, binding(stt_cap))
            self.assertEqual(sender.send.call_args.args[0][0], 'ok')
            self.assertEqual(build.call_count, 1)
        config = Config('fake')
        body = serialize_request(config, [{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': 'Hello'}])
        llm_cap = self.limits.reserve_llm_request(body, 512, URL)
        event = {'choices': [{'delta': {'content': 'Hello, my friend!'}, 'finish_reason': 'stop'}]}
        response = b'data: ' + json.dumps(event).encode() + b'\n\ndata: [DONE]\n\n'
        sender = Mock()
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(response)
            _child(sender, 'llm', config, 'Hello', [], binding(llm_cap), URL)
            self.assertEqual(sender.send.call_args.args[0][0], 'ok')
            self.assertEqual(build.call_count, 1)
        output = io.BytesIO()
        with wave.open(output, 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
            audio.writeframes(b'\0\0' * 1600)
        tts_cap = self.limits.reserve_fish('Hello!', VOICE_ID, MODEL_ID, streaming=False, endpoint=ENDPOINT)
        sender = Mock()
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(output.getvalue())
            _child(sender, 'tts', ('fake', VOICE_ID, MODEL_ID), 'Hello!', [], binding(tts_cap), ENDPOINT)
            self.assertEqual(sender.send.call_args.args[0][0], 'ok')
            self.assertEqual(build.call_count, 1)

    def test_buffered_child_does_not_claim_before_provider_submits(self):
        capability = self.limits.reserve_fish('Hello', VOICE_ID, MODEL_ID, streaming=False, endpoint=FISH_URL)
        binding = (str(self.ledger.path), capability, self.ledger.timeout_seconds)
        pipe = Mock(); client = Mock(); client.synthesize.return_value = SimpleNamespace(wav=b'fixture')
        with patch('santa.audio.cloud_isolated.FishAudioClient', return_value=client):
            _child(pipe, 'tts', ('fake', VOICE_ID, MODEL_ID), 'Hello', [], binding)
            client.synthesize.assert_called_once_with('Hello')
        con = sqlite3.connect(self.ledger.path)
        try: self.assertEqual(con.execute('SELECT claimed FROM request_bindings').fetchone(), (0,))
        finally: con.close()

    def test_llm_child_does_not_claim_before_provider_submits(self):
        config = Config('fake'); history = [{'role': 'user', 'content': 'Blue'}]
        body = serialize_request(config, [{'role': 'system', 'content': PROMPT}, *history,
                                          {'role': 'user', 'content': 'Hello'}])
        capability = self.limits.reserve_llm_request(body, 512, LLM_URL)
        binding = (str(self.ledger.path), capability, self.ledger.timeout_seconds)
        pipe, session = Mock(), Mock()
        session.history = []
        with patch('santa.audio.cloud_isolated.Session', return_value=session):
            _child(pipe, 'llm', config, 'Hello', history, binding)
            session.respond.assert_called_once_with('Hello')
        con = sqlite3.connect(self.ledger.path)
        try: self.assertEqual(con.execute('SELECT claimed FROM request_bindings').fetchone(), (0,))
        finally: con.close()


if __name__ == '__main__': unittest.main()
