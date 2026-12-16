"""Hardware-free tests for half-duplex state and conversation orchestration."""

from __future__ import annotations

import sys
import threading
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.voice.pipeline import VoiceConversationPipeline, VoicePipelineError  # noqa: E402
from santa.voice.acknowledgements import AcknowledgementPlayer  # noqa: E402
from santa.voice.state import ConversationState, ConversationStateMachine, InvalidStateTransition  # noqa: E402
from santa.voice import workers  # noqa: E402
from santa.voice.workers import SequentialStageRunner, StageWorkerError  # noqa: E402


@dataclass
class Transcript:
    text: str = "I would like a red bicycle."
    rejected_reason: str | None = None
    processing_seconds: float = 0.4
    model_load_seconds: float = 1.0


class _Conversation:
    def __init__(self) -> None:
        self.resets = 0

    def reset(self) -> None:
        self.resets += 1


class StateTests(unittest.TestCase):
    def test_state_machine_rejects_overlapping_or_skipped_stages(self) -> None:
        machine = ConversationStateMachine()
        with self.assertRaises(InvalidStateTransition):
            machine.transition(ConversationState.SPEAKING)
        machine.transition(ConversationState.LISTENING)
        machine.transition(ConversationState.SPEECH_DETECTED)
        machine.transition(ConversationState.TRANSCRIBING)
        with self.assertRaises(InvalidStateTransition):
            machine.transition(ConversationState.SPEAKING)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conversation = _Conversation()
        self.states = []
        self.played = []
        self.pipeline = VoiceConversationPipeline(
            self.conversation,
            transcribe=Mock(return_value=Transcript()),
            generate=Mock(return_value=("A red bicycle sounds wonderful!", SimpleNamespace(
                total_seconds=0.8, first_token_seconds=0.1, first_sentence_seconds=0.2,
            ))),
            speak=lambda text, mark_speaking: (self.played.append(text), mark_speaking(), {
                "load_seconds": 1.2, "synthesis_seconds": 1.4, "playback_seconds": 2.0,
                "audio_seconds": 2.5, "real_time_factor": 0.56,
            })[-1],
            sleep=lambda _seconds: None,
            on_state=self.states.append,
        )
        self.pipeline.start()
        self.assertEqual(self.pipeline.state, ConversationState.INITIALIZING)
        self.pipeline.mark_ready()

    def test_complete_turn_is_sequential_and_returns_stage_metrics(self) -> None:
        result = self.pipeline.accept_utterance("turn-1", [0.1, 0.2], endpoint_seconds=0.6,
                                                vad_load_seconds=0.3)
        self.assertEqual(result[:2], ("I would like a red bicycle.", "A red bicycle sounds wonderful!"))
        metrics = result[2]
        self.assertEqual(metrics.asr_load_seconds, 1.0)
        self.assertEqual(metrics.llm_first_token_seconds, 0.1)
        self.assertEqual(metrics.llm_first_sentence_seconds, 0.2)
        self.assertEqual(metrics.real_time_factor, 0.56)
        self.assertIsNotNone(metrics.audio_api_submit_seconds)
        self.assertGreaterEqual(metrics.end_to_end_to_audio_api_submit_seconds, 0.6)
        self.assertEqual(self.pipeline.state, ConversationState.LISTENING)
        self.assertLess(self.states.index(ConversationState.SPEAKING),
                        len(self.states) - 1)
        self.assertEqual(self.played, ["A red bicycle sounds wonderful!"])

    def test_validated_response_callback_runs_before_speech_output(self) -> None:
        order = []
        self.pipeline._on_response = lambda text: order.append(("validated", text))
        self.pipeline._speak = lambda text, handoff: (order.append(("speech", text)), handoff(),
                                                       {"playback_seconds": 0.1})[-1]
        self.pipeline.accept_utterance("response-ready", [0.1])
        self.assertEqual(order, [("validated", "A red bicycle sounds wonderful!"),
                                 ("speech", "A red bicycle sounds wonderful!")])

    def test_duplicate_utterances_are_only_processed_once(self) -> None:
        self.pipeline.accept_utterance("same", [0.1])
        before = self.pipeline.state
        self.assertIsNone(self.pipeline.accept_utterance("same", [0.2]))
        self.assertEqual(before, self.pipeline.state)
        self.pipeline._transcribe.assert_called_once()

    def test_weak_transcript_returns_to_listening_without_llm_or_tts(self) -> None:
        self.pipeline._transcribe.return_value = Transcript(text="", rejected_reason="weak audio")
        rejected = []
        self.pipeline._on_rejection = rejected.append
        self.assertIsNone(self.pipeline.accept_utterance("quiet", [0.0]))
        self.pipeline._generate.assert_not_called()
        self.assertEqual(self.played, [])
        self.assertEqual(self.pipeline.state, ConversationState.LISTENING)
        self.assertEqual(rejected, ["weak audio"])

    def test_acknowledgement_starts_only_for_accepted_speech_and_finishes_before_response(self) -> None:
        order = []
        self.pipeline._start_acknowledgement = lambda: (
            order.append("ack-start") or (lambda: (order.append("ack-finish") or {
                "duration_seconds": 0.3,
            }))
        )
        self.pipeline._generate = lambda _text: (order.append("llm") or "A safe response.",
                                                   SimpleNamespace(total_seconds=0.2))
        self.pipeline._speak = lambda _text, mark: (order.append("response"), mark(), {
            "audio_api_call_seconds": 0.1,
        })[-1]
        self.pipeline.accept_utterance("accepted", [0.1])
        self.assertEqual(order, ["ack-start", "llm", "ack-finish", "response"])

    def test_rejected_speech_does_not_start_acknowledgement(self) -> None:
        acknowledgement = Mock()
        self.pipeline._start_acknowledgement = acknowledgement
        self.pipeline._transcribe.return_value = Transcript(text="", rejected_reason="silence")
        self.assertIsNone(self.pipeline.accept_utterance("rejected-ack", [0.0]))
        acknowledgement.assert_not_called()

    def test_remote_failure_without_cached_notice_returns_to_listening_without_fake_handoff(self) -> None:
        self.pipeline._speak = lambda _text, _handoff: {
            "provider": "elevenlabs", "no_audio": True,
            "fallback_reason": "ElevenLabsTimeout",
        }
        result = self.pipeline.accept_utterance("offline", [0.1])
        self.assertEqual(result[2].tts_provider, "elevenlabs")
        self.assertIsNone(result[2].audio_api_submit_seconds)
        self.assertEqual(self.pipeline.state, ConversationState.LISTENING)

    def test_speaking_failure_enters_recovery_and_can_resume(self) -> None:
        self.pipeline._speak = Mock(side_effect=OSError("speaker disconnected"))
        with self.assertRaisesRegex(VoicePipelineError, "speaker disconnected"):
            self.pipeline.accept_utterance("turn-fail", [0.1])
        self.assertEqual(self.pipeline.state, ConversationState.RECOVERING)
        self.pipeline.recover()
        self.assertEqual(self.pipeline.state, ConversationState.LISTENING)

    def test_session_reset_clears_conversation(self) -> None:
        self.pipeline.reset_session()
        self.assertEqual(self.conversation.resets, 1)

    def test_stop_during_playback_cancels_turn_without_resuming_listening(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def delayed_speak(_text, mark_speaking):
            mark_speaking()
            entered.set()
            release.wait(1)
            return {"provider": "mock", "playback_seconds": 0.1}

        self.pipeline._speak = delayed_speak
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(
            self.pipeline.accept_utterance("cancel-playback", [0.1])
        ))
        worker.start()
        self.assertTrue(entered.wait(1))
        self.pipeline.stop()
        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome, [None])
        self.assertEqual(self.pipeline.state, ConversationState.STOPPED)

    def test_stop_during_transcription_cancels_the_active_worker_stage(self) -> None:
        entered = threading.Event()
        cancelled = threading.Event()

        class BlockingTranscriber:
            def transcribe(self, _audio):
                entered.set()
                cancelled.wait(1)
                return Transcript()

            def cancel_current_stage(self):
                cancelled.set()

        transcriber = BlockingTranscriber()
        self.pipeline._transcribe = transcriber.transcribe
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(
            self.pipeline.accept_utterance("cancel-transcription", [0.1])
        ))
        worker.start()
        self.assertTrue(entered.wait(1))
        self.pipeline.stop()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome, [None])
        self.assertEqual(self.pipeline.state, ConversationState.STOPPED)

    def test_cannot_accept_new_audio_while_not_listening(self) -> None:
        self.pipeline.machine.transition(ConversationState.SPEECH_DETECTED)
        self.pipeline.machine.transition(ConversationState.TRANSCRIBING)
        with self.assertRaises(InvalidStateTransition):
            self.pipeline.accept_utterance("overlap", [0.1])


