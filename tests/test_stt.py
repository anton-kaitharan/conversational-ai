"""Deterministic audio, VAD, and STT tests; no microphone or model needed."""

from __future__ import annotations

import sys
import unittest
import os
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from santa.audio.capture import AudioCaptureError, MicrophoneCapture, resample_mono  # noqa: E402
from santa.asr.engine import (FasterWhisperConfig, FasterWhisperEngine, STTError,
                              cached_model_snapshot, resolve_model_download_root)  # noqa: E402
from santa.asr.cli import _QueuedUtterance, _pop_fresh  # noqa: E402
from santa.asr.cli import _QueuedUtterance, _pop_fresh  # noqa: E402
from santa.vad.segmenter import UtteranceSegmenter  # noqa: E402


class FakeVAD:
    def __init__(self) -> None:
        self.resets = 0

    def probability(self, frame: np.ndarray) -> float:
        return 0.9 if float(frame[0]) > 0.5 else 0.1

    def reset(self) -> None:
        self.resets += 1


class FakeWhisper:
    instances = 0

    def __init__(self, *_: object, **kwargs: object) -> None:
        type(self).instances += 1
        self.kwargs = kwargs

    def transcribe(self, audio: np.ndarray, **kwargs: object):
        self.audio = audio
        self.options = kwargs
        return iter([SimpleNamespace(text=" Hello Santa.")]), SimpleNamespace(
            language="en", language_probability=0.98
        )


