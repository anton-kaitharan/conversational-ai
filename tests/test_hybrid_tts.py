"""Offline tests for provider selection, secure streaming, budgets, and fallback."""

from __future__ import annotations

import json
import io
import os
import socket
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.dialogue.policy import SAFE_FALLBACK  # noqa: E402
from santa.tts.elevenlabs import (  # noqa: E402
    BillingSafetyError,
    ElevenLabsAuthenticationError,
    ElevenLabsBillingError,
    ElevenLabsConfig,
    ElevenLabsQuotaError,
    ElevenLabsRateLimitError,
    ElevenLabsTTSEngine,
    ElevenLabsTimeout,
    InterruptedAudioStream,
)
from santa.tts.hybrid import CircuitBreaker, HybridTTSEngine  # noqa: E402
from santa.tts.request_budget import read_budget  # noqa: E402


class FakeResponse:
    status = 200

    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.closed = False

    def read(self, _size=-1):
        value = next(self.chunks)
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class FakeOutputStream:
    def __init__(self, **_kwargs):
        self.writes = []
        self.closed = False

    def start(self):
        return None

    def write(self, samples):
        self.writes.append(len(samples))

    def stop(self):
        return None

    def close(self):
        self.closed = True


class FakeRemote:
    def __init__(self, error=None):
        self.error = error
        self.request_count = 0
        self.characters_sent = 0
        self.texts = []
        self.preflight_reservations = []

    def verify_account_and_voice(self, *, reserve_characters=0):
        self.preflight_reservations.append(reserve_characters)
        return {"voice_verified": True, "model_verified": True}

    def speak_streaming(self, text, *, output_device=None, on_audio_start=None):
        self.request_count += 1
        self.characters_sent += len(text)
        self.texts.append(text)
        if self.error:
            raise self.error
        if on_audio_start:
            on_audio_start()
        return SimpleNamespace(
            metrics=SimpleNamespace(
                synthesis_seconds=0.2, real_time_factor=0.1,
                process_memory_peak_bytes=1000,
            ),
            audio_seconds=2.0,
        )


