"""Local HTTP and synthetic PCM tests for experimental streaming."""

import http.server
import sys
import threading
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.cloud_dashboard.budget import _LIVE_CONSENT  # Trusted offline fixtures only.
from santa.audio.cloud_runtime import Limits
from santa.tts.fish_audio import MODEL_ID, VOICE_ID
from santa.tts.fish_streaming import StreamingFish
from santa.stt.process_memory import peak_working_set_mib


class Output:
    def __init__(self):
        self.data = bytearray()
        self.started = self.stopped = self.closed = self.aborted = False
    def start(self): self.started = True
    def write(self, data):
        self.data.extend(data)
        return False
    def stop(self): self.stopped = True
    def abort(self): self.aborted = True
    def close(self): self.closed = True


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.payload = b"\x01\x00" * 12000
        self.ready = threading.Event()
        outer = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.events.append((self.headers.get("model"), body))
                self.send_response(200)
                self.send_header("Content-Type", "audio/pcm")
                length = len(outer.payload) + (10 if self.path == "/interrupt" else 0)
                self.send_header("Content-Length", str(length))
                self.end_headers()
                outer.ready.set()
                if self.path == "/stall":
                    time.sleep(4)
                    return
                for i in range(0, len(outer.payload), 997):
                    try:
                        self.wfile.write(outer.payload[i:i+997])
                        self.wfile.flush()
                        if self.path == "/delay": time.sleep(.003)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
            def log_message(self, *_args): pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.output = Output()
        self.limits = Limits(stt_requests=1, stt_seconds=1, stt_billed=10,
                             llm_requests=1, llm_input_bytes=10, llm_output_tokens=1,
                             tts_requests=1, tts_characters=20)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(2)

    def make(self, path="/delay"):
        return StreamingFish("fake-key", VOICE_ID, MODEL_ID, self.limits,
                             endpoint=f"http://127.0.0.1:{self.server.server_port}{path}",
                             output_factory=lambda: self.output, buffer_ms=200)

    def test_stream_alignment_buffer_budget_and_drain(self):
        player = self.make()
        before = time.monotonic()
        result = player.synthesize_and_play("Hello", cancel=threading.Event(),
                                            on_start=lambda: True, current=lambda: True)
        self.assertEqual(bytes(self.output.data), self.payload)
        self.assertTrue(self.output.stopped and self.output.closed)
        self.assertEqual(result.duration_seconds, len(self.payload) / 88200)
        self.assertLessEqual(result.peak_buffer_bytes, 88200 * .2 + 4096)
        self.assertGreaterEqual(result.first_playable_seconds, result.first_audio_seconds)
        self.assertEqual(self.limits.tts_used, [1, 5])
        self.assertEqual(self.events[0][0], "s3-pro-free")
        self.assertIn(b'"format": "pcm"', self.events[0][1])
        print(f"Streaming offline: first audio {result.first_audio_seconds:.3f}s, "
              f"playable {result.first_playable_seconds:.3f}s, buffering {result.buffering_seconds:.3f}s, "
              f"handoff {result.handoff-before:.3f}s, peak buffer {result.peak_buffer_bytes} bytes, "
              f"parent peak RAM {peak_working_set_mib()} MiB")

    def test_budget_exhaustion_and_stale_generation(self):
        player = self.make()
        with self.assertRaises(RuntimeError):
            player.synthesize_and_play("Hello", cancel=threading.Event(),
                                       on_start=lambda: True, current=lambda: False)
        self.assertEqual(self.limits.tts_used, [0, 0])
        self.limits.reserve_tts("Hello")
        with self.assertRaises(RuntimeError):
            player.synthesize_and_play("Hello", cancel=threading.Event(),
                                       on_start=lambda: True, current=lambda: True)
        self.assertFalse(self.events)

    def test_live_ledger_reserves_once_before_stream(self):
        from santa.cloud_dashboard.budget import BudgetLedger, BudgetError
        from santa.cloud_dashboard.live_budget import LiveLimits
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'limits.sqlite3')
            ids = {provider: ledger.authorize(scope='live', provider=provider, requests=1,
                    input_units=10000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT) for provider in ('stt', 'llm', 'tts')}
            self.limits = LiveLimits(ledger, ids)
            player = self.make()
            player.synthesize_and_play('Hello', cancel=threading.Event(), on_start=lambda: True, current=lambda: True)
            with self.assertRaises(BudgetError):
                player.synthesize_and_play('Hello', cancel=threading.Event(), on_start=lambda: True, current=lambda: True)
            self.assertEqual(len(self.events), 1)
            status = ledger.status(ids['tts'])
            self.assertEqual((status['used_requests'], status['used_input'], status['used_output']), (1, 5, 5))

    def test_interrupted_live_ledger_stream_is_not_refunded(self):
        from santa.cloud_dashboard.budget import BudgetLedger, BudgetError
        from santa.cloud_dashboard.live_budget import LiveLimits
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'limits.sqlite3')
            ids = {provider: ledger.authorize(scope='live', provider=provider, requests=1,
                    input_units=10000, output_units=10000, confirmed=True, _consent=_LIVE_CONSENT) for provider in ('stt', 'llm', 'tts')}
            self.limits = LiveLimits(ledger, ids)
            player = self.make('/stall'); cancelled = threading.Event(); errors = []
            def run():
                try: player.synthesize_and_play('Hello', cancel=cancelled, on_start=lambda: True, current=lambda: True)
                except RuntimeError: errors.append(True)
            thread = threading.Thread(target=run); thread.start()
            self.assertTrue(self.ready.wait(8)); cancelled.set(); player.cancel_active(); thread.join(3)
            self.assertFalse(thread.is_alive()); self.assertEqual(errors, [True])
            self.assertEqual(ledger.status(ids['tts'])['used_requests'], 1)
            with self.assertRaises(BudgetError):
                player.synthesize_and_play('Hello', cancel=threading.Event(), on_start=lambda: True, current=lambda: True)
            self.assertEqual(len(self.events), 1)

    def test_odd_pcm_and_network_interruption_fail(self):
        for payload, path in ((b"\x01" * 5001, "/delay"), (self.payload, "/interrupt"), (b"RIFF" + b"\0"*8000, "/delay")):
            with self.subTest(path=path):
                self.payload = payload
                self.limits.tts_used = [0, 0]
                with self.assertRaises(RuntimeError):
                    self.make(path).synthesize_and_play("Hello", cancel=threading.Event(),
                                                        on_start=lambda: True, current=lambda: True)

    def test_cancellation_stops_network_worker(self):
        player = self.make("/stall")
        cancelled = threading.Event()
        failures = []
        def run():
            try:
                player.synthesize_and_play("Hello", cancel=cancelled, on_start=lambda: True, current=lambda: True)
            except RuntimeError:
                failures.append(True)
        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(self.ready.wait(8))
        cancelled.set()
        player.cancel_active()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [True])
        self.assertIsNone(player._process)

    def test_reset_during_playback_aborts_and_closes_output(self):
        started = threading.Event()
        aborted = threading.Event()
        class BlockedOutput(Output):
            def write(self, data):
                started.set()
                aborted.wait(3)
                return False
            def abort(self):
                super().abort()
                aborted.set()
        self.output = BlockedOutput()
        player = self.make("/delay")
        cancelled = threading.Event()
        failures = []
        def run():
            try:
                player.synthesize_and_play("Hello", cancel=cancelled,
                                           on_start=lambda: True, current=lambda: not cancelled.is_set())
            except RuntimeError:
                failures.append(True)
        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(started.wait(8))
        cancelled.set()
        player.cancel_active()
        thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.output.aborted)
        self.assertTrue(self.output.closed)
        self.assertTrue(failures)

    def test_slow_output_produces_bounded_buffer(self):
        self.payload = b"\x01\x00" * 80000
        class SlowOutput(Output):
            def write(self, data):
                time.sleep(.02)
                return super().write(data)
        self.output = SlowOutput()
        result = self.make("/fast").synthesize_and_play("Hello", cancel=threading.Event(),
                                                          on_start=lambda: True, current=lambda: True)
        self.assertEqual(bytes(self.output.data), self.payload)
        self.assertLessEqual(result.peak_buffer_bytes, 88200 * .2 + 4096)

    def test_output_underrun_is_counted(self):
        class UnderrunOutput(Output):
            def write(self, data):
                super().write(data)
                return True
        self.output = UnderrunOutput()
        result = self.make().synthesize_and_play("Hello", cancel=threading.Event(),
                                                on_start=lambda: True, current=lambda: True)
        self.assertGreater(result.underruns, 0)


if __name__ == "__main__":
    unittest.main()
