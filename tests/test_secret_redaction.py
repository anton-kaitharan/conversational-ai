"""Secret-bearing configuration never appears in public diagnostic output."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import validate_release  # noqa: E402


class SecretRedactionTests(unittest.TestCase):
    def test_release_diagnostic_reports_presence_without_secret_values(self):
        sentinel = "test-only-secret-never-display-7788"
        config = {
            "ELEVENLABS_API_KEY": sentinel,
            "ELEVENLABS_VOICE_ID": "voice-id-test-only",
            "ELEVENLABS_MODEL_ID": "eleven_flash_v2_5",
            "TTS_PROVIDER": "elevenlabs",
        }
        with patch.dict(os.environ, config), patch.object(validate_release, "_read_env_file", return_value=config):
            rendered = json.dumps(validate_release.collect_checks())
        self.assertIn('"name": "TTS configuration"', rendered)
        self.assertIn("structurally valid", rendered)
        for sensitive in (sentinel, "ELEVENLABS_API_KEY", "xi-api-key", "authorization"):
            self.assertNotIn(sensitive.lower(), rendered.lower())


if __name__ == "__main__":
    unittest.main()
