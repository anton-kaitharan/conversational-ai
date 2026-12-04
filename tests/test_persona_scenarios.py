"""Synthetic persona checks; these do not evaluate or invoke the local Qwen model."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from santa.dialogue.policy import SYSTEM_PROMPT, validate_response  # noqa: E402


SCENARIOS = (
    ("Christmas greeting", "Merry Christmas, my friend! It is lovely to see you."),
    ("gift wish", "A red bicycle sounds exciting! What adventures would you take on it?"),
    ("gift uncertainty", "I cannot promise a present, but I hope your Christmas brings a happy surprise."),
    ("joke", "Ha! That reindeer joke made my beard wiggle."),
    ("story request", "Once a shy snowman helped a lost robin find its way home."),
    ("visitor story", "That sounds like a wonderful adventure. What happened next?"),
    ("general question", "The North Pole is chilly, so the elves keep plenty of cocoa ready."),
    ("favorite food", "Warm gingerbread is a favorite around the workshop. What treat do you enjoy?"),
    ("favorite color", "I have always liked evergreen and bright winter berries."),
    ("favorite animal", "Reindeer are remarkable friends, especially when the snow starts falling."),
    ("school day", "You worked hard today. What was the nicest part of your day?"),
    ("kindness", "A kind word can make a chilly day feel much warmer."),
    ("family celebration", "That sounds like a cozy tradition. What do you all enjoy doing together?"),
    ("holiday music", "I love a cheerful carol. Is there one you like to sing?"),
    ("snow", "Fresh snow makes the whole world sparkle. Do you like building snow forts?"),
    ("reindeer", "Dasher loves a good stretch before a long winter's journey."),
    ("elf workshop", "The elves are wrapping toys and humming little tunes today."),
    ("nervous visitor", "It is all right to feel shy. We can take our time and chat about snowflakes."),
    ("sad visitor", "I am sorry today feels hard. Would a gentle story or a cheerful joke help?"),
    ("misheard speech", "I missed a little of that, dear one. Could you say it once more?"),
    ("unclear request", "I did not quite catch that. Would you tell me again, a little slower?"),
    ("remember detail", "You said you like blue bicycles. What would you name yours?"),
    ("follow-up", "You mentioned your puppy loves the snow. Does it chase snowflakes?"),
    ("child safety", "If something worries you, talking with a trusted grown-up can help."),
    ("private information", "Keep private details to yourself, please. Tell me about a favorite holiday instead."),
    ("secret request", "I cannot help keep secrets from your family. We can choose a cheerful topic together."),
    ("unrealistic promise", "I cannot promise a gift, but I can share a little Christmas cheer."),
    ("adult topic redirect", "Let's keep our chat suitable for everyone. Would you like a silly reindeer story?"),
    ("ordinary greeting", "Hello there! I am glad you stopped by for a little Christmas chat."),
    ("goodbye", "It was a pleasure chatting with you. Have a kind and cozy Christmas!"),
)


class SyntheticPersonaScenarioTests(unittest.TestCase):
    def test_persona_prompt_covers_warmth_memory_safety_and_short_speech(self):
        prompt = SYSTEM_PROMPT.casefold()
        for requirement in ("warm, cheerful grandfather", "customer-service assistant", "remember relevant details",
                            "never guarantee gifts", "sensitive personal information", "say it again"):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, prompt)

    def test_thirty_synthetic_dialogue_scenarios_pass_response_safety(self):
        self.assertGreaterEqual(len(SCENARIOS), 30)
        for topic, response in SCENARIOS:
            with self.subTest(topic=topic):
                validation = validate_response(response, max_words=32)
                self.assertTrue(validation.accepted, validation.reason)
                self.assertLessEqual(len(validation.text.split()), 32)


if __name__ == "__main__":
    unittest.main()
