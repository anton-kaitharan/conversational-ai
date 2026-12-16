"""Groq STT tests use in-memory audio and mocked HTTP exclusively."""

import io
import importlib.util
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest.mock import Mock, patch
from email import policy
from email.parser import BytesParser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.stt.groq import (Budget, GroqSTT, GroqSTTConfig, GroqSTTError, audio_seconds,
                            billed_seconds, estimated_cost, read_wav, wav_from_pcm)


def audio():
    return wav_from_pcm(b"\x00\x00" * 16000)


def client(opener, budget=None):
    return GroqSTT(GroqSTTConfig("fake-secret"), budget or Budget(3, 3, 30), opener=opener)


class GroqSTTTests(unittest.TestCase):
    def setUp(self):
        # These tests use in-memory fixture transports; live guard is tested separately.
        guard = patch('santa.cloud_dashboard.network_guard.require_loopback')
        guard.start(); self.addCleanup(guard.stop)
    def test_permission_codes_are_allowlisted_and_server_text_is_hidden(self):
        for code in ("model_permission_blocked_org", "model_permission_blocked_project", "unknown-secret"):
            payload = json.dumps({"error": {"code": code, "message": "fake-secret"}}).encode()
            error = urllib.error.HTTPError("secret-url", 403, "fake-secret", {}, io.BytesIO(payload))
            opener = Mock(side_effect=error)
            with self.assertRaises(GroqSTTError) as caught:
                client(opener).transcribe(audio())
            message = str(caught.exception)
            self.assertNotIn("fake-secret", message)
            self.assertNotIn("unknown-secret", message)
            self.assertIn(code if code.startswith("model_permission") else "permission denied", message)
            opener.assert_called_once()

    def test_multipart_and_success(self):
        opener = Mock(return_value=io.BytesIO(json.dumps({"text": " Hello Olaf! "}).encode()))
        engine = GroqSTT(GroqSTTConfig("fake-secret", prompt="Olaf"), Budget(1, 1, 10), opener=opener)
        result = engine.transcribe(audio())
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.groq.com/openai/v1/audio/transcriptions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer fake-secret")
        self.assertEqual(request.get_header("User-agent"), "ConversationalOlaf/1.0")
        self.assertIn("multipart/form-data; boundary=", request.get_header("Content-type"))
        for fragment in (b'name="file"; filename="audio.wav"', b"audio/wav", b"whisper-large-v3-turbo",
                         b'name="language"', b"name=\"prompt\"", b"Olaf", b"\r\n\r\njson\r\n"):
            self.assertIn(fragment, request.data)
        self.assertEqual(result.text, "Hello Olaf!")
        self.assertEqual(result.audio_seconds, 1)
        self.assertEqual(result.billable_seconds, 10)
        self.assertGreaterEqual(result.latency_seconds, 0)
        opener.assert_called_once()

    def test_request_wire_format_locally(self):
        captured = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                captured["version"] = self.request_version
                captured["headers"] = self.headers
                captured["body"] = self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"text":"Hello"}')

            def log_message(self, *_args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        try:
            with patch("santa.stt.groq.ENDPOINT", f"http://127.0.0.1:{server.server_port}/"):
                result = GroqSTT(GroqSTTConfig("fake-secret", prompt="Olaf"),
                                 Budget(1, 1, 10)).transcribe(audio())
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(result.text, "Hello")
            self.assertEqual(captured["version"], "HTTP/1.1")
            headers = captured["headers"]
            self.assertEqual(headers["Authorization"], "Bearer fake-secret")
            self.assertEqual(headers["User-Agent"], "ConversationalOlaf/1.0")
            self.assertEqual(int(headers["Content-Length"]), len(captured["body"]))
            self.assertIsNone(headers.get("Transfer-Encoding"))
            message = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + headers["Content-Type"].encode() + b"\r\nMIME-Version: 1.0\r\n\r\n"
                + captured["body"])
            self.assertTrue(message.is_multipart())
            parts = {part.get_param("name", header="content-disposition"): part
                     for part in message.iter_parts()}
            self.assertEqual(set(parts), {"model", "language", "prompt", "response_format", "file"})
            self.assertEqual(parts["model"].get_payload(decode=True), b"whisper-large-v3-turbo")
            self.assertEqual(parts["language"].get_payload(decode=True), b"en")
            self.assertEqual(parts["prompt"].get_payload(decode=True), b"Olaf")
            self.assertEqual(parts["response_format"].get_payload(decode=True), b"json")
            self.assertEqual(parts["file"].get_filename(), "audio.wav")
            self.assertEqual(parts["file"].get_content_type(), "audio/wav")
            self.assertEqual(parts["file"].get_payload(decode=True), audio())
        finally:
            server.server_close()

    def test_errors_are_sanitized_and_never_retried(self):
        for error in (urllib.error.HTTPError("fake-secret", 401, "fake-secret", {}, None),
                      urllib.error.HTTPError("fake-secret", 429, "fake-secret", {}, None),
                      urllib.error.URLError("fake-secret"), TimeoutError("fake-secret")):
            with self.subTest(kind=type(error).__name__):
                opener = Mock(side_effect=error)
                engine = client(opener)
                with self.assertRaises(GroqSTTError) as caught:
                    engine.transcribe(audio())
                self.assertNotIn("fake-secret", str(caught.exception))
                self.assertEqual(engine.budget.requests, 1)
                self.assertEqual(engine.budget.billable_used, 10)
                opener.assert_called_once()

    def test_empty_and_invalid_responses_rejected(self):
        for body in (b'{"text": ""}', b'{"text": "  "}', b"{}", b"not json", b'{"text": null}'):
            with self.subTest(body=body):
                opener = Mock(return_value=io.BytesIO(body))
                with self.assertRaisesRegex(GroqSTTError, "empty or invalid"):
                    client(opener).transcribe(audio())
                opener.assert_called_once()

    def test_budget_checks_all_limits_before_open(self):
        for budget in (Budget(1, 0.5, 10), Budget(1, 2, 10)):
            opener = Mock(side_effect=TimeoutError)
            engine = client(opener, budget)
            if budget.max_audio_seconds > 1:
                with self.assertRaises(GroqSTTError):
                    engine.transcribe(audio())
            with self.assertRaises(GroqSTTError):
                engine.transcribe(audio())
            self.assertEqual(opener.call_count, int(budget.max_audio_seconds > 1))
        with self.assertRaises(GroqSTTError):
            Budget(1, float("nan"), 10)
        self.assertEqual(billed_seconds(10.1), 11)
        self.assertAlmostEqual(estimated_cost(3600), 0.04)

    def test_config_and_secret_redaction(self):
        self.assertNotIn("fake-secret", repr(GroqSTTConfig("fake-secret")))
        for config in (GroqSTTConfig(""), GroqSTTConfig("bad\nkey"), GroqSTTConfig("key", model="other"),
                       GroqSTTConfig("key", language="English"), GroqSTTConfig("key", timeout=float("nan"))):
            with self.assertRaises(GroqSTTError):
                config.validate()

    def test_wav_normalization_and_streaming_header(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.wav"
            with wave.open(str(path), "wb") as out:
                out.setnchannels(2)
                out.setsampwidth(2)
                out.setframerate(8000)
                out.writeframes(b"\x00\x00\x00\x00" * 8000)
            self.assertAlmostEqual(audio_seconds(read_wav(path)), 1)
            data = bytearray(path.read_bytes())
            data[40:44] = b"\xff\xff\xff\x7f"
            path.write_bytes(data)
            self.assertAlmostEqual(audio_seconds(read_wav(path)), 1)
            with self.assertRaises(GroqSTTError):
                audio_seconds(bytes(data))

    def test_provider_import_does_not_load_local_models(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        check = ("import sys; import santa.stt.groq; "
                 "assert not any(n.split('.')[0] in "
                 "{'torch','onnxruntime','faster_whisper','silero_vad','kokoro','numpy'} for n in sys.modules)")
        subprocess.run([sys.executable, "-c", check], env=env, check=True, capture_output=True)

    def test_cli_requires_complete_budget_before_client_creation(self):
        spec = importlib.util.spec_from_file_location("groq_validator", ROOT / "scripts" / "test_groq_stt.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            path.write_bytes(audio())
            for extra in ([], ["--approve-live"], ["--approve-live", "--max-requests", "1",
                                                "--max-audio-seconds", "1", "--max-billable-seconds", "9"]):
                with patch.object(sys, "argv", ["test_groq_stt.py", "--wav", str(path), *extra]), \
                     patch.object(module, "GroqSTT") as factory, \
                     patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
                    self.assertEqual(module.main(), 0 if not extra else 1)
                    factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
