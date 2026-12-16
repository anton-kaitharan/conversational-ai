"""Process cancellation checks use loopback HTTP only."""

import http.server
import select
import socket
import sqlite3
import sys
import threading
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.cloud_dashboard.budget import _LIVE_CONSENT  # Trusted offline fixtures only.
from santa.audio.cloud_owner import CloudResources
from santa.audio.cloud_session import CloudAudioSession, State
from santa.stt.cancellable_worker import CancellableSTTWorker
from santa.stt.groq import Budget, GroqSTTConfig, GroqSTTError, wav_from_pcm


class CancellableTests(unittest.TestCase):
    def setUp(self):
        self.wav = wav_from_pcm(b"\0\0" * 16000)
        self.entered, self.closed = threading.Event(), threading.Event()
        self.release = threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/read":
                    self.send_response(200)
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    self.wfile.flush()
                if self.path == "/close":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                if self.path == "/success":
                    body = b'{"text":"Hello"}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                outer.entered.set()
                readable, _, _ = select.select([self.connection], [], [], 4)
                if readable:
                    try:
                        if self.connection.recv(1, socket.MSG_PEEK) == b"":
                            outer.closed.set()
                    except OSError:
                        outer.closed.set()

            def log_message(self, *_args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def engine(self, path, timeout=4):
        return CancellableSTTWorker(GroqSTTConfig("fake", timeout=2), Budget(10, 10, 100),
                                    endpoint=f"http://127.0.0.1:{self.server.server_port}{path}",
                                    total_timeout=timeout)

    def test_before_send_does_not_start_process_or_consume_budget(self):
        engine = self.engine("/read")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaisesRegex(GroqSTTError, "cancelled"):
            engine.transcribe(self.wav, cancel=cancel)
        self.assertEqual(engine.budget.requests, 0)
        self.assertIsNone(engine._process)

    def test_live_ledger_reserves_once_before_loopback_submission(self):
        from santa.cloud_dashboard.budget import BudgetLedger, BudgetError
        from santa.cloud_dashboard.live_budget import LiveSTTBudget
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'limits.sqlite3')
            ident = ledger.authorize(scope='live', provider='stt', requests=1, input_units=1000,
                                     output_units=10, confirmed=True, _consent=_LIVE_CONSENT)
            worker = CancellableSTTWorker(GroqSTTConfig('fake', timeout=2), LiveSTTBudget(ledger, ident),
                endpoint=f'http://127.0.0.1:{self.server.server_port}/success', total_timeout=4)
            result = worker.transcribe(self.wav, cancel=threading.Event())
            self.assertEqual(result.text, 'Hello')
            self.assertEqual(ledger.status(ident)['used_input'], 1000)
            self.assertEqual(ledger.status(ident)['used_output'], 10)
            con = sqlite3.connect(ledger.path)
            try: self.assertEqual(con.execute('SELECT claimed FROM request_bindings').fetchone(), (1,))
            finally: con.close()
            with self.assertRaises(BudgetError): worker.transcribe(self.wav, cancel=threading.Event())
            self.assertEqual(ledger.status(ident)['used_requests'], 1)

    def test_cancel_during_header_wait_and_blocked_body_read(self):
        for path in ("/headers", "/read"):
            with self.subTest(path=path):
                self.entered.clear()
                self.closed.clear()
                engine = self.engine(path)
                cancel = threading.Event()
                result = []
                def run():
                    try:
                        engine.transcribe(self.wav, cancel=cancel)
                    except GroqSTTError as exc:
                        result.append(str(exc))
                thread = threading.Thread(target=run)
                thread.start()
                self.assertTrue(self.entered.wait(8))
                started = time.monotonic()
                cancel.set()
                thread.join(3)
                latency = time.monotonic() - started
                self.assertFalse(thread.is_alive())
                self.assertLess(latency, 3)
                self.assertIn("cancelled", result[0])
                self.assertTrue(self.closed.wait(2))
                self.assertIsNone(engine._process)
                print(f"Cancellation {path}: {latency:.3f}s, loopback socket closed, "
                      f"sampled parent+worker peak {engine.peak_combined_mib} MiB")

    def test_timeout_and_unexpected_close_cleanup(self):
        for path, timeout in (("/headers", 1), ("/close", 4)):
            with self.subTest(path=path):
                self.entered.clear()
                engine = self.engine(path, timeout)
                with self.assertRaises(GroqSTTError):
                    engine.transcribe(self.wav, cancel=threading.Event())
                self.assertIsNone(engine._process)

    def test_success_and_repeated_stop_restart(self):
        engine = self.engine("/success")
        for _ in range(5):
            self.assertEqual(engine.transcribe(self.wav, cancel=threading.Event()).text, "Hello")
            self.assertIsNone(engine._process)
        self.assertEqual(engine.budget.requests, 5)

    def test_resource_owners_cancel_before_closing_devices(self):
        session = CloudAudioSession()
        old = session.start()
        session.state = State.TRANSCRIBING
        capture = Mock()
        playback = Mock()
        owner = CloudResources(session, stop_capture=capture, stop_playback=playback)
        owner.stop()
        self.assertFalse(session.current(old))
        self.assertFalse(session.advance(old, State.TRANSCRIBING, State.THINKING))
        playback.assert_called_once()
        capture.assert_called_once()
        self.assertNotEqual(session.start(), old)

    def test_reset_invalidates_processing_and_prevents_new_tts(self):
        session = CloudAudioSession()
        old = session.start()
        session.state = State.TRANSCRIBING
        playback = Mock()
        owner = CloudResources(session, stop_capture=Mock(), stop_playback=playback)
        new = owner.reset()
        self.assertFalse(session.current(old))
        self.assertFalse(session.advance(old, State.TRANSCRIBING, State.THINKING))
        self.assertFalse(session.advance(old, State.SYNTHESIZING, State.SPEAKING))
        self.assertTrue(session.current(new))
        playback.assert_called_once()

    def test_only_one_active_worker_and_immediate_restart(self):
        engine = self.engine("/headers")
        cancel = threading.Event()
        errors = []
        def run():
            try:
                engine.transcribe(self.wav, cancel=cancel)
            except GroqSTTError as exc:
                errors.append(str(exc))
        first = threading.Thread(target=run)
        first.start()
        self.assertTrue(self.entered.wait(8))
        with self.assertRaisesRegex(GroqSTTError, "already active"):
            engine.transcribe(self.wav, cancel=threading.Event())
        cancel.set()
        first.join(3)
        self.assertFalse(first.is_alive())
        self.assertIsNone(engine._process)
        engine.endpoint = f"http://127.0.0.1:{self.server.server_port}/success"
        self.assertEqual(engine.transcribe(self.wav, cancel=threading.Event()).text, "Hello")
        self.assertIsNone(engine._process)


if __name__ == "__main__":
    unittest.main()
