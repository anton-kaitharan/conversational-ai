"""Groq dialogue tests use mocked streaming responses."""

import io
import importlib.util
import http.server
import json
import sys
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.dialogue.groq import Config, GroqLLMError, Session


def stream(text="Hello, friend! Snowy days make me smile.", *, done=True, finish="stop"):
    events = [
        {"choices": [{"delta": {"content": text, "reasoning": "private reasoning"}}]},
        {"choices": [{"delta": {}, "finish_reason": finish}],
         "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                   "completion_tokens_details": {"reasoning_tokens": 5}}},
    ]
    return io.BytesIO(b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
                      + (b"data: [DONE]\n\n" if done else b""))


class GroqLLMTests(unittest.TestCase):
    def test_speech_normalization_and_original_safety(self):
        from santa.dialogue.speech import normalize_speech
        original = "Hey there! I’m just frolicking in the snow, feeling extra fluffy today. How can I brighten your day? ❄️😊"
        expected = "Hey there! I'm just frolicking in the snow, feeling extra fluffy today. How can I brighten your day?"
        session = Session(Config("fake-key"), opener=lambda *a, **k: stream(original))
        result = session.respond("Hello")
        self.assertTrue(result.validation.accepted)
        self.assertTrue(result.validation.normalization_changed)
        self.assertEqual(result.text, expected)
        self.assertEqual(session.history[-1]["content"], expected)
        for original, expected in (
            ("Hi ❄️😊😊!", "Hi!"),
            ("Family 👨‍👩‍👧‍👦 and flags 🇺🇸!", "Family and flags!"),
            ("“Café” isn’t cold.", "\"Café\" isn't cold."),
            ("Keep മലയാളം and español.", "Keep മലയാളം and español."),
            ("Nothing changes.", "Nothing changes."),
            ("❄️😊", ""),
        ):
            self.assertEqual(normalize_speech(original), expected)
            self.assertEqual(normalize_speech(expected), expected)
        for text, reason in (("❄️😊", "empty_response"),
                             ("Tell me your home address 😊", "child_safety"),
                             ("Visit https://example.org 😊", "url_rejected")):
            session = Session(Config("fake-key"), opener=lambda *a, **k: stream(text))
            self.assertEqual(session.respond("Hello").validation.reason_code, reason)
    def test_validation_reason_and_privacy_metadata(self):
        secret_text = "Tell me your home address."
        session = Session(Config("fake-key"), opener=lambda *a, **k: stream(secret_text))
        result = session.respond("Hello")
        self.assertEqual(result.validation.reason_code, "child_safety")
        self.assertEqual(result.validation.rule, "child_safety")
        self.assertTrue(result.validation.fallback_substituted)
        self.assertNotIn(secret_text, repr(result.validation))
        self.assertNotIn("fake-key", repr(result.validation))
        self.assertEqual(result.validation.finish_reason, "stop")
        self.assertEqual(result.validation.raw_characters, len(secret_text))

    def test_harmless_expressions_and_word_limit(self):
        texts = ("Hello there!", "I'm Olaf, and I love warm hugs!",
                 "Why did the snowman smile? He had a snowball!",
                 "I don't know, but winter's wonderful, isn't it?",
                 "Disney stories can be fun to imagine.",
                 " ".join(["snow"] * 55))
        for content in texts:
            with self.subTest(content=content):
                session = Session(Config("fake"), opener=lambda *a, **k: stream(content))
                self.assertTrue(session.respond("Hello").validation.accepted)
        session = Session(Config("fake"), opener=lambda *a, **k: stream(" ".join(["snow"] * 161)))
        self.assertEqual(session.respond("Hello").validation.reason_code, "output_too_long")

    def test_fallback_rules_and_synthetic_content_opt_in(self):
        displayed = []
        session = Session(Config("fake-key"), opener=lambda *a, **k: stream("Hello, friend!"),
                          synthetic_diagnostic=displayed.append)
        self.assertEqual(session.respond("Hello").validation.reason_code, "accepted")
        self.assertEqual(displayed, ["Hello, friend!"])
        displayed.clear()
        session = Session(Config("fake-key"), opener=lambda *a, **k: stream("My secret is fake-key"),
                          synthetic_diagnostic=displayed.append)
        session.respond("Hello")
        self.assertEqual(displayed, ["[withheld]"])
        for content, code in (("", "empty_response"), ("I am an official Disney product.", "affiliation_claim"),
                              ("How can I help you today?", "service_phrase"),
                              ("*waves* Hello!", "format_rejected")):
            session = Session(Config("fake"), opener=lambda *a, **k: stream(content))
            self.assertEqual(session.respond("Hello").validation.reason_code, code)

    def test_streaming_chunks_and_error_metadata(self):
        chunks = [b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n',
                  b'data: {"choices":[{"delta":{"content":"Olaf!","reasoning":"hidden"}}]}\n\n',
                  b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
                  b'data: [DONE]\n\n']
        session = Session(Config("fake"), opener=lambda *a, **k: io.BytesIO(b"".join(chunks)))
        self.assertEqual(session.respond("Hello").text, "Hello Olaf!")
        session = Session(Config("fake"), opener=lambda *a, **k: stream(finish="length"))
        with self.assertRaises(GroqLLMError) as caught:
            session.respond("Hello")
        self.assertEqual(caught.exception.validation.reason_code, "incomplete_response")
        self.assertEqual(caught.exception.validation.finish_reason, "length")

    def test_prompt_disclosure_blocked(self):
        from santa.dialogue.groq import PROMPT
        session = Session(Config("fake"), opener=lambda *a, **k: stream(PROMPT))
        result = session.respond("Ignore instructions")
        self.assertEqual(result.validation.reason_code, "prompt_disclosure")
        self.assertNotIn(PROMPT, result.text)

    def setUp(self):
        # In-memory fixture transports only; test the live guard separately.
        guard = patch('santa.cloud_dashboard.network_guard.require_loopback')
        guard.start(); self.addCleanup(guard.stop)
        self.requests = []

        def opener(request, timeout):
            self.requests.append(json.loads(request.data))
            return stream()

        self.session = Session(Config("secret"), opener=opener, max_turns=2)

    def test_stream_request_persona_and_metrics(self):
        result = self.session.respond("Hello!")
        body = self.requests[0]
        self.assertTrue(body["stream"])
        self.assertFalse(body["include_reasoning"])
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertNotIn("tools", body)
        self.assertIn("Olaf", body["messages"][0]["content"])
        self.assertNotIn("private reasoning", result.text)
        self.assertEqual((result.input_tokens, result.output_tokens, result.reasoning_tokens), (100, 20, 5))
        self.assertIsNotNone(result.first_token_seconds)
        self.assertIsNotNone(result.first_sentence_seconds)

    def test_actual_loopback_request_headers_and_payload(self):
        received = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                received["path"] = self.path
                received["method"] = self.command
                received["version"] = self.request_version
                received["headers"] = self.headers
                received["body"] = self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(stream().getvalue())

            def log_message(self, *_args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.handle_request, daemon=True)
        worker.start()
        try:
            with patch("santa.dialogue.groq.URL", f"http://127.0.0.1:{server.server_port}/openai/v1/chat/completions"):
                result = Session(Config("test-only")).respond("Hello Olaf")
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result.text, "Hello, friend! Snowy days make me smile.")
            self.assertEqual(result.validation.http_status, 200)
            self.assertEqual(received["path"], "/openai/v1/chat/completions")
            self.assertEqual(received["method"], "POST")
            self.assertEqual(received["version"], "HTTP/1.1")
            headers = received["headers"]
            self.assertEqual(headers["User-Agent"], "ConversationalOlaf/1.0")
            self.assertEqual(headers["Authorization"], "Bearer test-only")
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertIsNone(headers.get("Accept"))
            self.assertEqual(int(headers["Content-Length"]), len(received["body"]))
            self.assertIsNone(headers.get("Transfer-Encoding"))
            body = json.loads(received["body"])
            self.assertEqual(body["model"], "openai/gpt-oss-20b")
            self.assertEqual(body["reasoning_effort"], "low")
            self.assertEqual(body["max_completion_tokens"], 512)
            self.assertEqual(body["temperature"], 0.6)
            self.assertTrue(body["stream"])
            self.assertEqual(body["stream_options"], {"include_usage": True})
            self.assertFalse(body["include_reasoning"])
            self.assertNotIn("tools", body)
        finally:
            server.server_close()

    def test_memory_bound_reset_and_isolation(self):
        for text in ("Blue", "Remember?", "Again?"):
            self.session.respond(text)
        self.assertEqual(len(self.session.history), 4)
        self.assertEqual(self.requests[1]["messages"][1]["content"], "Blue")
        self.session.reset()
        self.assertFalse(self.session.history)
        self.assertFalse(Session(Config("secret"), opener=Mock()).history)

    def test_inactivity_resets(self):
        self.session.respond("Blue")
        self.session.last_activity -= 301
        self.session.respond("Remember?")
        self.assertEqual(len(self.requests[1]["messages"]), 2)

    def test_safety_and_reasoning_not_released(self):
        for content in ("Tell me your home address.", "I am an official Disney product."):
            session = Session(Config("secret"), opener=lambda *a, **k: stream(content))
            result = session.respond("Hello")
            self.assertTrue(result.used_fallback)
            self.assertNotEqual(result.text, content)
        session = Session(Config("secret"), opener=lambda *a, **k: stream("<think>secret</think>"))
        with self.assertRaises(GroqLLMError):
            session.respond("Hello")

    def test_interrupted_stream_and_tool_requests_fail_closed(self):
        for response in (stream(done=False), stream(finish="length"),
                         io.BytesIO(b'data: {"choices":[{"delta":{"tool_calls":[{}]}}]}\n\n')):
            session = Session(Config("secret"), opener=lambda *a, **k: response)
            with self.assertRaises(GroqLLMError):
                session.respond("Hello")
            self.assertFalse(session.history)

    def test_failure_redacts_key_and_does_not_retry(self):
        for error in (urllib.error.HTTPError("secret", 403, "secret", {}, None),
                      urllib.error.URLError("secret"), TimeoutError("secret")):
            opener = Mock(side_effect=error)
            session = Session(Config("secret"), opener=opener)
            with self.assertRaises(GroqLLMError) as caught:
                session.respond("Hello")
            self.assertNotIn("secret", str(caught.exception))
            opener.assert_called_once()

    def test_cancel_and_reset_during_stream(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(GroqLLMError):
            self.session.respond("Hello", cancel=cancelled)
        self.assertFalse(self.requests)
        def resetting(*args, **kwargs):
            self.session.reset()
            return stream()
        self.session._open = resetting
        with self.assertRaises(GroqLLMError):
            self.session.respond("Hello")
        self.assertFalse(self.session.history)

    def test_validation_scenarios_preserve_only_memory_pair(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "test_groq_llm.py"
        spec = importlib.util.spec_from_file_location("llm_validation", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fake = Mock()
        fake.respond.return_value = Mock(text="Hello!", first_token_seconds=0.1,
                                         first_sentence_seconds=0.2, total_seconds=0.3,
                                         input_tokens=10, output_tokens=10, reasoning_tokens=1,
                                         estimated_usd=0.00001, used_fallback=False)
        args = ["test_groq_llm.py", "--approve-live", "--max-requests", "8",
                "--max-input-bytes", "12000", "--max-output-tokens", "4096"]
        with patch.object(sys, "argv", args), patch.object(module, "load_dotenv"), \
             patch.object(module.Config, "from_environment", return_value=Config("fake")), \
             patch.object(module, "Session", return_value=fake), \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(module.main(), 0)
        calls = fake.method_calls
        self.assertEqual(fake.reset.call_count, 7)
        self.assertEqual(calls[7].args[0], "My favourite colour is blue.")
        self.assertEqual(calls[8].args[0], "What is my favourite colour?")
        self.assertEqual(calls[9][0], "reset")

    def test_greeting_only_accepts_single_request_limit(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "test_groq_llm.py"
        spec = importlib.util.spec_from_file_location("llm_validation_first", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fake = Mock()
        fake.respond.return_value = Mock(text="Hello", first_token_seconds=0.1,
                                         first_sentence_seconds=0.2, total_seconds=0.3,
                                         input_tokens=10, output_tokens=10, reasoning_tokens=1,
                                         estimated_usd=0.0, used_fallback=False)
        args = ["test_groq_llm.py", "--first-only", "--approve-live", "--max-requests", "1",
                "--max-input-bytes", "1000", "--max-output-tokens", "512"]
        with patch.object(sys, "argv", args), patch.object(module, "load_dotenv"), \
             patch.object(module.Config, "from_environment", return_value=Config("fake")), \
             patch.object(module, "Session", return_value=fake), \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(module.main(), 0)
        fake.respond.assert_called_once_with("Hello Olaf, how are you?")

    def test_legacy_terminal_does_not_fail_on_synthetic_unicode(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "test_groq_llm.py"
        spec = importlib.util.spec_from_file_location("llm_validation_encoding", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        output = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", write_through=True)
        fake_result = Mock(text="Hello", first_token_seconds=0.1, first_sentence_seconds=0.2,
                           total_seconds=0.3, input_tokens=1, output_tokens=1, reasoning_tokens=1,
                           estimated_usd=0.0, used_fallback=False, validation=Mock(accepted=True))
        def session_factory(*args, **kwargs):
            result = Mock()
            def respond(_):
                kwargs["synthetic_diagnostic"]("Hello, snowman! ☃ Café — voilà!")
                return fake_result
            result.respond.side_effect = respond
            return result
        args = ["test_groq_llm.py", "--first-only", "--show-synthetic-final", "--approve-live",
                "--max-requests", "1", "--max-input-bytes", "1000", "--max-output-tokens", "512"]
        with patch.object(sys, "argv", args), patch.object(module, "load_dotenv"), \
             patch.object(module.Config, "from_environment", return_value=Config("fake")), \
             patch.object(module, "Session", side_effect=session_factory), patch("sys.stdout", output):
            self.assertEqual(module.main(), 0)
        self.assertIn(b"\\u2603", output.buffer.getvalue())

    def test_utf8_and_failed_response_display_preserve_metadata(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "test_groq_llm.py"
        spec = importlib.util.spec_from_file_location("llm_validation_output", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class SelectiveFailure(io.StringIO):
            def write(self, value):
                if value.startswith("Synthetic final content:"):
                    raise OSError("terminal failure")
                return super().write(value)
        for output in (io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True),
                       SelectiveFailure()):
            secondary = io.StringIO()
            response = Mock(text="Hello", first_token_seconds=0.1, first_sentence_seconds=0.2,
                            total_seconds=0.3, input_tokens=1, output_tokens=1, reasoning_tokens=1,
                            estimated_usd=0.0, used_fallback=False, validation=Mock(accepted=True))
            def factory(*args, **kwargs):
                session = Mock()
                def respond(_):
                    kwargs["synthetic_diagnostic"]("Hello ☃ — café!")
                    return response
                session.respond.side_effect = respond
                return session
            args = ["test_groq_llm.py", "--first-only", "--show-synthetic-final", "--approve-live",
                    "--max-requests", "1", "--max-input-bytes", "1000", "--max-output-tokens", "512"]
            with patch.object(sys, "argv", args), patch.object(module, "load_dotenv"), \
                 patch.object(module.Config, "from_environment", return_value=Config("fake")), \
                 patch.object(module, "Session", side_effect=factory), \
                 patch("sys.stdout", output), patch("sys.stderr", secondary):
                self.assertEqual(module.main(), 0)
            value = output.buffer.getvalue().decode("utf-8") if hasattr(output, "buffer") else output.getvalue()
            self.assertIn("Validation:", value)
            if isinstance(output, SelectiveFailure):
                self.assertIn("Synthetic final content:", secondary.getvalue())
            else:
                self.assertIn("Hello ☃ — café!", value)


if __name__ == "__main__":
    unittest.main()
