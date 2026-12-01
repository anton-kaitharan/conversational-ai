"""Unit tests for the TTS contract and the Kokoro adapter with a fake backend."""

from __future__ import annotations

import sys
import tempfile
import unittest
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.tts.kokoro import KokoroTTSEngine, TTSConfig, TTSError, _parse_device  # noqa: E402


class FakeTensor:
    def __init__(self, values: array) -> None:
        self.values = values

    def detach(self) -> "FakeTensor":
        return self

    def cpu(self) -> "FakeTensor":
        return self

    def numpy(self) -> array:
        return self.values


class FakeModel:
    instances = 0

    def __init__(self, **_: object) -> None:
        type(self).instances += 1

    def to(self, _device: str) -> "FakeModel":
        return self

    def eval(self) -> "FakeModel":
        return self


class FakePipeline:
    created: list["FakePipeline"] = []

    def __init__(self, *, lang_code: str, model: FakeModel, **_: object) -> None:
        self.lang_code = lang_code
        self.model = model
        self.voices: list[str] = []
        self.last_speed: float | None = None
        self.last_voice: str | None = None
        self.created.append(self)

    def load_voice(self, voice: str) -> FakeTensor:
        self.voices.append(voice)
        return FakeTensor(array("f", [0.0]))

    def __call__(self, text: str, *, voice: str, speed: float, split_pattern: str):
        self.last_voice = voice
        self.last_speed = speed
        self.last_split_pattern = split_pattern
        return iter(
            [
                ("Ho, ho, ho!", "hˈoʊ", FakeTensor(array("f", [0.1] * 24_000))),
                ("Merry Christmas!", "mˈɛɹi", FakeTensor(array("f", [0.2] * 12_000))),
            ]
        )


class TTSAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeModel.instances = 0
        FakePipeline.created = []
        self.engine = KokoroTTSEngine(
            TTSConfig(), model_factory=FakeModel, pipeline_factory=FakePipeline
        )

    def test_generates_sentence_chunks_and_reuses_one_model_across_languages(self) -> None:
        result_us = self.engine.synthesize("A sentence. Another sentence.", speed=0.9)
        result_uk = self.engine.synthesize("A sentence.", voice="bm_george")

        self.assertEqual(len(result_us.chunks), 2)
        self.assertAlmostEqual(result_us.audio_seconds, 1.5)
        self.assertEqual(result_us.chunks[0].text, "Ho, ho, ho!")
        self.assertEqual(result_us.metrics.real_time_factor, result_us.metrics.synthesis_seconds / 1.5)
        self.assertEqual(result_uk.voice, "bm_george")
        self.assertEqual(FakeModel.instances, 1)
        self.assertEqual([item.lang_code for item in FakePipeline.created], ["a", "b"])
        self.assertIs(FakePipeline.created[0].model, FakePipeline.created[1].model)
        self.assertEqual(FakePipeline.created[0].last_speed, 0.9)

    def test_rejects_empty_text_unknown_language_and_invalid_speed(self) -> None:
        with self.assertRaises(ValueError):
            self.engine.synthesize("   ")
        with self.assertRaises(ValueError):
            self.engine.synthesize("Hi", voice="jf_alpha")
        with self.assertRaises(ValueError):
            self.engine.synthesize("Hi", speed=2.1)

    def test_numeric_output_device_setting_is_parsed_as_id(self) -> None:
        self.assertEqual(_parse_device("16"), 16)
        self.assertEqual(_parse_device("Speakers"), "Speakers")
        self.assertIsNone(_parse_device(" "))

    def test_missing_kokoro_package_has_actionable_error(self) -> None:
        engine = KokoroTTSEngine(TTSConfig())
        with unittest.mock.patch("builtins.__import__", side_effect=ImportError("missing")):
            with self.assertRaisesRegex(TTSError, "dependencies are missing"):
                engine.load()

    def test_writes_wav_through_soundfile(self) -> None:
        result = self.engine.synthesize("A sentence.")
        write = Mock()
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "nested" / "sample.wav"
            fake_numpy = SimpleNamespace(concatenate=Mock(return_value=array("f", [0.1, 0.2])))
            with unittest.mock.patch.dict(
                sys.modules,
                {"soundfile": SimpleNamespace(write=write), "numpy": fake_numpy},
            ):
                saved = self.engine.save_wav(result, output)
                self.assertEqual(saved, output.resolve())
                self.assertTrue(saved.parent.is_dir())
        write.assert_called_once()

    def test_writes_sentence_level_wavs(self) -> None:
        result = self.engine.synthesize("Two sentence lines.")
        write = Mock()
        with tempfile.TemporaryDirectory() as temp_dir:
            with unittest.mock.patch.dict(sys.modules, {"soundfile": SimpleNamespace(write=write)}):
                paths = self.engine.save_sentence_wavs(result, Path(temp_dir), "sample")
        self.assertEqual([path.name for path in paths], ["sample_sentence_01.wav", "sample_sentence_02.wav"])
        self.assertEqual(write.call_count, 2)

    def test_playback_uses_selected_output_device_for_each_sentence(self) -> None:
        player = Mock()
        engine = KokoroTTSEngine(
            TTSConfig(), model_factory=FakeModel, pipeline_factory=FakePipeline, player=player
        )
        result = engine.speak("A sentence.", voice="am_michael", output_device="Speakers")
        self.assertEqual(result.voice, "am_michael")
        self.assertEqual(player.play.call_count, 2)
        self.assertEqual(player.play.call_args.kwargs["device"], "Speakers")
        self.assertTrue(player.play.call_args.kwargs["blocking"])


if __name__ == "__main__":
    unittest.main()
