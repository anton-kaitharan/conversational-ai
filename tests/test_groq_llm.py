"""Groq dialogue tests use mocked streaming responses."""

import io
import json
import sys
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock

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
    def setUp(self):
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


if __name__ == "__main__":
    unittest.main()
