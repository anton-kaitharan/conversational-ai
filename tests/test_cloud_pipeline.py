"""Offline cloud pipeline checks. All providers and audio devices are fakes."""

import array
import importlib.util
import io
import itertools
import subprocess
import sys
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.audio.cloud_pipeline import CloudPipeline, PipelineError
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.cloud_runtime import Limits, SoundDevicePlayback
from santa.audio.cloud_isolated import IsolatedCall
from santa.audio.session_lock import SessionLock


def blocked_child(pipe, kind, config, text, history):
    time.sleep(20)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.life = CloudAudioSession(quiet_seconds=0)
        self.stt = Mock()
        self.stt.transcribe.return_value = SimpleNamespace(text="Hello Olaf", latency_seconds=0.01)
        self.llm = Mock()
        self.llm.respond.return_value = SimpleNamespace(text="Hello my friend!", used_fallback=False)
        self.tts = Mock()
        self.tts.synthesize.return_value = SimpleNamespace(wav=b"audio", first_audio_seconds=0.01)
        self.audio = Mock()
        self.audio.play.side_effect = lambda *a, **k: __import__("time").monotonic()
        self.pipeline = CloudPipeline(self.life, self.stt, self.llm, self.tts, self.audio)
        self.utterance = SimpleNamespace(samples=array.array("f", [0.03] * 16000), reason="silence")

    def ready(self):
        token = self.life.start()
        self.life.state = State.TRANSCRIBING
        return token, self.life.cancel

    def test_multiple_successful_turns(self):
        token, cancel = self.ready()
        result = self.pipeline.run_turn(self.utterance, token, cancel)
        self.assertIsNotNone(result)
        self.assertEqual(result.captured_audio_seconds, 1.0)
        self.assertEqual(result.endpoint_silence_seconds, 0.6)
        self.assertIsNotNone(result.estimated_speech_end_to_handoff)
        self.assertEqual(self.life.state, State.COOLDOWN)
        self.life.feed([0.0] * 320)
        self.life.state = State.TRANSCRIBING
        self.assertIsNotNone(self.pipeline.run_turn(self.utterance, token, cancel))
        self.assertEqual(self.audio.play.call_count, 2)
        self.pipeline.stop()

    def test_manual_capture_with_mock_providers(self):
        token = self.life.start()
        self.life.begin_manual()
        utterance = self.life.finish_manual(array.array("f", [0.03] * 8000),
                                            raw_samples=array.array("f", [0.02] * 8000),
                                            capture_end=time.monotonic() - 1)
        result = self.pipeline.run_turn(utterance, token, self.life.cancel)
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result.capture_end_to_handoff, 1)
        self.assertIsNone(result.estimated_speech_end_to_handoff)
        self.stt.transcribe.assert_called_once()
        self.audio.play.assert_called_once()

    def test_dropped_audio_is_rejected_before_any_provider(self):
        token, cancel = self.ready()
        self.utterance.dropped_frames = 320
        with self.assertRaises(PipelineError):
            self.pipeline.run_turn(self.utterance, token, cancel)
        self.stt.transcribe.assert_not_called()
        self.llm.respond.assert_not_called()
        self.tts.synthesize.assert_not_called()

    def test_streaming_starts_only_after_validated_reply_and_keeps_half_duplex(self):
        life = self.life
        class Stream:
            is_streaming = True
            peak_combined_mib = 123.0
            def synthesize_and_play(self, text, *, cancel, on_start, current):
                self.assert_text = text
                self.assert_state = life.state
                assert current()
                assert on_start()
                assert life.state == State.SPEAKING
                assert life.feed([0.1] * 320) is None
                now = time.monotonic()
                return SimpleNamespace(handoff=now, duration_seconds=1, underruns=0,
                                       first_audio_seconds=.1, first_playable_seconds=.2,
                                       buffering_seconds=.1, peak_buffer_bytes=4096)
        stream = Stream()
        self.pipeline.tts = stream
        token, cancel = self.ready()
        metrics = self.pipeline.run_turn(self.utterance, token, cancel)
        self.assertEqual(stream.assert_state, State.SYNTHESIZING)
        self.assertEqual(stream.assert_text, "Hello my friend!")
        self.assertEqual(metrics.stream_peak_buffer_bytes, 4096)
        self.assertEqual(metrics.sampled_combined_peak_mib, 123.0)
        self.assertEqual(self.life.state, State.COOLDOWN)
        self.audio.play.assert_not_called()

    def test_unsafe_reply_cannot_start_stream(self):
        class Stream:
            is_streaming = True
            synthesize_and_play = Mock()
        stream = Stream()
        self.pipeline.tts = stream
        self.llm.respond.return_value.used_fallback = True
        token, cancel = self.ready()
        with self.assertRaises(PipelineError):
            self.pipeline.run_turn(self.utterance, token, cancel)
        stream.synthesize_and_play.assert_not_called()

    def test_manual_runner_with_fake_microphone_and_mock_providers(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("manual_runner", root / "scripts" / "olaf_cloud.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeMic:
            dropped_blocks = 0
            dropped_frames = 0
            source_rate = 16000
            channels = 1
            def __init__(self, **_kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def discard_pending(self): return 0
            def read_with_diagnostics(self, timeout):
                time.sleep(0.001)
                block = array.array("f", [0.04] * 1024)
                return block, block, {}
            def pending_blocks(self): return 0
        keys = itertools.chain([" ", None, None, None, None, " "], itertools.repeat(None))
        args = ["olaf_cloud.py", "--mock", "--manual", "--max-turns", "1"]
        out = io.StringIO()
        with patch.object(sys, "argv", args), patch.object(module, "key_command", side_effect=lambda: next(keys)), \
             patch("santa.audio.capture.MicrophoneCapture", FakeMic), patch("sys.stdout", out):
            self.assertEqual(module.main(), 0)
        self.assertIn("Manual capture ready", out.getvalue())
        self.assertIn("Mock reply", out.getvalue())

    def test_manual_runner_drains_queued_tail_before_upload(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("manual_runner_tail", root / "scripts" / "olaf_cloud.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeMic:
            dropped_frames = dropped_blocks = 0
            source_rate, channels = 16000, 1
            def __init__(self, **_kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def discard_pending(self): return 0
            def pending_blocks(self): return 1
            def read_with_diagnostics(self, timeout):
                time.sleep(0.001)
                samples = array.array("f", [0.09 if timeout == 0 else 0.04] * 1024)
                return samples, samples, {}
        recorded = []
        def transcribe(data, *, cancel):
            with wave.open(io.BytesIO(data), "rb") as wav:
                recorded.append(wav.readframes(wav.getnframes()))
            return SimpleNamespace(text="Hello Olaf", latency_seconds=0)
        providers = list(module.mock_providers())
        providers[0] = SimpleNamespace(transcribe=transcribe)
        keys = itertools.chain([" ", None, None, None, None, " "], itertools.repeat(None))
        args = ["olaf_cloud.py", "--mock", "--manual", "--max-turns", "1"]
        with patch.object(sys, "argv", args), patch.object(module, "key_command", side_effect=lambda: next(keys)), \
             patch.object(module, "mock_providers", return_value=providers), \
             patch("santa.audio.capture.MicrophoneCapture", FakeMic), patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(module.main(), 0)
        self.assertEqual(len(recorded), 1)
        self.assertGreater(int.from_bytes(recorded[0][-2:], "little", signed=True), 2500)

    def test_live_runner_is_disabled_before_workers_start(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('disabled_live_runner', root / 'scripts' / 'olaf_cloud.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.object(sys, 'argv', ['olaf_cloud.py', '--live', '--approve-live']), \
             patch('sys.stderr', new_callable=io.StringIO) as error:
            with self.assertRaises(SystemExit): module.main()
        self.assertIn('Live provider execution is disabled', error.getvalue())

    def test_automatic_runner_dropped_frames_never_reach_providers(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('automatic_drop_runner', root / 'scripts' / 'olaf_cloud.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeMic:
            source_rate, channels = 16000, 1
            dropped_frames = dropped_blocks = 0
            def __init__(self, **kwargs): self.reads = 0
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def discard_pending(self): return 0
            def read_with_diagnostics(self, timeout):
                self.reads += 1
                if self.reads == 5:
                    self.dropped_frames += 1024
                    self.dropped_blocks += 1
                block = array.array('f', [0.04 if self.reads < 6 else 0.0] * 1024)
                return block, block, {}
        stt, llm, tts, player = Mock(), Mock(), Mock(), Mock()
        keys = itertools.chain(itertools.repeat(None, 35), ['q'])
        args = ['olaf_cloud.py', '--live', '--approve-live', '--max-turns', '1',
                '--max-stt-requests', '1', '--max-stt-seconds', '15', '--max-stt-billed', '15',
                '--max-llm-requests', '1', '--max-llm-input-bytes', '1000',
                '--max-llm-output-tokens', '512', '--max-tts-requests', '1', '--max-tts-characters', '100']
        output = io.StringIO()
        with patch.object(sys, 'argv', args), patch.object(module, 'key_command', side_effect=lambda: next(keys)), \
             patch.object(module, '_live_enabled', return_value=True), \
             patch('santa.audio.capture.MicrophoneCapture', FakeMic), \
             patch('santa.audio.cloud_runtime.make_providers', return_value=(stt, llm, tts)), \
             patch('santa.audio.cloud_runtime.SoundDevicePlayback', return_value=player), \
             patch('sys.stdout', output):
            self.assertEqual(module.main(), 0)
        self.assertIn('incomplete utterance discarded', output.getvalue())
        stt.transcribe.assert_not_called()
        llm.respond.assert_not_called()
        tts.synthesize.assert_not_called()

    def test_manual_live_path_uses_provider_adapters_only_after_capture(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("manual_runner_live_fake", root / "scripts" / "olaf_cloud.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeMic:
            dropped_frames = dropped_blocks = 0
            source_rate, channels = 16000, 1
            def __init__(self, **_kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def discard_pending(self): return 0
            def pending_blocks(self): return 0
            def read_with_diagnostics(self, timeout):
                time.sleep(.001)
                block = array.array("f", [0.04] * 1024)
                return block, block, {}
        stt = Mock()
        stt.transcribe.return_value = SimpleNamespace(text="Hello Olaf", latency_seconds=0)
        llm = Mock()
        llm.respond.return_value = SimpleNamespace(text="Hello!", used_fallback=False)
        tts = Mock()
        tts.synthesize.return_value = SimpleNamespace(wav=b"fake", first_audio_seconds=0)
        player = Mock()
        player.play.side_effect = lambda *a, **k: time.monotonic()
        args = ["olaf_cloud.py", "--live", "--approve-live", "--manual", "--max-turns", "1",
                "--max-stt-requests", "1", "--max-stt-seconds", "15", "--max-stt-billed", "15",
                "--max-llm-requests", "1", "--max-llm-input-bytes", "1000",
                "--max-llm-output-tokens", "512", "--max-tts-requests", "1", "--max-tts-characters", "100"]
        keys = itertools.chain([" ", None, None, None, None, " "], itertools.repeat(None))
        with patch.object(sys, "argv", args), patch.object(module, "key_command", side_effect=lambda: next(keys)), \
             patch.object(module, "_live_enabled", return_value=True), \
             patch("santa.audio.capture.MicrophoneCapture", FakeMic), \
             patch("santa.audio.cloud_runtime.make_providers", return_value=(stt, llm, tts)) as create, \
             patch("santa.audio.cloud_runtime.SoundDevicePlayback", return_value=player), \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(module.main(), 0)
        create.assert_called_once()
        stt.transcribe.assert_called_once()
        llm.respond.assert_called_once()
        tts.synthesize.assert_called_once()

    def test_cooldown_waits_for_playback_completion(self):
        token, cancel = self.ready()
        started, release = threading.Event(), threading.Event()
        def blocked_play(_wav, *, cancel):
            started.set()
            release.wait(2)
            return time.monotonic()
        self.audio.play.side_effect = blocked_play
        thread = threading.Thread(target=self.pipeline.run_turn, args=(self.utterance, token, cancel))
        thread.start()
        self.assertTrue(started.wait(2))
        self.assertEqual(self.life.state, State.SPEAKING)
        self.assertIsNone(self.life.feed([0.1] * 320))
        release.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.life.state, State.COOLDOWN)

    def test_reset_during_playback_cannot_rearm_until_playback_exits(self):
        token, cancel = self.ready()
        started, release = threading.Event(), threading.Event()
        def blocked_play(_wav, *, cancel):
            started.set()
            release.wait(2)
            return time.monotonic()
        self.audio.play.side_effect = blocked_play
        thread = threading.Thread(target=self.pipeline.run_turn, args=(self.utterance, token, cancel))
        thread.start()
        self.assertTrue(started.wait(2))
        self.pipeline.reset()
        self.life._until = 0
        for _ in range(30):
            self.life.feed([0.0] * 320)
        self.assertEqual(self.life.state, State.COOLDOWN)
        release.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.life.state, State.COOLDOWN)

    def test_provider_failures_empty_and_unsafe_stop_stages(self):
        for which in ("stt", "empty", "llm", "unsafe", "tts", "playback"):
            with self.subTest(stage=which):
                self.setUp()
                token, cancel = self.ready()
                if which == "stt": self.stt.transcribe.side_effect = TimeoutError()
                if which == "empty": self.stt.transcribe.return_value.text = ""
                if which == "llm": self.llm.respond.side_effect = RuntimeError()
                if which == "unsafe": self.llm.respond.return_value.used_fallback = True
                if which == "tts": self.tts.synthesize.side_effect = RuntimeError()
                if which == "playback": self.audio.play.side_effect = RuntimeError()
                with self.assertRaises(PipelineError):
                    self.pipeline.run_turn(self.utterance, token, cancel)
                self.assertEqual(self.life.state, State.ERROR)
                if which in ("stt", "empty"): self.llm.respond.assert_not_called()
                if which in ("stt", "empty", "llm", "unsafe"): self.tts.synthesize.assert_not_called()

    def test_operational_stage_events_are_correlated_without_content(self):
        token, cancel = self.ready()
        events = []
        result = self.pipeline.run_turn(self.utterance, token, cancel, turn_id='a' * 32,
            event_observer=lambda name, turn_id: events.append((name, turn_id)))
        self.assertIsNotNone(result)
        self.assertEqual([name for name, _ in events], [
            'stt_submission_started', 'stt_response_received',
            'llm_submission_started', 'llm_response_received',
            'tts_submission_started', 'tts_audio_handed_off'])
        self.assertTrue(all(turn_id == 'a' * 32 for _, turn_id in events))
        self.assertNotIn('Hello Olaf', repr(events))

    def test_operational_events_mark_unmatched_stt_attempt(self):
        token, cancel = self.ready()
        self.stt.transcribe.side_effect = TimeoutError()
        events = []
        with self.assertRaises(PipelineError):
            self.pipeline.run_turn(self.utterance, token, cancel, turn_id='b' * 32,
                event_observer=lambda name, turn_id: events.append((name, turn_id)))
        self.assertEqual([name for name, _ in events], ['stt_submission_started', 'stt_failed_or_cancelled'])
        self.llm.respond.assert_not_called()
        self.tts.synthesize.assert_not_called()

    def test_reset_at_each_provider_prevents_followup(self):
        for stage in ("stt", "llm", "tts"):
            with self.subTest(stage=stage):
                self.setUp()
                token, cancel = self.ready()
                method = {"stt": self.stt.transcribe, "llm": self.llm.respond, "tts": self.tts.synthesize}[stage]
                value = method.return_value
                def reset_then_return(*args, **kwargs):
                    self.pipeline.reset()
                    return value
                method.side_effect = reset_then_return
                self.assertIsNone(self.pipeline.run_turn(self.utterance, token, cancel))
                if stage == "stt": self.llm.respond.assert_not_called()
                if stage == "llm": self.tts.synthesize.assert_not_called()
                if stage == "tts": self.audio.play.assert_not_called()

    def test_stop_at_each_provider_prevents_followup(self):
        for stage in ("stt", "llm", "tts", "playback"):
            with self.subTest(stage=stage):
                self.setUp()
                token, cancel = self.ready()
                method = {"stt": self.stt.transcribe, "llm": self.llm.respond,
                          "tts": self.tts.synthesize, "playback": self.audio.play}[stage]
                value = time.monotonic() if stage == "playback" else method.return_value
                def stop_then_return(*args, **kwargs):
                    self.pipeline.stop()
                    return value
                method.side_effect = stop_then_return
                self.assertIsNone(self.pipeline.run_turn(self.utterance, token, cancel))
                self.assertEqual(self.life.state, State.IDLE)
                self.audio.stop.assert_called_once()
                if stage == "stt": self.llm.respond.assert_not_called()
                if stage == "llm": self.tts.synthesize.assert_not_called()
                if stage == "tts": self.audio.play.assert_not_called()

    def test_budgets_fail_closed(self):
        limits = Limits(stt_requests=1, stt_seconds=2, stt_billed=10,
                        llm_requests=1, llm_input_bytes=10, llm_output_tokens=512,
                        tts_requests=1, tts_characters=5)
        limits.reserve_llm_values(10, 512)
        with self.assertRaises(Exception):
            limits.reserve_llm_values(1, 1)
        limits.reserve_tts("hello")
        with self.assertRaises(RuntimeError):
            limits.reserve_tts("a")
        self.assertEqual(limits.llm_used, [1, 10, 512])
        self.assertEqual(limits.tts_used, [1, 5])

    def test_isolated_provider_cancellation_reaps_worker(self):
        cancel = threading.Event()
        worker = IsolatedCall(timeout=5)
        errors = []
        def run():
            try:
                worker.run("tts", None, "", [], cancel)
            except RuntimeError as exc:
                errors.append(str(exc))
        with patch("santa.audio.cloud_isolated._child", blocked_child):
            thread = threading.Thread(target=run)
            thread.start()
            deadline = time.monotonic() + 3
            while worker._previous is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(worker._previous)
            cancel.set()
            thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(worker._previous)
        self.assertTrue(errors)

    def test_mock_runner_avoids_model_imports(self):
        root = Path(__file__).resolve().parents[1]
        code = ("import sys,runpy; sys.argv=['olaf_cloud.py','--mock']; "
                "m=runpy.run_path('scripts/olaf_cloud.py',run_name='not_main'); m['main'](); "
                "assert not any(n.split('.')[0] in "
                "{'torch','onnxruntime','faster_whisper','silero_vad','kokoro','ollama'} for n in sys.modules)")
        subprocess.run([sys.executable, "-c", code], cwd=root, check=True, capture_output=True)

    def test_daemon_turn_and_daemon_child_do_not_hold_shutdown_open(self):
        code = ("import multiprocessing as m, threading, time; "
                "p=m.get_context('spawn').Process(target=time.sleep,args=(60,)); "
                "p.daemon=True; p.start(); "
                "t=threading.Thread(target=time.sleep,args=(60,),daemon=True); t.start()")
        start = time.monotonic()
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0)
        self.assertLess(time.monotonic() - start, 8)

    def test_live_session_lock_rejects_second_process_and_releases(self):
        root = Path(__file__).resolve().parents[1]
        code = ("import sys; sys.path.insert(0,'src'); "
                "from santa.audio.session_lock import SessionLock; "
                "lock=SessionLock(); lock.__enter__()")
        with SessionLock():
            process = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True)
            self.assertNotEqual(process.returncode, 0)
        process = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True)
        self.assertEqual(process.returncode, 0)

    def test_playback_cancellation_and_device_failure_cleanup(self):
        import numpy as np
        cancel = threading.Event()
        fake_stream = MagicMock()
        fake_stream.__enter__ = Mock(return_value=fake_stream)
        fake_stream.__exit__ = Mock(return_value=False)
        fake_stream.write.side_effect = lambda *_args: cancel.set()
        sounddevice = SimpleNamespace(OutputStream=Mock(return_value=fake_stream))
        soundfile = SimpleNamespace(read=Mock(return_value=(np.zeros((3200, 1), dtype=np.float32), 16000)),
                                    info=Mock(return_value=SimpleNamespace(subtype="PCM_16")))
        player = SoundDevicePlayback(99)
        with patch.dict(sys.modules, {"sounddevice": sounddevice, "soundfile": soundfile}):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                player.play(b"fake", cancel=cancel)
        self.assertIsNone(player._stream)
        self.assertTrue(fake_stream.__exit__.called)
        sounddevice.OutputStream.side_effect = OSError("device unavailable")
        cancel.clear()
        with patch.dict(sys.modules, {"sounddevice": sounddevice, "soundfile": soundfile}):
            with self.assertRaises(OSError):
                player.play(b"fake", cancel=cancel)
        self.assertIsNone(player._stream)

    def test_playback_reports_underrun_and_cleans_stream(self):
        import numpy as np
        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.write.side_effect = [True, False]
        sd = SimpleNamespace(OutputStream=Mock(return_value=stream))
        sf = SimpleNamespace(read=Mock(return_value=(np.zeros((1600, 1), dtype=np.float32), 16000)),
                             info=Mock(return_value=SimpleNamespace(subtype="PCM_16")))
        player = SoundDevicePlayback(1)
        with patch.dict(sys.modules, {"sounddevice": sd, "soundfile": sf}):
            player.play(b"fake", cancel=threading.Event())
        self.assertEqual(player.underruns, 1)
        self.assertIsNone(player._stream)


if __name__ == "__main__":
    unittest.main()
