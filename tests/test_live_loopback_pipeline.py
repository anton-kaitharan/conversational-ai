"""End-to-end isolated providers against loopback fixtures only."""
import io
import json
import sys
import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.audio.cloud_isolated import IsolatedFish, IsolatedLLM
from santa.cloud_dashboard.budget import BudgetLedger, _LIVE_CONSENT
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.api import create_app
from fastapi.testclient import TestClient
from santa.cloud_dashboard.live_budget import LiveLimits
from santa.dialogue.groq import Config
from santa.stt.cancellable_worker import CancellableSTTWorker
from santa.stt.groq import GroqSTTConfig, GroqSTTError
from santa.tts.fish_audio import MODEL_ID, VOICE_ID
from test_cloud_dashboard_api import FakeMic, wait_for


class Handler(BaseHTTPRequestHandler):
    requests = []
    entered = threading.Event()
    release = threading.Event()

    def log_message(self, *_): pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        self.requests.append((self.path, data))
        if self.path == '/stall':
            self.entered.set()
            self.release.wait(5)
            return
        if self.path == '/redirect':
            self.send_response(307)
            self.send_header('Location', '/stt')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path == '/stt':
            body = b'{"text":"Hello Olaf"}'
        elif self.path == '/llm':
            event = {'choices': [{'delta': {'content': 'Hello, my friend!'}, 'finish_reason': 'stop'}]}
            body = b'data: ' + json.dumps(event).encode() + b'\n\ndata: [DONE]\n\n'
        elif self.path == '/tts':
            output = io.BytesIO()
            with wave.open(output, 'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
                wav.writeframes(b'\0\0' * 1600)
            body = output.getvalue()
        elif self.path == '/pcm':
            body = b'\0\0' * 4410
        else:
            self.send_error(404); return
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Playback:
    def play(self, wav, *, cancel):
        import time
        return time.monotonic()
    def stop(self): pass


class LiveLoopbackPipelineTests(unittest.TestCase):
    def test_experimental_streaming_tts_claims_exact_pcm_request(self):
        from santa.tts.fish_streaming import _fetch
        import queue, sqlite3
        Handler.requests = []
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                ledger = BudgetLedger(Path(directory) / 'ledger.sqlite3')
                ids = {name: ledger.authorize(scope='live', provider=name, requests=1,
                       input_units=100000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT)
                       for name in ('stt', 'llm', 'tts')}
                limits = LiveLimits(ledger, ids)
                endpoint = f'http://127.0.0.1:{server.server_port}/pcm'
                text = 'Hello, my friend!'
                capability = limits.reserve_fish(text, VOICE_ID, MODEL_ID, streaming=True, endpoint=endpoint)
                binding = (str(ledger.path), capability, ledger.timeout_seconds, False)
                events = queue.Queue()
                _fetch(events, 'fake', VOICE_ID, text, endpoint, binding)
                request = json.loads(Handler.requests[0][1])
                self.assertEqual(request, {'text': text, 'reference_id': VOICE_ID,
                                           'format': 'pcm', 'sample_rate': 44100})
                delivered = list(events.queue)
                self.assertEqual(delivered[-1][0], 'done')
                self.assertTrue(delivered[:-1])
                self.assertTrue(all(kind == 'audio' for kind, _ in delivered[:-1]))
                self.assertEqual(sum(len(chunk[1]) for kind, chunk in delivered[:-1]), 8820)
                db = sqlite3.connect(ledger.path)
                try:
                    self.assertEqual(db.execute('SELECT claimed FROM request_bindings').fetchone(), (1,))
                finally:
                    db.close()
                self.assertEqual(ledger.status(ids['tts'])['used_requests'], 1)
        finally:
            server.shutdown(); server.server_close(); thread.join(2)

    def test_redirect_is_not_followed_or_retried(self):
        from santa.audio.wav_pcm import wav_from_pcm
        Handler.requests = []
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'ledger.sqlite3')
            ids = {name: ledger.authorize(scope='live', provider=name, requests=1,
                   input_units=100000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT)
                   for name in ('stt', 'llm', 'tts')}
            limits = LiveLimits(ledger, ids)
            worker = CancellableSTTWorker(GroqSTTConfig('fake'), limits.stt,
                       endpoint=f'http://127.0.0.1:{server.server_port}/redirect')
            try:
                with self.assertRaises(GroqSTTError):
                    worker.transcribe(wav_from_pcm(b'\0\0' * 16000), cancel=threading.Event())
                self.assertEqual([path for path, _ in Handler.requests], ['/redirect'])
                self.assertEqual(ledger.status(ids['stt'])['used_requests'], 1)
            finally: server.shutdown(); server.server_close(); thread.join(2)

    def test_llm_and_buffered_tts_cancellation_reaps_loopback_workers(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        endpoint = f'http://127.0.0.1:{server.server_port}/stall'
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'ledger.sqlite3')
            ids = {name: ledger.authorize(scope='live', provider=name, requests=1,
                   input_units=100000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT)
                   for name in ('stt', 'llm', 'tts')}
            limits = LiveLimits(ledger, ids)
            try:
                for kind in ('llm', 'tts'):
                    Handler.entered.clear(); Handler.release.clear()
                    engine = (IsolatedLLM(Config('fake'), limits, endpoint=endpoint) if kind == 'llm' else
                              IsolatedFish('fake', VOICE_ID, MODEL_ID, limits, endpoint=endpoint))
                    cancel = threading.Event(); errors = []
                    def run():
                        try:
                            if kind == 'llm': engine.respond('Hello Olaf', cancel=cancel)
                            else: engine.synthesize('Hello, my friend!', cancel=cancel)
                        except Exception as exc: errors.append(type(exc).__name__)
                    worker = threading.Thread(target=run); worker.start()
                    self.assertTrue(Handler.entered.wait(8))
                    cancel.set(); engine.cancel_active(); worker.join(3)
                    self.assertFalse(worker.is_alive())
                    self.assertTrue(errors)
                    self.assertEqual(ledger.status(ids[kind])['used_requests'], 1)
                    self.assertIsNone(engine._worker._previous)
                    Handler.release.set()
            finally:
                Handler.release.set(); server.shutdown(); server.server_close(); thread.join(2)

    def test_dashboard_uses_bound_isolated_provider_requests(self):
        Handler.requests = []
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        root = f'http://127.0.0.1:{server.server_port}'
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'ledger.sqlite3')
            ids = {name: ledger.authorize(scope='live', provider=name, requests=2,
                   input_units=100000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT)
                   for name in ('stt', 'llm', 'tts')}
            limits = LiveLimits(ledger, ids)
            providers = (CancellableSTTWorker(GroqSTTConfig('fake'), limits.stt, endpoint=root + '/stt'),
                         IsolatedLLM(Config('fake'), limits, endpoint=root + '/llm'),
                         IsolatedFish('fake', VOICE_ID, MODEL_ID, limits, endpoint=root + '/tts'), Playback())
            class PacedMic(FakeMic):
                def read_with_diagnostics(self, timeout):
                    import array, time
                    time.sleep(.004)
                    level = .04 if control._life and control._life.state.value == 'CAPTURING' else 0.0
                    block = array.array('f', [level] * 1024)
                    return block, block, {'rms_after_gain': level}
            control = SessionController(capture_factory=PacedMic, live_factory=lambda _: providers,
                                        live_ledger=ledger, live_allowances=ids)
            client = TestClient(create_app(control), base_url='http://testserver')
            try:
                self.assertTrue(control.snapshot()['mock'])
                response = client.post('/api/config', json={'mode': 'live'}, headers={'Origin': 'http://127.0.0.1:3000'})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(control.snapshot()['mock'])
                control.start()
                self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING'))
                import time
                for index in (1, 2):
                    control.capture()
                    self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'CAPTURING'))
                    time.sleep(.04)
                    control.capture()
                    self.assertTrue(wait_for(lambda: control.snapshot()['turns'] == index, timeout=15), control.snapshot()['error'])
                    self.assertTrue(wait_for(lambda: control.snapshot()['state'] == 'LISTENING', timeout=5))
                self.assertEqual([path for path, _ in Handler.requests], ['/stt', '/llm', '/tts'] * 2)
                for name in ids:
                    self.assertEqual(ledger.status(ids[name])['used_requests'], 2)
                import sqlite3
                db = sqlite3.connect(ledger.path)
                try:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM request_bindings WHERE claimed=1').fetchone()[0], 6)
                finally: db.close()
                self.assertIn(b'whisper-large-v3-turbo', Handler.requests[0][1])
                self.assertEqual(json.loads(Handler.requests[1][1])['model'], 'openai/gpt-oss-20b')
                self.assertEqual(json.loads(Handler.requests[2][1])['format'], 'wav')
                self.assertGreater(len(json.loads(Handler.requests[4][1])['messages']), 2)
                from santa.audio.wav_pcm import wav_from_pcm
                from santa.cloud_dashboard.budget import BudgetError
                with self.assertRaises(BudgetError):
                    providers[0].transcribe(wav_from_pcm(b'\0\0' * 16000), cancel=threading.Event())
                self.assertEqual(len(Handler.requests), 6)
                peaks = [providers[0].peak_combined_mib, providers[1]._worker.peak_combined_mib,
                         providers[2]._worker.peak_combined_mib]
                print('Loopback provider parent+child sampled peak MiB:', peaks, flush=True)
                control.reset()
                self.assertEqual(control.snapshot()['history'], [])
            finally:
                control.shutdown(); client.close(); server.shutdown(); server.server_close(); thread.join(2)


if __name__ == '__main__': unittest.main()