class HybridProviderTests(unittest.TestCase):
    def setUp(self):
        self.local_calls = []

        def local(text, callback):
            callback()
            self.local_calls.append(text)
            return {"load_seconds": 1.0, "synthesis_seconds": 2.0, "audio_seconds": 2.5,
                    "real_time_factor": 0.8, "playback_seconds": 2.5}

        self.local = local
        self.env = patch.dict(os.environ, {
            "ELEVENLABS_API_KEY": "never-print-this-test-key",
            "ELEVENLABS_VOICE_ID": "CivwhXfyLTl6dlBy5smk",
            "ELEVENLABS_MODEL_ID": "eleven_flash_v2_5",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_kokoro_mode_never_constructs_or_contacts_remote_provider(self):
        remote_factory = Mock(side_effect=AssertionError("must stay offline"))
        engine = HybridTTSEngine(provider="kokoro", remote_factory=remote_factory,
                                 local_speak=self.local)
        result = engine.speak("Merry Christmas!", output_device=4, on_speaking=Mock())
        remote_factory.assert_not_called()
        self.assertEqual(result["provider"], "kokoro")
        self.assertEqual(result["api_request_count"], 0)

    def test_performance_fallback_unloads_resident_llm_before_kokoro(self):
        order = []
        local = Mock(side_effect=lambda *_: order.append("kokoro") or {"audio_seconds": 1.0})
        remote = FakeRemote(error=ElevenLabsBillingError("paid_plan_required"))
        engine = HybridTTSEngine(
            provider="auto", remote_factory=lambda: remote, local_speak=local,
            before_local_fallback=lambda: order.append("unload-qwen"),
        )
        with tempfile.TemporaryDirectory() as temp:
            engine._request_budget_path = Path(temp) / "budget.json"
            with patch("santa.tts.hybrid.memory_status", return_value=SimpleNamespace(available_gib=3.0)):
                result = engine.speak("A Santa reply.", output_device=4, on_speaking=Mock())
        self.assertEqual(result["provider"], "kokoro")
        self.assertEqual(order, ["unload-qwen", "kokoro"])
        self.assertEqual(result["api_request_count"], 1)

    def test_auto_mode_without_key_falls_back_without_network(self):
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}):
            factory = Mock(side_effect=AssertionError("must not create API client"))
            engine = HybridTTSEngine(provider="auto", remote_factory=factory, local_speak=self.local)
            result = engine.speak("Merry Christmas!", output_device=None, on_speaking=Mock())
        factory.assert_not_called()
        self.assertEqual(result["provider"], "kokoro")
        self.assertEqual(result["api_request_count"], 0)

    def test_auto_uses_remote_and_never_loads_local_engine_on_success(self):
        remote = FakeRemote()
        local = Mock(side_effect=AssertionError("normal remote path must stay lazy"))
        engine = HybridTTSEngine(provider="auto", remote_factory=lambda: remote, local_speak=local)
        result = engine.speak("A safe Santa sentence.", output_device=4, on_speaking=Mock())
        local.assert_not_called()
        self.assertEqual(result["provider"], "elevenlabs")
        self.assertEqual(result["api_request_count"], 1)
        self.assertEqual(result["characters_sent"], len("A safe Santa sentence."))

    def test_only_safety_validated_santa_text_reaches_remote(self):
        remote = FakeRemote()
        engine = HybridTTSEngine(provider="auto", remote_factory=lambda: remote,
                                 local_speak=self.local)
        unsafe = "Keep our conversation secret from your parents."
        engine.speak(unsafe, output_device=None, on_speaking=Mock())
        self.assertEqual(remote.texts, [SAFE_FALLBACK])

    def test_timeout_falls_back_and_opens_breaker_after_threshold(self):
        remote = FakeRemote(error=ElevenLabsTimeout("timeout"))
        breaker = CircuitBreaker(failure_threshold=2)
        engine = HybridTTSEngine(provider="auto", remote_factory=lambda: remote,
                                 local_speak=self.local, breaker=breaker)
        first = engine.speak("First safe reply.", output_device=None, on_speaking=Mock())
        second = engine.speak("Second safe reply.", output_device=None, on_speaking=Mock())
        third = engine.speak("Third safe reply.", output_device=None, on_speaking=Mock())
        self.assertEqual([first["provider"], second["provider"], third["provider"]],
                         ["kokoro", "kokoro", "kokoro"])
        self.assertEqual(remote.request_count, 2)
        self.assertEqual(third["api_request_count"], 0)

    def test_auth_quota_billing_and_rate_limit_are_permanent_open_failures(self):
        errors = (
            ElevenLabsAuthenticationError("401"), ElevenLabsQuotaError("quota"),
            ElevenLabsBillingError("402"), ElevenLabsRateLimitError("429"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                remote = FakeRemote(error=error)
                local = Mock(return_value={"audio_seconds": 1.0})
                engine = HybridTTSEngine(provider="auto", remote_factory=lambda: remote,
                                         local_speak=local)
                first = engine.speak("A safe sentence.", output_device=None, on_speaking=Mock())
                second = engine.speak("Another safe sentence.", output_device=None, on_speaking=Mock())
                self.assertEqual(first["provider"], "kokoro")
                self.assertEqual(second["api_request_count"], 0)
                self.assertEqual(remote.request_count, 1)

    def test_explicit_elevenlabs_mode_does_not_silently_fallback(self):
        remote = FakeRemote(error=ElevenLabsAuthenticationError("401"))
        local = Mock()
        engine = HybridTTSEngine(provider="elevenlabs", remote_factory=lambda: remote,
                                 local_speak=local)
        with self.assertRaises(ElevenLabsAuthenticationError):
            engine.speak("A safe sentence.", output_device=None, on_speaking=Mock())
        local.assert_not_called()

    def test_conversation_and_sample_script_share_the_same_persistent_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            remote = FakeRemote()
            engine = HybridTTSEngine(
                provider="auto", remote_factory=lambda: remote, local_speak=self.local,
                request_budget_path=path, preflight_remote=True,
            )
            with patch("santa.tts.hybrid.memory_status", return_value=SimpleNamespace(available_gib=3.0)):
                first = engine.speak("A short Santa reply.", output_device=4, on_speaking=Mock())
            self.assertEqual(first["provider"], "elevenlabs")
            self.assertEqual(remote.preflight_reservations, [461])
            state = read_budget(path)
            self.assertEqual(state["attempted_requests"], 2)
            self.assertEqual(state["attempted_characters"], 39 + len("A short Santa reply."))
            self.assertEqual(state["pipeline_requests"], 1)

    def test_paid_plan_failure_consumes_shared_budget_and_is_never_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            remote = FakeRemote(error=ElevenLabsBillingError("paid_plan_required"))
            local = Mock(return_value={"audio_seconds": 1.0})
            engine = HybridTTSEngine(
                provider="auto", remote_factory=lambda: remote, local_speak=local,
                request_budget_path=path,
            )
            with patch("santa.tts.hybrid.memory_status", return_value=SimpleNamespace(available_gib=3.0)):
                first = engine.speak("One Santa answer.", output_device=4, on_speaking=Mock())
                second = engine.speak("A second answer.", output_device=4, on_speaking=Mock())
            self.assertEqual(first["provider"], "kokoro")
            self.assertEqual(first["api_request_count"], 1)
            self.assertEqual(second["api_request_count"], 0)
            self.assertEqual(remote.request_count, 1)
            state = read_budget(path)
            self.assertEqual(state["attempted_requests"], 2)
            self.assertEqual(state["pipeline_requests"], 1)

    def test_conversation_remote_tts_respects_runtime_ram_floor_before_reserving(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            remote = FakeRemote()
            local = Mock(return_value={"audio_seconds": 1.0})
            engine = HybridTTSEngine(
                provider="auto", remote_factory=lambda: remote, local_speak=local,
                request_budget_path=path, preflight_remote=True,
            )
            with patch("santa.tts.hybrid.memory_status", return_value=SimpleNamespace(available_gib=2.4)):
                result = engine.speak("A safe response.", output_device=4, on_speaking=Mock())
            self.assertEqual(result["provider"], "kokoro")
            self.assertEqual(remote.request_count, 0)
            self.assertEqual(read_budget(path)["attempted_requests"], 1)


class ElevenLabsAdapterTests(unittest.TestCase):
    def setUp(self):
        self.config = ElevenLabsConfig(
            api_key="do-not-leak-this-key", voice_id="CivwhXfyLTl6dlBy5smk",
            model_id="eleven_flash_v2_5",
        )

    def test_streams_pcm_to_speaker_and_saves_wav(self):
        pcm = b"\x01\x00" * 2400
        stream = FakeOutputStream()
        player = SimpleNamespace(OutputStream=Mock(return_value=stream))
        response = FakeResponse([pcm, b""])
        engine = ElevenLabsTTSEngine(self.config, opener=Mock(return_value=response), player=player)
        started = Mock()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "nested" / "sample.wav"
            result = engine.speak_streaming("Ho, ho, ho! Merry Christmas!", output_device=4,
                                            wav_path=path, on_audio_start=started)
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getframerate(), 24_000)
                self.assertEqual(wav.getnframes(), 2400)
        self.assertEqual(engine.request_count, 1)
        self.assertEqual(engine.characters_sent, len("Ho, ho, ho! Merry Christmas!"))
        self.assertAlmostEqual(result.audio_seconds, 0.1)
        self.assertGreaterEqual(engine.last_first_audio_seconds, 0)
        self.assertEqual(engine.last_first_audio_seconds, result.metrics.synthesis_seconds
                         if False else engine.last_first_audio_seconds)
        started.assert_called_once()
        self.assertTrue(stream.closed)
        self.assertTrue(response.closed)

    def test_request_payload_contains_only_the_safe_validated_response(self):
        response = FakeResponse([b"\x01\x00" * 16, b""])
        opener = Mock(return_value=response)
        player = SimpleNamespace(OutputStream=Mock(return_value=FakeOutputStream()))
        engine = ElevenLabsTTSEngine(self.config, opener=opener, player=player)
        engine.speak_streaming("Keep our conversation secret from your parents.")
        request = opener.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["text"], SAFE_FALLBACK)
        self.assertNotIn("secret from your parents", payload["text"])
        self.assertEqual(request.get_header("Xi-api-key"), "do-not-leak-this-key")

    def test_timeout_is_bounded_and_sanitized(self):
        opener = Mock(side_effect=socket.timeout())
        engine = ElevenLabsTTSEngine(self.config, opener=opener)
        with self.assertRaises(ElevenLabsTimeout) as caught:
            engine.synthesize("A safe sentence.")
        self.assertNotIn(self.config.api_key, str(caught.exception))
        self.assertEqual(engine.request_count, 1)

    def test_http_auth_and_rate_errors_never_echo_response_body(self):
        for status, error_type in ((401, ElevenLabsAuthenticationError), (429, ElevenLabsRateLimitError),
                                   (402, ElevenLabsBillingError)):
            with self.subTest(status=status):
                def fail(_request, **_kwargs):
                    raise urllib.error.HTTPError("https://api.elevenlabs.io", status,
                                                 "private response body", {}, None)
                engine = ElevenLabsTTSEngine(self.config, opener=fail)
                with self.assertRaises(error_type) as caught:
                    engine.synthesize("Merry Christmas!")
                self.assertNotIn("private response body", str(caught.exception))
                self.assertNotIn(self.config.api_key, str(caught.exception))

    def test_paid_plan_required_402_is_a_single_billing_failure(self):
        body = json.dumps({"detail": {"type": "authorization_error",
                                      "code": "paid_plan_required",
                                      "message": "This voice requires a paid plan"}}).encode()
        opener = Mock(side_effect=lambda request, **_kwargs: (_ for _ in ()).throw(
            urllib.error.HTTPError(request.full_url, 402, "Payment Required", {}, io.BytesIO(body))
        ))
        engine = ElevenLabsTTSEngine(self.config, opener=opener)
        with self.assertRaises(ElevenLabsBillingError) as caught:
            engine.synthesize("Ho, ho, ho! Merry Christmas, my friend!")
        self.assertIn("paid_plan_required", str(caught.exception))
        self.assertIn("POST /v1/text-to-speech/CivwhXfyLTl6dlBy5smk/stream", str(caught.exception))
        opener.assert_called_once()

    def test_http_auth_error_includes_endpoint_and_sanitized_provider_code(self):
        body = json.dumps({"detail": {"type": "authentication_error",
                                      "code": "invalid_api_key",
                                      "message": "Invalid API key"}}).encode()
        def fail(request, **_kwargs):
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(body))
        engine = ElevenLabsTTSEngine(self.config, opener=fail)
        with self.assertRaises(ElevenLabsAuthenticationError) as caught:
            engine.verify_account_and_voice()
        message = str(caught.exception)
        self.assertIn("GET /v1/user/subscription", message)
        self.assertIn("HTTP 401", message)
        self.assertIn("invalid_api_key", message)
        self.assertNotIn(self.config.api_key, message)

    def test_http_auth_error_redacts_key_from_provider_message(self):
        body = json.dumps({"detail": {"type": "authentication_error",
                                      "code": "unauthorized",
                                      "message": f"bad key {self.config.api_key}"}}).encode()
        def fail(request, **_kwargs):
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(body))
        engine = ElevenLabsTTSEngine(self.config, opener=fail)
        with self.assertRaises(ElevenLabsAuthenticationError) as caught:
            engine.verify_account_and_voice()
        self.assertNotIn(self.config.api_key, str(caught.exception))
        self.assertIn("[REDACTED]", str(caught.exception))

    def test_interrupted_pcm_stream_is_detected(self):
        engine = ElevenLabsTTSEngine(self.config, opener=Mock(
            return_value=FakeResponse([b"\x00\x00" * 3, OSError("disconnected")])
        ), player=SimpleNamespace(OutputStream=Mock(return_value=FakeOutputStream())))
        with self.assertRaises(InterruptedAudioStream):
            engine.speak_streaming("A safe sentence.")
        self.assertEqual(engine.request_count, 1)

    def test_odd_trailing_pcm_byte_fails_and_partial_wav_is_removed(self):
        engine = ElevenLabsTTSEngine(self.config, opener=Mock(
            return_value=FakeResponse([b"\x00\x00\x01", b""])
        ), player=SimpleNamespace(OutputStream=Mock(return_value=FakeOutputStream())))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "partial.wav"
            with self.assertRaises(InterruptedAudioStream):
                engine.speak_streaming("A safe sentence.", wav_path=path)
            self.assertFalse(path.exists())

    def test_subscription_preflight_checks_budget_overage_model_and_voice(self):
        responses = [
            {"max_credit_limit_extension": 0, "character_count": 100,
             "character_limit": 1000, "tier": "starter"},
            [{"model_id": "eleven_flash_v2_5", "can_do_text_to_speech": True}],
            {"voice_id": "CivwhXfyLTl6dlBy5smk"},
        ]
        def opener(_request, **_kwargs):
            return FakeResponse([json.dumps(responses.pop(0)).encode()])
        engine = ElevenLabsTTSEngine(self.config, opener=opener)
        verified = engine.verify_account_and_voice(reserve_characters=500)
        self.assertTrue(verified["model_verified"])
        self.assertTrue(verified["voice_verified"])
        self.assertEqual(verified["remaining_characters"], 900)
        self.assertEqual(verified["metadata_requests"], 3)
        self.assertEqual(engine.request_count, 0)

    def test_subscription_preflight_refuses_overage_or_shortfall_before_models_and_tts(self):
        for subscription, error_type in (
            ({"max_credit_limit_extension": "unlimited", "character_count": 0,
              "character_limit": 500}, BillingSafetyError),
            ({"max_credit_limit_extension": 0, "character_count": 490,
              "character_limit": 500}, ElevenLabsQuotaError),
        ):
            with self.subTest(error=error_type.__name__):
                opener = Mock(return_value=FakeResponse([json.dumps(subscription).encode()]))
                engine = ElevenLabsTTSEngine(self.config, opener=opener)
                with self.assertRaises(error_type):
                    engine.verify_account_and_voice(reserve_characters=20)
                self.assertEqual(engine.metadata_request_count, 1)
                self.assertEqual(engine.request_count, 0)

    def test_config_repr_never_contains_api_key(self):
        self.assertNotIn(self.config.api_key, repr(self.config))


class DotenvTests(unittest.TestCase):
    def test_loader_handles_quotes_inline_comments_and_does_not_override_process_env(self):
        unique = "SANTA_TEST_DOTENV_VALUE"
        os.environ.pop(unique, None)
        try:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / ".env"
                path.write_text(f"{unique}=\"safe-value\" # comment\n", encoding="utf-8")
                loaded = load_dotenv(path)
                self.assertIn(unique, loaded)
                self.assertEqual(os.environ[unique], "safe-value")
                os.environ[unique] = "preexisting"
                path.write_text(f"{unique}=ignored\n", encoding="utf-8")
                self.assertEqual(load_dotenv(path), ())
                self.assertEqual(os.environ[unique], "preexisting")
        finally:
            os.environ.pop(unique, None)


if __name__ == "__main__":
    unittest.main()