class AudioTests(unittest.TestCase):
    def _write_model_snapshot(self, root: Path) -> Path:
        snapshot = root / "models--Systran--faster-whisper-base" / "snapshots" / "rev-1"
        snapshot.mkdir(parents=True)
        for name in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"):
            (snapshot / name).write_bytes(b"model asset")
        refs = snapshot.parent.parent / "refs"
        refs.mkdir()
        (refs / "main").write_text("rev-1", encoding="utf-8")
        return snapshot

    def test_cache_resolver_recognizes_faster_whisper_download_root_layout(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary) / "E" / "hf-cache"
            snapshot = self._write_model_snapshot(root)
            resolved = resolve_model_download_root(
                env={"HF_HOME": str(root)}, project_root=Path(temporary) / "project",
                user_home=Path(temporary) / "user"
            )
            self.assertEqual(resolved, root)
            self.assertEqual(cached_model_snapshot("Systran/faster-whisper-base", resolved), snapshot)

    def test_cache_resolver_honors_hf_hub_cache_and_legacy_alias(self) -> None:
        for variable in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
            with self.subTest(variable=variable), TemporaryDirectory() as temporary:
                root = Path(temporary) / "hub-cache"
                self._write_model_snapshot(root)
                self.assertEqual(
                    resolve_model_download_root("Systran/faster-whisper-base", env={variable: str(root)},
                                                project_root=Path(temporary) / "project"),
                    root,
                )

    def test_environment_config_passes_the_resolved_root_to_faster_whisper_download_root(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary) / "configured-cache"
            self._write_model_snapshot(root)
            with patch.dict(os.environ, {"HF_HUB_CACHE": str(root),
                                         "SANTA_ASR_MODEL": "Systran/faster-whisper-base"}, clear=False):
                config = FasterWhisperConfig.from_environment()
            captured = {}

            def factory(_model, **kwargs):
                captured.update(kwargs)
                return FakeWhisper()

            FasterWhisperEngine(config, model_factory=factory).load()
            self.assertEqual(Path(captured["download_root"]), root)

    def test_project_cache_is_preferred_over_windows_user_cache_when_both_exist(self) -> None:
        with TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            project_cache = project / ".models" / "huggingface"
            user_cache = Path(temporary) / "user" / ".cache" / "huggingface" / "hub"
            self._write_model_snapshot(project_cache)
            self._write_model_snapshot(user_cache)
            resolved = resolve_model_download_root(
                "Systran/faster-whisper-base", env={}, project_root=project,
                user_home=Path(temporary) / "user",
            )
            self.assertEqual(resolved, project_cache)

    def test_resampling_changes_length_and_preserves_float32(self) -> None:
        source = np.linspace(-1, 1, 4800, dtype=np.float32)
        converted = resample_mono(source, 48_000)
        self.assertEqual(converted.size, 1600)
        self.assertEqual(converted.dtype, np.float32)
        self.assertTrue(np.isfinite(converted).all())

    def test_capture_diagnostics_compare_pre_gain_and_post_gain_without_normalization(self) -> None:
        class Stream:
            active = True
            def __init__(self, **kwargs): self.callback = kwargs["callback"]
            def start(self): self.callback(np.full((1024, 1), 0.1, dtype=np.float32), 1024, None, None)
            def stop(self): self.active = False
            def close(self): pass

        sounddevice = SimpleNamespace(
            check_input_settings=Mock(),
            query_devices=Mock(return_value={"max_input_channels": 1, "default_samplerate": 16_000}),
            InputStream=Stream,
        )
        capture = MicrophoneCapture(device=2, gain=2.0)
        with patch.dict(sys.modules, {"sounddevice": sounddevice}):
            capture.start()
            processed, raw, metrics = capture.read_with_diagnostics()
            capture.stop()
        self.assertEqual(raw.dtype, np.float32)
        self.assertEqual(processed.dtype, np.float32)
        self.assertAlmostEqual(metrics["raw_rms"], 0.1, places=5)
        self.assertAlmostEqual(metrics["rms_after_gain"], 0.2, places=5)
        self.assertAlmostEqual(float(np.max(processed)), 0.2, places=5)
        self.assertEqual(metrics["clipping_percent"], 0.0)

    def test_capture_queue_is_bounded_and_counts_dropped_blocks(self) -> None:
        capture = MicrophoneCapture(queue_blocks=1)
        capture._stream = SimpleNamespace(active=True)
        first = np.zeros((4, 1), dtype=np.float32)
        capture._callback(first, 4, None, None)
        capture._callback(first, 4, None, "input overflow")
        self.assertEqual(capture._queue.qsize(), 1)
        self.assertEqual(capture.dropped_blocks, 1)
        with self.assertRaisesRegex(AudioCaptureError, "input overflow"):
            capture.read()

    def test_stop_closes_stream_even_when_stream_reports_error(self) -> None:
        capture = MicrophoneCapture()
        stream = SimpleNamespace(stop=Mock(side_effect=RuntimeError("removed")), close=Mock())
        capture._stream = stream
        with self.assertRaisesRegex(RuntimeError, "removed"):
            capture.stop()
        stream.close.assert_called_once()
        self.assertIsNone(capture._stream)

    def test_failed_stream_start_closes_device(self) -> None:
        stream = SimpleNamespace(start=Mock(side_effect=RuntimeError("device disappeared")), close=Mock())
        sounddevice = SimpleNamespace(
            check_input_settings=Mock(),
            query_devices=Mock(return_value={"max_input_channels": 1, "default_samplerate": 16_000}),
            InputStream=Mock(return_value=stream),
        )
        capture = MicrophoneCapture(device=2)
        with unittest.mock.patch.dict(sys.modules, {"sounddevice": sounddevice}):
            with self.assertRaisesRegex(AudioCaptureError, "Unable to open microphone"):
                capture.start()
        stream.close.assert_called_once()
        self.assertIsNone(capture._stream)


class SegmenterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.vad = FakeVAD()
        self.segmenter = UtteranceSegmenter(
            self.vad,
            pre_roll_ms=64,
            silence_ms=96,
            min_speech_ms=64,
            max_utterance_ms=320,
        )

    def frame(self, speech: bool) -> np.ndarray:
        return np.full(512, 1.0 if speech else 0.0, dtype=np.float32)

    def test_preserves_preroll_and_emits_after_end_silence(self) -> None:
        timestamp = 0.0
        for frame in [self.frame(False), self.frame(False), self.frame(True), self.frame(True)]:
            self.assertIsNone(self.segmenter.process_frame(frame, now=timestamp))
            timestamp += 0.032
        result = None
        for _ in range(3):
            result = self.segmenter.process_frame(self.frame(False), now=timestamp)
            timestamp += 0.032
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.audio.size, 7 * 512)
        self.assertAlmostEqual(result.endpoint_latency_seconds, 0.096, delta=0.01)
        self.assertFalse(result.truncated)
        self.assertEqual(self.vad.resets, 1)

    def test_raw_and_gained_samples_remain_aligned_through_preroll_and_endpoint(self) -> None:
        timestamp = 0.0
        for active in (False, False, True, True):
            self.assertIsNone(self.segmenter.process_frame(
                self.frame(active), raw_frame=np.full(512, 0.1 if active else 0.01, dtype=np.float32), now=timestamp
            ))
            timestamp += 0.032
        result = None
        for _ in range(3):
            result = self.segmenter.process_frame(
                self.frame(False), raw_frame=np.full(512, 0.01, dtype=np.float32), now=timestamp
            )
            timestamp += 0.032
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.raw_audio.size, result.audio.size)
        self.assertAlmostEqual(float(result.raw_audio[0]), 0.01)
        self.assertAlmostEqual(float(result.raw_audio[2 * 512]), 0.1)
        self.assertAlmostEqual(result.vad_confidence or 0, 0.9)
        self.assertEqual(result.speech_frames, 2)

    def test_rejects_silence_and_short_noise(self) -> None:
        self.assertIsNone(self.segmenter.process_frame(self.frame(False)))
        self.assertIsNone(self.segmenter.process_frame(self.frame(True)))
        result = None
        for _ in range(3):
            result = self.segmenter.process_frame(self.frame(False))
        self.assertIsNone(result)
        self.assertFalse(self.segmenter.active)

    def test_maximum_utterance_duration_splits_and_resets(self) -> None:
        result = None
        for _ in range(12):
            result = self.segmenter.process_frame(self.frame(True))
            if result:
                break
        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result.truncated)
        self.assertFalse(self.segmenter.active)

    def test_stream_process_handles_partial_frame_remainders(self) -> None:
        self.segmenter.process(self.frame(False)[:200])
        self.assertIsNotNone(self.segmenter._pending)
        self.segmenter.process(self.frame(False)[200:])
        self.assertEqual(len(self.segmenter._pending), 0)

    def test_consecutive_utterances_reset_preroll_and_vad_state(self) -> None:
        frames = []
        for _ in range(2):
            frames.extend([self.frame(False), self.frame(False), self.frame(True), self.frame(True)])
            frames.extend(self.frame(False) for _ in range(3))
        result = self.segmenter.process(np.concatenate(frames))
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].audio.size, 7 * 512)
        self.assertEqual(result[1].audio.size, 7 * 512)
        self.assertEqual(self.vad.resets, 2)


class STTEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeWhisper.instances = 0
        self.engine = FasterWhisperEngine(FasterWhisperConfig(), model_factory=FakeWhisper)

    def test_reuses_model_and_returns_structured_result(self) -> None:
        audio = np.ones(16_000, dtype=np.float32)
        first = self.engine.transcribe(audio, language="en")
        second = self.engine.transcribe(audio, language="ml")
        self.assertEqual(first.text, "Hello Santa.")
        self.assertEqual(first.language, "en")
        self.assertFalse(self.engine._model.options["condition_on_previous_text"])
        self.assertEqual(self.engine._model.options["no_speech_threshold"], 0.6)
        self.assertFalse(self.engine._model.options["condition_on_previous_text"])
        self.assertEqual(self.engine._model.options["no_speech_threshold"], 0.6)
        self.assertEqual(first.language_probability, 0.98)
        self.assertEqual(first.audio_seconds, 1.0)
        self.assertIsNotNone(first.cpu_utilization_percent)
        self.assertEqual(FakeWhisper.instances, 1)
        self.assertEqual(second.text, "Hello Santa.")

    def test_optional_contextual_vocabulary_prompt_is_passed_without_response_hints(self) -> None:
        prompt = "Santa Claus, Christmas, reindeer, sleigh, North Pole"
        engine = FasterWhisperEngine(FasterWhisperConfig(initial_prompt=prompt), model_factory=FakeWhisper)
        engine.transcribe(np.ones(16_000, dtype=np.float32), language="en")
        self.assertEqual(engine._model.options["initial_prompt"], prompt)
        self.assertNotIn("wish list", engine._model.options["initial_prompt"].lower())

    def test_empty_audio_does_not_load_model(self) -> None:
        result = self.engine.transcribe(np.zeros(0, dtype=np.float32))
        self.assertEqual(result.text, "")
        self.assertEqual(FakeWhisper.instances, 0)

    def test_weak_audio_is_rejected_before_model_load(self) -> None:
        engine = FasterWhisperEngine(
            FasterWhisperConfig(min_audio_rms=0.01), model_factory=FakeWhisper
        )
        result = engine.transcribe(np.zeros(16_000, dtype=np.float32))
        self.assertEqual(result.text, "")
        self.assertIn("below minimum", result.rejected_reason or "")
        self.assertEqual(FakeWhisper.instances, 0)

    def test_no_segments_are_reported_as_no_speech_rejection(self) -> None:
        class SilentWhisper(FakeWhisper):
            def transcribe(self, audio, **kwargs):
                return iter(()), SimpleNamespace(language="en", language_probability=0.1)
        engine = FasterWhisperEngine(FasterWhisperConfig(), model_factory=SilentWhisper)
        result = engine.transcribe(np.ones(16_000, dtype=np.float32), language="en")
        self.assertEqual(result.rejected_reason, "no-speech rejection")

    def test_highly_repetitive_hallucinated_transcript_is_rejected(self) -> None:
        class RepetitiveWhisper(FakeWhisper):
            def transcribe(self, audio, **kwargs):
                return iter([SimpleNamespace(text="Santa Santa Santa Santa Santa Santa Santa Santa.")]), SimpleNamespace(
                    language="en", language_probability=0.99,
                )

        engine = FasterWhisperEngine(FasterWhisperConfig(), model_factory=RepetitiveWhisper)
        result = engine.transcribe(np.ones(16_000, dtype=np.float32), language="en")
        self.assertIn("repetitive transcript", result.rejected_reason or "")

    def test_stale_queued_utterances_are_dropped_without_replaying(self) -> None:
        waiting = deque([_QueuedUtterance("old", 1.0), _QueuedUtterance("fresh", 9.0)])
        item = _pop_fresh(waiting, now=10.0, max_age=2.0)
        self.assertEqual(item.utterance, "fresh")
        self.assertIsNone(_pop_fresh(waiting, now=10.0, max_age=2.0))

    def test_weak_audio_is_rejected_before_model_load(self) -> None:
        engine = FasterWhisperEngine(
            FasterWhisperConfig(min_audio_rms=0.01), model_factory=FakeWhisper
        )
        result = engine.transcribe(np.zeros(16_000, dtype=np.float32))
        self.assertEqual(result.text, "")
        self.assertIn("below minimum", result.rejected_reason or "")
        self.assertEqual(FakeWhisper.instances, 0)

    def test_stale_queued_utterances_are_dropped_without_replaying(self) -> None:
        waiting = deque([
            _QueuedUtterance("old", 1.0),
            _QueuedUtterance("fresh", 9.0),
        ])
        item = _pop_fresh(waiting, now=10.0, max_age=2.0)
        self.assertEqual(item.utterance, "fresh")
        self.assertIsNone(_pop_fresh(waiting, now=10.0, max_age=2.0))

    def test_rejects_unsupported_language_and_sample_rate(self) -> None:
        with self.assertRaises(ValueError):
            self.engine.transcribe(np.ones(4), language="fr")
        with self.assertRaises(ValueError):
            self.engine.transcribe(np.ones(4), sample_rate=48_000)

    def test_model_load_errors_are_actionable(self) -> None:
        broken = FasterWhisperEngine(
            FasterWhisperConfig(), model_factory=Mock(side_effect=OSError("model missing"))
        )
        with self.assertRaisesRegex(STTError, "Unable to load Faster Whisper"):
            broken.load()

    def test_transcription_errors_are_wrapped(self) -> None:
        class BrokenModel(FakeWhisper):
            def transcribe(self, *_: object, **__: object):
                raise RuntimeError("inference failed")

        engine = FasterWhisperEngine(FasterWhisperConfig(), model_factory=BrokenModel)
        with self.assertRaisesRegex(STTError, "transcription failed"):
            engine.transcribe(np.ones(100, dtype=np.float32))


if __name__ == "__main__":
    unittest.main()
