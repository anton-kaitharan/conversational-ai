"""Long-run session checks using deterministic, local fake inference only."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.dialogue.conversation import ConversationConfig, ConversationSession, SantaConversation  # noqa: E402
from santa.dialogue.engine import StreamUpdate  # noqa: E402


class DeterministicSanta:
    def __init__(self) -> None:
        self.turn = 0

    def stream_chat(self, _messages, cancellation=None):
        self.turn += 1
        if cancellation is not None and cancellation.cancelled:
            return
        yield StreamUpdate(text=f"That is a lovely Christmas thought number {self.turn}!")


class ReleaseReliabilityTests(unittest.TestCase):
    def test_one_hundred_turns_keep_history_bounded_and_sessions_isolated(self):
        config = ConversationConfig(max_history_turns=8, inactivity_timeout_seconds=3600)
        engine = DeterministicSanta()
        first_session = ConversationSession(config)
        first = SantaConversation(engine, first_session)

        for turn in range(100):
            events = list(first.stream_turn(f"Visitor memory marker {turn}"))
            self.assertTrue(any(event.final and not event.cancelled for event in events))
            self.assertLessEqual(len(first_session.history), 16)

        self.assertEqual(len(first_session.history), 16)
        self.assertNotIn("marker 0", " ".join(row["content"] for row in first_session.history))

        second_session = ConversationSession(config)
        second = SantaConversation(engine, second_session)
        list(second.stream_turn("A new visitor has a green sled."))
        self.assertEqual(len(second_session.history), 2)
        self.assertNotIn("marker", " ".join(row["content"] for row in second_session.history))
        self.assertIn("green sled", second_session.history[0]["content"])

    def test_reset_discards_history_and_next_turn_has_no_prior_visitor_context(self):
        session = ConversationSession(ConversationConfig())
        session.complete_turn("private old session detail", "A safe answer")
        session.reset()
        messages, _, revision = session.prepare_turn("new visitor", with_revision=True)
        self.assertEqual(revision, 1)
        self.assertEqual([item["role"] for item in messages], ["system", "user"])
        self.assertNotIn("private old session detail", str(messages))


if __name__ == "__main__":
    unittest.main()