class AcknowledgementTests(unittest.TestCase):
    def test_cached_clip_plays_every_configured_valid_turn_only(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "ho_ho_ho.wav").touch()
            played = []

            class FakeOutput:
                def play(self, samples, *, samplerate, device, blocking):
                    played.append((samplerate, device, blocking))

            fake_soundfile = ModuleType("soundfile")
            fake_soundfile.read = lambda *_args, **_kwargs: ([0.0], 24_000)
            with unittest.mock.patch.dict(sys.modules, {
                "sounddevice": ModuleType("sounddevice"), "soundfile": fake_soundfile,
            }):
                player = AcknowledgementPlayer(directory, output_device=4,
                                               every_n_valid_turns=3,
                                               player_factory=FakeOutput)
                self.assertIsNone(player.start_for_valid_turn())
                self.assertIsNone(player.start_for_valid_turn())
                finish = player.start_for_valid_turn()
                self.assertIsNotNone(finish)
                timing = finish()
                self.assertGreaterEqual(timing["duration_seconds"], 0.0)
                self.assertEqual(played, [(24_000, 4, True)])
                self.assertIsNone(player.start_for_valid_turn())

    def test_missing_clip_cache_keeps_acknowledgements_silent(self) -> None:
        with TemporaryDirectory() as temporary:
            player = AcknowledgementPlayer(Path(temporary), every_n_valid_turns=1)
            self.assertIsNone(player.start_for_valid_turn())


