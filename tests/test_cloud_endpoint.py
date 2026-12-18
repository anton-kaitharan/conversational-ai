"""Synthetic endpoint and lifecycle checks, no microphones or remote calls."""

import io
import json
import math
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.dialogue.groq import Config, Session
from santa.stt.groq import Budget, GroqSTT, GroqSTTConfig, GroqSTTError, wav_from_pcm


class EndpointTests(unittest.TestCase):
    def setUp(self):
        guard = patch('santa.cloud_dashboard.network_guard.require_loopback')
        guard.start(); self.addCleanup(guard.stop)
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

    def test_preroll_and_final_word_preserve_order(self):
        self.feed(0.001, 4)
        self.feed(0.04, 15)
        self.feed(0.02, 7)
        result = self.feed(0.0, 30)[0]
        self.assertAlmostEqual(result.samples[0], 0.001, places=6)
        frames = [result.samples[i * self.n] for i in range(len(result.samples) // self.n)]
        first = next(i for i, value in enumerate(frames) if value > 0.03)
        final = next(i for i, value in enumerate(frames) if 0.015 < value < 0.025)
        self.assertLess(first, final)
        self.assertEqual(sum(0.015 < value < 0.025 for value in frames), 7)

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
        session.playback_stopped()
        clock[0] += 0.8
        self.assertIsNone(session.feed([0.08] * self.n))
        for _ in range(15):
            session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.LISTENING)
        self.assertFalse(session.endpoint.active)
        new = session.reset()
        self.assertFalse(session.advance(token, State.TRANSCRIBING, State.THINKING))
        self.assertTrue(session.current(new))
        session.stop()
        self.assertFalse(session.current(new))
        self.assertGreaterEqual(discard.call_count, 4)

    def test_playback_completion_discards_buffered_input_before_cooldown(self):
        discard = Mock()
        session = CloudAudioSession(discard_audio=discard)
        token = session.start()
        session.state = State.SPEAKING
        discard.reset_mock()
        self.assertTrue(session.playback_complete(token))
        discard.assert_called_once_with()
        self.assertEqual(session.state, State.COOLDOWN)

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

    def test_input_gap_discards_active_utterance_without_invalidating_session(self):
        session = CloudAudioSession()
        token = session.start()
        for _ in range(10):
            session.feed([.08] * self.n)
        self.assertEqual(session.state, State.CAPTURING)
        self.assertTrue(session.reject_input_gap())
        self.assertEqual(session.state, State.LISTENING)
        self.assertFalse(session.endpoint.active)
        self.assertTrue(session.current(token))

    def test_optional_confirmation_does_not_reset_quiet_on_one_positive(self):
        from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
        endpoint = EnergyEndpoint(EndpointConfig(continuation_confirm_frames=2))
        for _ in range(10): endpoint.feed([.08] * self.n)
        for _ in range(10): endpoint.feed([0] * self.n)
        endpoint.feed([.08] * self.n)
        self.assertGreater(endpoint.quiet_frames, 0)
        endpoint.feed([.08] * self.n)
        self.assertEqual(endpoint.quiet_frames, 0)

    def test_playback_completion_enters_cooldown(self):
        session = CloudAudioSession()
        token = session.start()
        session.state = State.SPEAKING
        self.assertTrue(session.playback_complete(token))
        self.assertEqual(session.state, State.COOLDOWN)
        self.assertIsNone(session.feed([0.5] * self.n))

    def test_playback_completion_after_utterance_reset_uses_new_generation(self):
        session = CloudAudioSession()
        old = session.start()
        session.state = State.TRANSCRIBING
        current = session.reset()
        session.state = State.SPEAKING
        self.assertFalse(session.playback_complete(old))
        self.assertEqual(session.state, State.SPEAKING)
        self.assertTrue(session.playback_complete(current))
        self.assertEqual(session.state, State.COOLDOWN)

    def test_quiet_rearm_rejects_loud_frames_and_reset_waits_for_playback(self):
        now = [0.0]
        session = CloudAudioSession(clock=lambda: now[0], quiet_seconds=0.8, rearm_quiet_seconds=0.3)
        session.start()
        session.state = State.SPEAKING
        session.reset()
        now[0] = 5.0
        for _ in range(30):
            session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.COOLDOWN)
        session.playback_stopped()
        now[0] += 0.8
        for _ in range(14):
            session.feed([0.0] * self.n)
        session.feed([0.1] * self.n)
        for _ in range(14):
            session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.COOLDOWN)
        session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.LISTENING)

    def test_streaming_playback_uses_quiet_rearm_and_rejects_stale_generation(self):
        now = [0.0]
        session = CloudAudioSession(clock=lambda: now[0], quiet_seconds=0.8, rearm_quiet_seconds=0.3)
        generation = session.start()
        self.assertTrue(session.streaming_playback_complete(generation))
        now[0] = 0.8
        for _ in range(14):
            session.feed([0.0] * self.n)
        session.feed([0.1] * self.n)
        for _ in range(14):
            session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.COOLDOWN)
        session.feed([0.0] * self.n)
        self.assertEqual(session.state, State.LISTENING)
        session.reset()
        self.assertFalse(session.streaming_playback_complete(generation))

    def test_manual_capture_rejects_weak_and_accepts_speech(self):
        from array import array
        session = CloudAudioSession()
        session.start()
        session.begin_manual()
        self.assertIsNone(session.finish_manual(array("f", [0.0001] * 8000)))
        self.assertEqual(session.state, State.LISTENING)
        session.begin_manual()
        result = session.finish_manual(array("f", [0.04] * 8000),
                                       raw_samples=array("f", [0.02] * 8000),
                                       capture_end=123.0)
        self.assertEqual(result.reason, "manual")
        self.assertAlmostEqual(result.rms, 0.04, places=5)
        self.assertAlmostEqual(result.raw_rms, 0.02, places=5)
        self.assertEqual(result.capture_end_monotonic, 123.0)
        self.assertEqual(session.state, State.TRANSCRIBING)
        session.reset()
        session.begin_manual()
        self.assertIsNone(session.finish_manual(array("f", [0.04] * 8000), dropped_frames=1024))
        self.assertEqual(session.state, State.LISTENING)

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

    def test_discard_synchronizes_with_callback_and_counts_contention(self):
        from santa.audio.capture import MicrophoneCapture
        mic = MicrophoneCapture()
        entered, release = threading.Event(), threading.Event()
        class Block:
            def copy(self):
                entered.set()
                release.wait(2)
                return "old-frame"
        producer = threading.Thread(target=mic._callback, args=(Block(), 320, None, None))
        producer.start()
        self.assertTrue(entered.wait(1))
        discarded = []
        drainer = threading.Thread(target=lambda: discarded.append(mic.discard_pending()))
        drainer.start()
        release.set()
        producer.join(2)
        drainer.join(2)
        self.assertEqual(discarded, [1])
        self.assertTrue(mic._queue.empty())
        with mic._queue_guard:
            mic._callback(Block(), 320, None, None)
        self.assertEqual(mic.dropped_blocks, 1)


if __name__ == "__main__":
    unittest.main()
