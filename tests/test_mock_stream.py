"""Tests for mock ElevenLabs PCM delivery without network or ML imports."""

from __future__ import annotations

import sys
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.tts.mock_stream import speak_mock_stream  # noqa: E402
from santa.voice.workers import SequentialStageRunner  # noqa: E402
from santa.tts.elevenlabs import (  # noqa: E402
    ElevenLabsAuthenticationError,
    ElevenLabsTimeout,
)


class MockStreamingTests(unittest.TestCase):
    def test_chunked_silent_pcm_uses_local_output_and_never_loads_ml(self) -> None:
        writes = []
        events = []

        class FakeOutput:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def start(self):
                events.append("start")

            def write(self, chunk):
                writes.append(chunk)
                events.append("write")

            def stop(self):
                events.append("stop")

            def close(self):
                events.append("close")

        with patch("santa.tts.mock_stream.importlib.import_module",
                   return_value=SimpleNamespace(RawOutputStream=FakeOutput)) as loader:
            result = speak_mock_stream(
                output_device=4,
                on_audio_handoff=lambda: events.append("handoff"),
                sleep=lambda _duration: None,
                chunk_count=3,
                frames_per_chunk=4,
            )
        self.assertEqual(loader.call_args.args, ("sounddevice",))
        self.assertEqual(len(writes), 3)
        self.assertTrue(all(chunk == bytes(8) for chunk in writes))
        self.assertEqual(events[:5], ["start", "write", "handoff", "write", "write"])
        self.assertEqual(events[-2:], ["stop", "close"])
        self.assertEqual(result["provider"], "mock-elevenlabs-stream")
        self.assertEqual(result["api_request_count"], 0)
        self.assertGreater(result["first_audio_seconds"], 0)
        self.assertEqual(result["audio_seconds"], 12 / 24_000)

    def test_invalid_mock_stream_parameters_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "positive"):
            speak_mock_stream(output_device=None, on_audio_handoff=Mock(), chunk_count=0)


class ExclusiveElevenLabsFailureTests(unittest.TestCase):
    def test_runner_unavailable_notice_absence_is_graceful_and_model_free(self) -> None:
        from santa.voice.failure_audio import play_cached_service_notice

        result = play_cached_service_notice(None, output_device=4, on_audio_handoff=Mock())
        self.assertTrue(result["no_audio"])

    def test_auth_failure_never_invokes_local_fallback_and_returns_no_audio(self) -> None:
        for error in (ElevenLabsAuthenticationError("auth"), ElevenLabsTimeout("offline")):
            with self.subTest(error=type(error).__name__):
                handoff = Mock()

                class FakeHybrid:
                    provider = "elevenlabs"
                    _remote = SimpleNamespace(request_count=0, characters_sent=0)

                    def speak(self, *_args, **_kwargs):
                        self._remote.request_count += 1
                        self._remote.characters_sent += 20
                        raise error

                runner = SequentialStageRunner(tts_provider="elevenlabs", play_audio=True)
                runner._hybrid_tts = FakeHybrid()
                with patch("santa.voice.failure_audio.play_cached_service_notice",
                           return_value={"audio_played": False, "no_audio": True,
                                         "playback_seconds": 0.0}) as notice, \
                     patch.object(runner, "_run", side_effect=AssertionError("Kokoro worker must not start")):
                    result = runner.speak("safe reply", handoff)
                notice.assert_called_once()
                handoff.assert_not_called()
                self.assertEqual(result["provider"], "elevenlabs")
                self.assertTrue(result["no_audio"])
                self.assertEqual(result["fallback_reason"], type(error).__name__)
                self.assertEqual(result["api_request_count"], 1)
                self.assertEqual(result["characters_sent"], 20)

    def test_strict_provider_imports_and_speaks_without_torch_or_kokoro(self) -> None:
        snippet = r'''
import sys
sys.path.insert(0, "src")
import santa.voice.cli
from santa.voice.workers import SequentialStageRunner
from santa.tts.hybrid import HybridTTSEngine
from types import SimpleNamespace
class Remote:
    request_count = 0
    characters_sent = 0
    def speak_streaming(self, text, *, output_device=None, on_audio_start=None):
        self.request_count += 1
        self.characters_sent += len(text)
        if on_audio_start: on_audio_start()
        return SimpleNamespace(metrics=SimpleNamespace(synthesis_seconds=.02, real_time_factor=.1,
            process_memory_peak_bytes=47 * 1024**2), audio_seconds=.2)
local = lambda *_args: (_ for _ in ()).throw(AssertionError("local TTS invoked"))
engine = HybridTTSEngine(provider="elevenlabs", remote_factory=Remote, local_speak=local)
runner = SequentialStageRunner(tts_provider="elevenlabs")
runner._hybrid_tts = engine
result = runner.speak("safe reply", lambda: None)
assert result["provider"] == "elevenlabs"
assert "torch" not in sys.modules
assert "santa.tts.kokoro" not in sys.modules
'''
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        env["ELEVENLABS_API_KEY"] = "test-only-key"
        completed = subprocess.run([sys.executable, "-c", snippet], cwd=ROOT,
                                   env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_cached_notice_path_is_bounded_and_uses_existing_audio_dependencies(self) -> None:
        from santa.voice.failure_audio import MAX_NOTICE_BYTES, play_cached_service_notice

        handoff = Mock()
        with patch("pathlib.Path.is_file", return_value=True), \
             patch("pathlib.Path.stat", return_value=SimpleNamespace(st_size=MAX_NOTICE_BYTES + 1)):
            result = play_cached_service_notice(Path("service-down.wav"), output_device=4,
                                                on_audio_handoff=handoff)
        self.assertTrue(result["no_audio"])
        handoff.assert_not_called()


if __name__ == "__main__":
    unittest.main()