class WorkerSafetyTests(unittest.TestCase):
    def test_dashboard_control_pipe_reader_parses_quit_without_blocking(self):
        import ctypes
        from ctypes import wintypes
        from santa.voice.cli import _ControlPipeReader

        reader = _ControlPipeReader.__new__(_ControlPipeReader)
        reader._fd = 7
        reader._pending = bytearray()
        reader._commands = []

        class Kernel:
            def PeekNamedPipe(self, _handle, _buffer, _size, _read, available, _message):
                ctypes.cast(available, ctypes.POINTER(wintypes.DWORD)).contents.value = 6
                return True

        reader._kernel = Kernel()
        with unittest.mock.patch("msvcrt.get_osfhandle", return_value=7), \
             unittest.mock.patch("santa.voice.cli.os.read", return_value=b"/quit\n"):
            self.assertEqual(reader.read_command(), "/quit")

    def test_dashboard_control_pipe_reader_preserves_reset_command(self):
        from santa.voice.cli import _ControlPipeReader

        reader = _ControlPipeReader.__new__(_ControlPipeReader)
        reader._pending = bytearray(b"/reset\n/quit\n")
        reader._commands = []
        reader._parse_pending()
        self.assertEqual(reader.read_command(), "/reset")
        self.assertEqual(reader.read_command(), "/quit")

    def test_isolated_listener_signals_input_ready_after_opening_capture(self):
        import numpy as np
        from santa.vad.segmenter import SpeechUtterance

        messages = []

        class Output:
            def put(self, message):
                messages.append(message)

        class Capture:
            dropped_blocks = 0
            source_rate = 16_000
            channels = 1
            def __init__(self, *, device, gain): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def read(self, timeout=0.25): return np.ones(1024, dtype=np.float32) * 0.01
            def read_with_diagnostics(self, timeout=0.25):
                block = self.read(timeout)
                return block, block.copy(), {"sample_count": block.size, "raw_rms": 0.01,
                    "raw_peak": 0.01, "rms_after_gain": 0.01, "peak_after_gain": 0.01,
                    "raw_clipping_percent": 0.0, "clipping_percent": 0.0}

        class Segmenter:
            speech_start_count = 0
            def __init__(self, *_args, **_kwargs): pass
            def process(self, block, **_kwargs):
                self.speech_start_count += 1
                return [SpeechUtterance(np.asarray(block), 1.0, 2.0, 0.6)]

        class Vad:
            def __init__(self, *, on_stage):
                for name in ("importing_onnxruntime", "onnxruntime_imported", "loading_cached_vad_model",
                             "initializing_onnx_session", "onnx_session_ready"):
                    on_stage(name)
            def probability(self, _frame): return 0.0
            def reset(self): pass

        with unittest.mock.patch("santa.audio.capture.MicrophoneCapture", Capture), \
             unittest.mock.patch("santa.vad.segmenter.SileroOnnxModel", Vad), \
             unittest.mock.patch("santa.vad.segmenter.UtteranceSegmenter", Segmenter), \
             unittest.mock.patch("santa.voice.workers._available_gib", return_value=4.0), \
             unittest.mock.patch("santa.voice.workers._process_working_set", return_value=(None, 1024)):
            result = workers._listen_worker(Output(), {"input_device": 2})

        self.assertEqual([item["value"] for item in messages[:13]], [
            "importing_vad_dependencies", "vad_dependencies_imported", "importing_onnxruntime",
            "onnxruntime_imported", "loading_cached_vad_model", "initializing_onnx_session",
            "onnx_session_ready", "checking_vad_inference", "speech_detection_ready",
            "opening_microphone", "receiving_first_audio_block", "first_audio_block_received", "input_ready",
        ])
        self.assertEqual(messages[13]["value"], "audio_level")
        self.assertEqual(messages[14]["value"], "speech_detected")
        self.assertEqual(result["dropped_blocks"], 0)

    def test_real_silero_cpu_onnx_load_and_synthetic_inference_without_torch(self):
        from santa.dialogue.resources import memory_status

        memory = memory_status()
        if memory is None or memory.available_gib < 3.0:
            self.skipTest("Silero isolated load needs 3.0 GiB available RAM")
        code = (
            "import json,sys,time,numpy as np; sys.path.insert(0,'src'); "
            "from santa.vad.segmenter import SileroOnnxModel; stages=[]; t=time.perf_counter(); "
            "m=SileroOnnxModel(on_stage=stages.append); load=time.perf_counter()-t; "
            "p=m.probability(np.zeros(512,dtype=np.float32)); m.reset(); "
            "assert 'torch' not in sys.modules; "
            "print(json.dumps({'load_seconds':load,'probability':p,'stages':stages,'torch':False}))"
        )
        env = dict(__import__("os").environ)
        env["HF_HUB_OFFLINE"] = "1"
        env["PYTHONPATH"] = str(ROOT / "src")
        project_python = ROOT / ".venv" / "Scripts" / "python.exe"
        interpreter = str(project_python) if project_python.is_file() else sys.executable
        result = __import__("subprocess").run(
            [interpreter, "-c", code], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = __import__("json").loads(result.stdout)
        self.assertTrue(0.0 <= payload["probability"] <= 1.0)
        self.assertFalse(payload["torch"])
        self.assertIn("onnx_session_ready", payload["stages"])

    def test_preflight_refuses_to_start_stage_below_required_ram(self) -> None:
        # Exercise the local model gate regardless of inherited TTS_PROVIDER.
        runner = SequentialStageRunner(tts_provider="kokoro")
        with unittest.mock.patch("santa.voice.workers._available_gib", return_value=3.9):
            with self.assertRaisesRegex(StageWorkerError, "needs 4.0 GiB"):
                runner.speak("Merry Christmas", lambda: None)

    def test_parser_exposes_resource_aware_execution_modes(self) -> None:
        from santa.voice.cli import (
            _llm_config_for_execution,
            _parser,
            _select_performance_mode,
        )
        from santa.dialogue.engine import LLMConfig

        self.assertEqual(_parser().parse_args([]).execution_mode, "auto")
        self.assertEqual(_parser().parse_args(["--execution-mode", "sequential"]).execution_mode,
                         "sequential")
        self.assertEqual(_parser().parse_args(["--execution-mode", "performance"]).execution_mode,
                         "performance")
        self.assertTrue(_parser().parse_args(["--mock-tts", "--acknowledgements"]).mock_tts)
        self.assertTrue(_parser().parse_args(["--acknowledgements"]).acknowledgements)
        self.assertTrue(_select_performance_mode("performance", "auto", 6.5, (0, 4096)))
        self.assertTrue(_select_performance_mode("performance", "elevenlabs", 6.5, (0, 4096)))
        self.assertFalse(_select_performance_mode("auto", "elevenlabs", 5.5, (0, 4096)))
        with self.assertRaisesRegex(RuntimeError, "6.5 GiB"):
            _select_performance_mode("performance", "elevenlabs", 5.5, (0, 4096))
        base = LLMConfig(model="qwen2.5:3b", keep_alive="0")
        self.assertEqual(_llm_config_for_execution(base, performance_mode=True).keep_alive, "5m")
        self.assertEqual(_llm_config_for_execution(base, performance_mode=False).keep_alive, "0")
        self.assertFalse(_select_performance_mode("auto", "auto", 6.49, (0, 4096)))
        self.assertTrue(_select_performance_mode("auto", "auto", 6.5, (100, 3000)))
        self.assertFalse(_select_performance_mode("auto", "auto", 8.0, (0, 2500)))
        with self.assertRaisesRegex(RuntimeError, "2,560 MiB free VRAM"):
            _select_performance_mode("performance", "auto", 8.0, (2000, 4096))


if __name__ == "__main__":
    unittest.main()
