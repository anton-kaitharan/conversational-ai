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

    def test_buffered_child_claims_once_and_rejects_payload_mismatch(self):
        capability = self.limits.reserve_fish('Hello', VOICE_ID, MODEL_ID, streaming=False, endpoint=FISH_URL)
        binding = (str(self.ledger.path), capability, self.ledger.timeout_seconds)
        pipe = Mock(); client = Mock(); client.synthesize.return_value = SimpleNamespace(wav=b'fixture')
        with patch('santa.audio.cloud_isolated.FishAudioClient', return_value=client):
            _child(pipe, 'tts', ('fake', VOICE_ID, MODEL_ID), 'Different', [], binding)
            client.synthesize.assert_not_called()
            _child(pipe, 'tts', ('fake', VOICE_ID, MODEL_ID), 'Hello', [], binding)
            client.synthesize.assert_called_once_with('Hello')
            _child(pipe, 'tts', ('fake', VOICE_ID, MODEL_ID), 'Hello', [], binding)
            client.synthesize.assert_called_once()

    def test_llm_child_claims_serialized_request_once(self):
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
            _child(pipe, 'llm', config, 'Hello', history, binding)
            session.respond.assert_called_once()


if __name__ == '__main__': unittest.main()
