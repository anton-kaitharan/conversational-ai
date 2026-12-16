import concurrent.futures
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.cloud_dashboard.budget import _LIVE_CONSENT  # Trusted offline fixtures only.
from santa.cloud_dashboard.budget import BudgetError, BudgetLedger, RequestCapability
from santa.cloud_dashboard.controller import mock_providers
from santa.audio.wav_pcm import wav_from_pcm


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'usage.sqlite3'
        self.ledger = BudgetLedger(self.path)

    def tearDown(self): self.temp.cleanup()

    def allow(self, provider='tts', requests=2, inputs=50, outputs=0, scope='mock'):
        return self.ledger.authorize(scope=scope, provider=provider, requests=requests,
                                     input_units=inputs, output_units=outputs, confirmed=True, _consent=_LIVE_CONSENT)

    def test_explicit_authorization_and_missing_fail_closed(self):
        with self.assertRaises(BudgetError):
            self.ledger.authorize(scope='mock', provider='tts', requests=1, input_units=10, output_units=0)
        self.assertFalse(self.path.exists())
        with self.assertRaises(BudgetError):
            self.ledger.reserve('a'*32, scope='mock', provider='tts', input_units=1, output_units=0)
        self.assertFalse(self.path.exists())

    def test_live_authorization_requires_interactive_consent(self):
        args = dict(provider='tts', requests=1, input_units=10, output_units=20)
        with self.assertRaises(BudgetError):
            self.ledger.authorize(scope='live', confirmed=True, **args)
        with patch('sys.stdin.isatty', return_value=False):
            with self.assertRaises(BudgetError): self.ledger.authorize_live_interactive(**args)
        with patch('sys.stdin.isatty', return_value=True), patch('builtins.input', return_value='no'):
            with self.assertRaises(BudgetError): self.ledger.authorize_live_interactive(**args)
        self.assertFalse(self.path.exists())
        with patch('sys.stdin.isatty', return_value=True), patch('builtins.input', return_value='AUTHORIZE LIVE'):
            ident = self.ledger.authorize_live_interactive(**args)
        self.assertEqual(self.ledger.status(ident)['scope'], 'live')

    def test_restart_and_failed_request_remain_reserved(self):
        ident = self.allow(requests=1)
        self.ledger.reserve(ident, scope='mock', provider='tts', input_units=10, output_units=0)
        restarted = BudgetLedger(self.path)
        self.assertEqual(restarted.status(ident)['used_requests'], 1)
        with self.assertRaises(BudgetError):
            restarted.reserve(ident, scope='mock', provider='tts', input_units=1, output_units=0)
        self.assertEqual(restarted.status(ident)['used_input'], 10)

    def test_interrupted_operation_does_not_refund(self):
        ident = self.allow(requests=1)
        def interrupted():
            self.ledger.reserve(ident, scope='mock', provider='tts', input_units=7, output_units=0)
            raise TimeoutError('simulated post-reservation failure')
        with self.assertRaises(TimeoutError): interrupted()
        with self.assertRaises(BudgetError):
            self.ledger.reserve(ident, scope='mock', provider='tts', input_units=1, output_units=0)
        self.assertEqual(BudgetLedger(self.path).status(ident)['used_input'], 7)

    def test_concurrent_reservations_never_overspend(self):
        ident = self.allow(requests=5, inputs=50)
        def reserve(_):
            try:
                BudgetLedger(self.path).reserve(ident, scope='mock', provider='tts', input_units=10, output_units=0)
                return True
            except BudgetError: return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            result = list(pool.map(reserve, range(24)))
        self.assertEqual(sum(result), 5)
        self.assertEqual(self.ledger.status(ident)['used_input'], 50)

    def test_scope_and_provider_are_isolated(self):
        ident = self.allow(scope='live', outputs=50)
        with self.assertRaises(BudgetError):
            self.ledger.reserve(ident, scope='mock', provider='tts', input_units=1, output_units=0)
        with self.assertRaises(BudgetError):
            self.ledger.reserve(ident, scope='live', provider='llm', input_units=1, output_units=0)
        self.assertEqual(self.ledger.status(ident)['used_requests'], 0)

    def test_reservation_is_atomic_between_processes(self):
        ident = self.allow(requests=3, inputs=30)
        code = ("import sys; from pathlib import Path; sys.path.insert(0,'src'); "
                "from santa.cloud_dashboard.budget import BudgetLedger,BudgetError; "
                "ledger=BudgetLedger(Path(sys.argv[1])); "
                "ledger.reserve(sys.argv[2],scope='mock',provider='tts',input_units=10,output_units=0)")
        root = Path(__file__).resolve().parents[1]
        workers = [subprocess.Popen([sys.executable, '-c', code, str(self.path), ident], cwd=root,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(8)]
        exits = [worker.wait(timeout=20) for worker in workers]
        self.assertEqual(exits.count(0), 3)
        self.assertEqual(self.ledger.status(ident)['used_requests'], 3)

    def test_mock_provider_boundaries_and_exhaustion(self):
        ids = {'stt': self.allow('stt', 1, 2000, 10), 'llm': self.allow('llm', 1, 100, 512),
               'tts': self.allow('tts', 1, 100, 0)}
        stt, llm, tts, _ = mock_providers(ledger=self.ledger, allowances=ids)
        cancel = threading.Event()
        transcript = stt.transcribe(wav_from_pcm(b'\x00\x00' * 16000), cancel=cancel)
        reply = llm.respond(transcript.text, cancel=cancel)
        tts.synthesize(reply.text, cancel=cancel)
        self.assertEqual(self.ledger.status(ids['stt'])['used_output'], 10)
        self.assertEqual(self.ledger.status(ids['llm'])['used_output'], 512)
        with self.assertRaises(BudgetError): tts.synthesize(reply.text, cancel=cancel)

    def test_cancel_before_request_does_not_reserve(self):
        ident = self.allow()
        _, _, tts, _ = mock_providers(ledger=self.ledger, allowances={'tts': ident})
        cancel = threading.Event(); cancel.set()
        with self.assertRaises(RuntimeError): tts.synthesize('Hello', cancel=cancel)
        self.assertEqual(self.ledger.status(ident)['used_requests'], 0)

    def test_corrupt_ledger_fails_closed(self):
        self.path.write_bytes(b'not a database')
        with self.assertRaises(BudgetError): self.ledger.reserve('a'*32, scope='mock', provider='tts', input_units=1, output_units=0)

    def test_locked_ledger_fails_closed(self):
        ident = self.allow()
        held = sqlite3.connect(self.path, isolation_level=None)
        try:
            held.execute('BEGIN IMMEDIATE')
            with self.assertRaises(BudgetError):
                BudgetLedger(self.path, timeout_seconds=.05).reserve(ident, scope='mock', provider='tts',
                                                                    input_units=1, output_units=0)
        finally:
            held.rollback(); held.close()
        self.assertEqual(self.ledger.status(ident)['used_requests'], 0)

    def test_schema_contains_only_operational_metadata(self):
        self.allow()
        con = sqlite3.connect(self.path)
        try:
            names = [r[1] for table in ('allowances', 'reservations') for r in con.execute('PRAGMA table_info(' + table + ')')]
        finally:
            con.close()
        self.assertFalse({'text', 'transcript', 'audio', 'prompt', 'response'}.intersection(names))

    def test_mock_text_is_not_written_to_database(self):
        ident = self.allow(inputs=100)
        _, _, tts, _ = mock_providers(ledger=self.ledger, allowances={'tts': ident})
        tts.synthesize('PRIVATE_TEST_SENTINEL_PHRASE', cancel=threading.Event())
        self.assertNotIn(b'PRIVATE_TEST_SENTINEL_PHRASE', self.path.read_bytes())

    def test_bound_capability_is_one_use_and_payload_specific(self):
        ident = self.allow(scope='live', outputs=50)
        capability = self.ledger.reserve_bound(ident, provider='tts', input_units=5, output_units=5,
                                               payload=b'private words')
        with self.assertRaises(BudgetError): self.ledger.claim_bound(capability, provider='tts', payload=b'other')
        with self.assertRaises(BudgetError): self.ledger.claim_bound(capability, provider='llm', payload=b'private words')
        with self.assertRaises(BudgetError): self.ledger.claim_bound(RequestCapability(capability.reservation_id, b'x'*32), provider='tts', payload=b'private words')
        self.ledger.claim_bound(capability, provider='tts', payload=b'private words')
        with self.assertRaises(BudgetError): self.ledger.claim_bound(capability, provider='tts', payload=b'private words')
        self.assertNotIn(b'private words', self.path.read_bytes())

    def test_concurrent_capability_claim_is_single_use(self):
        ident = self.allow(scope='live', outputs=50)
        capability = self.ledger.reserve_bound(ident, provider='tts', input_units=5, output_units=5, payload=b'hello')
        def claim(_):
            try:
                BudgetLedger(self.path).claim_bound(capability, provider='tts', payload=b'hello')
                return True
            except BudgetError: return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(claim, range(16))), 1)

    def test_concurrent_capability_claim_across_processes(self):
        ident = self.allow(scope='live', outputs=50)
        capability = self.ledger.reserve_bound(ident, provider='tts', input_units=5, output_units=5, payload=b'hello')
        code = ("import sys; from pathlib import Path; sys.path.insert(0,'src'); "
                "from santa.cloud_dashboard.budget import BudgetLedger,RequestCapability; "
                "c=RequestCapability(sys.argv[2],bytes.fromhex(sys.stdin.readline().strip())); "
                "BudgetLedger(Path(sys.argv[1])).claim_bound(c,provider='tts',payload=b'hello')")
        root = Path(__file__).resolve().parents[1]
        workers = [subprocess.Popen([sys.executable, '-c', code, str(self.path), capability.reservation_id],
                                    cwd=root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, text=True) for _ in range(6)]
        for worker in workers:
            worker.stdin.write(capability.secret.hex() + '\n'); worker.stdin.close()
        self.assertEqual(sum(worker.wait(timeout=20) == 0 for worker in workers), 1)

    def test_mock_allowance_cannot_create_live_capability(self):
        ident = self.allow(scope='mock')
        with self.assertRaises(BudgetError):
            self.ledger.reserve_bound(ident, provider='tts', input_units=5, output_units=5, payload=b'hello')


if __name__ == '__main__': unittest.main()
