"""Synthetic endpoint and lifecycle checks, no microphones or remote calls."""

import io
import json
import math
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.dialogue.groq import Config, Session
from santa.stt.groq import Budget, GroqSTT, GroqSTTConfig, GroqSTTError, wav_from_pcm


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = EnergyEndpoint()
        self.n = self.endpoint.frame_samples

    def feed(self, amp, count):
        return [out for _ in range(count) if (out := self.endpoint.feed([amp] * self.n))]

    def test_silence_weak_and_noise_spike_do_not_finalize(self):
        self.assertFalse(self.feed(0, 100))
        self.assertFalse(self.feed(0.0001, 100))
        self.assertFalse(self.feed(0.1, 2))
        self.assertFalse(self.feed(0, 40))
        self.assertFalse(self.endpoint.active)

    def test_preroll_pauses_and_consecutive_utterances(self):
        self.feed(0.0003, 12)
        self.feed(0.03, 15)
        floor = self.endpoint.noise_rms
        self.feed(0.0, 10)
        self.feed(0.03, 15)
        self.assertEqual(self.endpoint.noise_rms, floor)
        result = self.feed(0, 30)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].reason, "silence")
        self.assertAlmostEqual(result[0].samples[0], 0.0003, places=6)
        self.feed(0.04, 15)
        self.assertEqual(len(self.feed(0, 30)), 1)

    def test_short_noise_and_maximum_are_bounded(self):
        self.feed(0.5, 4)
        self.assertFalse(self.feed(0, 30))
        results = self.feed(0.2, 800)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].reason, "maximum")
        self.assertLessEqual(len(results[0].samples), 16000 * 15)
        self.assertLessEqual(len(self.endpoint.pre), 15)

    def test_background_adapts_and_rejects_nonfinite(self):
        self.feed(0.0015, 100)
        self.assertGreater(self.endpoint.noise_rms, 0.001)
        with self.assertRaises(ValueError):
            self.endpoint.feed([math.nan] * self.n)

    def test_half_duplex_cooldown_and_stale_generation(self):
        clock = [10.0]
        discard = Mock()
        session = CloudAudioSession(clock=lambda: clock[0], discard_audio=discard)
        token = session.start()
        for _ in range(15):
            session.feed([0.04] * self.n)
        for _ in range(30):
            result = session.feed([0.0] * self.n)
        self.assertIsNotNone(result)
        self.assertEqual(session.state, State.TRANSCRIBING)
        self.assertIsNone(session.feed([0.08] * self.n))
        self.assertTrue(session.advance(token, State.TRANSCRIBING, State.THINKING))
        self.assertTrue(session.advance(token, State.THINKING, State.SYNTHESIZING))
        self.assertTrue(session.advance(token, State.SYNTHESIZING, State.SPEAKING))
        self.assertIsNone(session.feed([0.08] * self.n))
        token = session.reset()
        self.assertEqual(session.state, State.COOLDOWN)
        clock[0] += 0.8
        self.assertIsNone(session.feed([0.08] * self.n))
        self.assertEqual(session.state, State.LISTENING)
        self.assertFalse(session.endpoint.active)
        new = session.reset()
        self.assertFalse(session.advance(token, State.TRANSCRIBING, State.THINKING))
        self.assertTrue(session.current(new))
        session.stop()
        self.assertFalse(session.current(new))
        self.assertGreaterEqual(discard.call_count, 4)

    def test_stop_capture_and_repeated_cycles(self):
        session = CloudAudioSession()
        for _ in range(50):
            token = session.start()
            for _ in range(3):
                session.feed([0.08] * self.n)
            self.assertEqual(session.state, State.CAPTURING)
            session.stop()
            self.assertFalse(session.current(token))
            self.assertEqual(len(session.endpoint.frames), 0)

    def test_playback_completion_enters_cooldown(self):
        session = CloudAudioSession()
        token = session.start()
        session.state = State.SPEAKING
        self.assertTrue(session.playback_complete(token))
        self.assertEqual(session.state, State.COOLDOWN)
        self.assertIsNone(session.feed([0.5] * self.n))

    def test_cooperative_stt_cancellation_discards_result(self):
        cancel = threading.Event()
        class FakeResponse(io.BytesIO):
            def read(self, *args):
                result = super().read(*args)
                cancel.set()
                return result
        opener = Mock(return_value=FakeResponse(b'{"text":"private"}'))
        budget = Budget(1, 1, 10)
        engine = GroqSTT(GroqSTTConfig("fake"), budget, opener=opener)
        with self.assertRaisesRegex(GroqSTTError, "cancelled"):
            engine.transcribe(wav_from_pcm(b"\0\0" * 16000), cancel=cancel)
        self.assertEqual(budget.requests, 1)
        opener.assert_called_once()
        with self.assertRaisesRegex(GroqSTTError, "cancelled"):
            engine.transcribe(wav_from_pcm(b"\0\0" * 16000), cancel=cancel)
        opener.assert_called_once()

    def test_stop_during_blocked_read_invalidates_result(self):
        entered = threading.Event()
        release = threading.Event()
        class Blocked(io.BytesIO):
            def read(self, *args):
                entered.set()
                release.wait(2)
                return super().read(*args)
        session = CloudAudioSession()
        token = session.start()
        cancel = session.cancel
        engine = GroqSTT(GroqSTTConfig("fake"), Budget(1, 1, 10),
                         opener=lambda *a, **k: Blocked(b'{"text":"stale"}'))
        errors = []
        def run():
            try:
                engine.transcribe(wav_from_pcm(b"\0\0" * 16000), cancel=cancel)
            except GroqSTTError as exc:
                errors.append(str(exc))
        worker = threading.Thread(target=run)
        worker.start()
        self.assertTrue(entered.wait(2))
        session.stop()
        self.assertTrue(worker.is_alive())  # A blocked transport read is not interrupted.
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIn("cancelled", errors[0])
        self.assertFalse(session.current(token))

    def test_actual_outgoing_history_has_no_prior_session_marker(self):
        requests = []
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return io.BytesIO(b'data: {"choices":[{"delta":{"content":"Hello!"}}]}\n\n'
                              b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
                              b'data: [DONE]\n\n')
        session = Session(Config("fake"), opener=opener)
        session.respond("UniqueSessionMarker93487")
        session.reset()
        session.respond("Hello")
        self.assertNotIn("UniqueSessionMarker93487", json.dumps(requests[-1]))


if __name__ == "__main__":
    unittest.main()
