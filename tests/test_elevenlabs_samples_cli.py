"""CLI selection tests; all provider calls are faked and no synthesis is sent."""

from __future__ import annotations

import builtins
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "elevenlabs_samples.py"
SPEC = importlib.util.spec_from_file_location("elevenlabs_samples", SCRIPT_PATH)
assert SPEC and SPEC.loader
samples_cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(samples_cli)


class StandaloneElevenLabsCLITests(unittest.TestCase):
    def test_elevenlabs_mode_preflights_without_importing_kokoro_or_synthesizing(self):
        fake_engine = SimpleNamespace(
            config=SimpleNamespace(api_key="secret-test-value", voice_id="0Dh7kNo8yRiNwU8UuOH0",
                                   model_id="eleven_flash_v2_5"),
            verify_account_and_voice=Mock(return_value={
                "tier": "free", "remaining_characters": 8570, "metadata_requests": 3,
            }),
            speak_streaming=Mock(), request_count=0, characters_sent=0,
            metadata_request_count=3,
        )
        original_import = builtins.__import__
        forbidden_prefixes = (
            "santa.tts.kokoro", "kokoro", "torch", "faster_whisper",
            "silero_vad", "onnxruntime",
        )

        def guarded_import(name, *args, **kwargs):
            if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden_prefixes):
                raise AssertionError(f"ElevenLabs-only path attempted heavyweight import: {name}")
            return original_import(name, *args, **kwargs)

        with patch.object(samples_cli, "load_dotenv"), \
             patch.object(samples_cli, "_check_memory", return_value=2.42), \
             patch.object(samples_cli, "ElevenLabsTTSEngine", return_value=fake_engine), \
             patch.object(samples_cli, "_run_kokoro") as run_kokoro, \
             patch("builtins.__import__", side_effect=guarded_import):
            result = samples_cli.main(["--provider", "elevenlabs", "--preflight-only"])

        self.assertEqual(result, 0)
        fake_engine.verify_account_and_voice.assert_called_once_with(reserve_characters=207)
        fake_engine.speak_streaming.assert_not_called()
        run_kokoro.assert_not_called()

    def test_elevenlabs_mode_uses_lightweight_memory_reserve(self):
        with patch.object(samples_cli, "memory_status", return_value=SimpleNamespace(
            available_gib=2.42, total_gib=11.86
        )):
            self.assertEqual(samples_cli._check_memory("elevenlabs"), 2.42)

    def test_kokoro_and_compare_keep_four_gib_preflight(self):
        for provider in ("kokoro", "compare"):
            with self.subTest(provider=provider), patch.object(samples_cli, "memory_status", return_value=SimpleNamespace(
                available_gib=3.99, total_gib=11.86
            )):
                with self.assertRaisesRegex(RuntimeError, "4.0 GiB"):
                    samples_cli._check_memory(provider)

    def test_sample_budget_stays_at_approved_limits(self):
        self.assertEqual(len(samples_cli.SAMPLES), 5)
        self.assertEqual(sum(map(len, samples_cli.SAMPLES)), 207)
        self.assertEqual(samples_cli.MAX_REQUESTS, 5)
        self.assertEqual(samples_cli.MAX_CHARACTERS, 500)


if __name__ == "__main__":
    unittest.main()
