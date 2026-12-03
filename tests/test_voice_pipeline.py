"""Hardware-free tests for half-duplex state and conversation orchestration."""

from __future__ import annotations

import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.voice.pipeline import VoiceConversationPipeline, VoicePipelineError  # noqa: E402
from santa.voice.state import ConversationState, ConversationStateMachine, InvalidStateTransition  # noqa: E402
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

    def test_complete_turn_is_sequential_and_returns_stage_metrics(self) -> None:
        result = self.pipeline.accept_utterance("turn-1", [0.1, 0.2], endpoint_seconds=0.6,
                                                vad_load_seconds=0.3)
        self.assertEqual(result[:2], ("I would like a red bicycle.", "A red bicycle sounds wonderful!"))
        metrics = result[2]
        self.assertEqual(metrics.asr_load_seconds, 1.0)
        self.assertEqual(metrics.llm_first_token_seconds, 0.1)
        self.assertEqual(metrics.llm_first_sentence_seconds, 0.2)
        self.assertEqual(metrics.real_time_factor, 0.56)
        self.assertIsNotNone(metrics.playback_start_seconds)
        self.assertGreaterEqual(metrics.end_to_end_to_speech_seconds, 0.6)
        self.assertEqual(self.pipeline.state, ConversationState.LISTENING)
        self.assertLess(self.states.index(ConversationState.SPEAKING),
                        len(self.states) - 1)
        self.assertEqual(self.played, ["A red bicycle sounds wonderful!"])

    def test_duplicate_utterances_are_only_processed_once(self) -> None:
        self.pipeline.accept_utterance("same", [0.1])
        before = self.pipeline.state
        self.assertIsNone(self.pipeline.accept_utterance("same", [0.2]))
        self.assertEqual(before, self.pipeline.state)
        self.pipeline._transcribe.assert_called_once()

    def test_weak_transcript_returns_to_listening_without_llm_or_tts(self) -> None:
        self.pipeline._transcribe.return_value = Transcript(text="", rejected_reason="weak audio")
        self.assertIsNone(self.pipeline.accept_utterance("quiet", [0.0]))
        self.pipeline._generate.assert_not_called()
        self.assertEqual(self.played, [])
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

    def test_cannot_accept_new_audio_while_not_listening(self) -> None:
        self.pipeline.machine.transition(ConversationState.SPEECH_DETECTED)
        self.pipeline.machine.transition(ConversationState.TRANSCRIBING)
        with self.assertRaises(InvalidStateTransition):
            self.pipeline.accept_utterance("overlap", [0.1])


class WorkerSafetyTests(unittest.TestCase):
    def test_preflight_refuses_to_start_stage_below_required_ram(self) -> None:
        runner = SequentialStageRunner()
        with unittest.mock.patch("santa.voice.workers._available_gib", return_value=3.9):
            with self.assertRaisesRegex(StageWorkerError, "needs 4.0 GiB"):
                runner.speak("Merry Christmas", lambda: None)

    def test_parser_exposes_resource_aware_execution_modes(self) -> None:
        from santa.voice.cli import _parser, _select_performance_mode

        self.assertEqual(_parser().parse_args([]).execution_mode, "auto")
        self.assertEqual(_parser().parse_args(["--execution-mode", "sequential"]).execution_mode,
                         "sequential")
        self.assertEqual(_parser().parse_args(["--execution-mode", "performance"]).execution_mode,
                         "performance")
        self.assertFalse(_select_performance_mode("auto", "auto", 6.49, (0, 4096)))
        self.assertTrue(_select_performance_mode("auto", "auto", 6.5, (100, 3000)))
        self.assertFalse(_select_performance_mode("auto", "auto", 8.0, (0, 2500)))
        with self.assertRaisesRegex(RuntimeError, "2,560 MiB free VRAM"):
            _select_performance_mode("performance", "auto", 8.0, (2000, 4096))


if __name__ == "__main__":
    unittest.main()
