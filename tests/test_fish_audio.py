"""Fish Audio validation tests use in-memory responses only."""

import io
import json
import sys
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.tts.fish_audio import FishAudioClient, FishAudioError, MODEL_ID, VOICE_ID, _audio_offset, configured_api_key


def wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b"\x00\x00" * 1600)
    return buffer.getvalue()


class FishAudioTests(unittest.TestCase):
    def setUp(self):
        # In-memory fixtures do not contact the provider; live guard has separate tests.
        guard = patch('santa.cloud_dashboard.network_guard.require_loopback')
        guard.start(); self.addCleanup(guard.stop)
    def test_key_alias_is_supported_without_network(self):
        with patch.dict("os.environ", {"FISH_AUDIO_API_KEY": "test-only"}, clear=True):
            self.assertTrue(configured_api_key() == "test-only")

    def test_wav_request_and_measurements(self):
        opener = Mock(return_value=io.BytesIO(wav_bytes()))
        result = FishAudioClient("secret", opener=opener).synthesize("Hello!")
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.fish.audio/v1/tts")
        self.assertEqual(request.get_header("Model"), MODEL_ID)
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(json.loads(request.data), {"text": "Hello!", "reference_id": VOICE_ID, "format": "wav"})
        self.assertAlmostEqual(result.duration_seconds, 0.1)
        self.assertGreaterEqual(result.generation_seconds, result.first_audio_seconds)
        self.assertIsNotNone(_audio_offset(result.wav))
        opener.assert_called_once()

    def test_billing_and_auth_failures_are_sanitized_and_not_retried(self):
        for status in (401, 402, 403, 404, 429):
            with self.subTest(status=status):
                opener = Mock(side_effect=urllib.error.HTTPError("secret-url", status, "secret", {}, None))
                with self.assertRaises(FishAudioError) as caught:
                    FishAudioClient("secret", opener=opener).synthesize("Hello")
                self.assertNotIn("secret", str(caught.exception))
                self.assertIn(str(status), str(caught.exception))
                opener.assert_called_once()

    def test_paid_model_or_other_voice_is_rejected_before_network(self):
        opener = Mock()
        for options in ({"model_id": "s3-pro"}, {"voice_id": "other"}):
            with self.assertRaises(FishAudioError):
                FishAudioClient("secret", opener=opener, **options)
        opener.assert_not_called()

    def test_network_and_invalid_audio_are_fail_closed(self):
        opener = Mock(side_effect=urllib.error.URLError("secret"))
        with self.assertRaisesRegex(FishAudioError, "network or timeout"):
            FishAudioClient("secret", opener=opener).synthesize("Hello")
        with self.assertRaisesRegex(FishAudioError, "valid PCM WAV"):
            FishAudioClient("secret", opener=Mock(return_value=io.BytesIO(b"not audio"))).synthesize("Hello")
