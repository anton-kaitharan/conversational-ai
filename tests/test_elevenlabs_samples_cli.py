"""CLI selection tests; all provider calls are faked and no synthesis is sent."""

from __future__ import annotations

import builtins
import importlib.util
import json
import sys
import tempfile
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

from santa.tts.elevenlabs import ElevenLabsBillingError  # noqa: E402


class StandaloneElevenLabsCLITests(unittest.TestCase):
    def test_elevenlabs_mode_preflights_without_importing_kokoro_or_synthesizing(self):
        fake_engine = SimpleNamespace(
            config=SimpleNamespace(api_key="secret-test-value", voice_id="CivwhXfyLTl6dlBy5smk",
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

        with tempfile.TemporaryDirectory() as temp:
            with patch.object(samples_cli, "load_dotenv"), \
                 patch.object(samples_cli, "_budget_path", return_value=Path(temp) / "budget.json"), \
                 patch.object(samples_cli, "_check_memory", return_value=2.42), \
                 patch.object(samples_cli, "ElevenLabsTTSEngine", return_value=fake_engine), \
                 patch.object(samples_cli, "_run_kokoro") as run_kokoro, \
                 patch("builtins.__import__", side_effect=guarded_import):
                result = samples_cli.main([
                    "--provider", "elevenlabs", "--single-sample", "--preflight-only"
                ])

        self.assertEqual(result, 0)
        fake_engine.verify_account_and_voice.assert_called_once_with(reserve_characters=39)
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

    def test_budget_persists_failed_request_reservations_across_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            initial = samples_cli._budget_snapshot(path)
            self.assertEqual(initial["attempted_requests"], 1)
            self.assertEqual(initial["attempted_characters"], 39)
            reserved = samples_cli._reserve_budget(path, samples_cli.SAMPLES[0], 1)
            self.assertEqual(reserved["attempted_requests"], 2)
            self.assertEqual(reserved["attempted_characters"], 78)
            restored = samples_cli._budget_snapshot(path)
            self.assertEqual(restored["attempted_requests"], 2)
            self.assertEqual(restored["attempted_characters"], 78)
            self.assertEqual(samples_cli._remaining_samples(restored, True, path), [])
            self.assertEqual([index for index, _ in samples_cli._remaining_samples(restored, False, path)], [2, 3, 4])

    def test_budget_never_reserves_past_either_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            for index in range(4):
                samples_cli._reserve_budget(path, "x" * 100, index + 1)
            with self.assertRaisesRegex(RuntimeError, "exhausted"):
                samples_cli._reserve_budget(path, "x", 5)

    def test_exhausted_allowance_stops_before_provider_metadata_preflight(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            path.write_text(json.dumps({"version": 1, "attempted_requests": 5,
                                        "attempted_characters": 333, "sample_indices": [],
                                        "pipeline_requests": 0}), encoding="utf-8")
            engine = Mock()
            args = samples_cli._parser().parse_args(["--provider", "elevenlabs", "--single-sample",
                                                      "--out-dir", temp])
            with patch.object(samples_cli, "_budget_path", return_value=path), \
                 patch.object(samples_cli, "_verify_elevenlabs") as verify:
                result = samples_cli._run_elevenlabs(engine, args)
            self.assertEqual(result, 2)
            verify.assert_not_called()

    def test_corrupt_budget_fails_closed_instead_of_resetting(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "will not be reset"):
                samples_cli._budget_snapshot(path)

    def test_single_sample_flag_selects_exact_approved_sentence(self):
        args = samples_cli._parser().parse_args([
            "--provider", "elevenlabs", "--single-sample", "--output-device", "4"
        ])
        self.assertTrue(args.single_sample)
        self.assertEqual(samples_cli.SAMPLES[0], "Ho, ho, ho! Merry Christmas, my friend!")

    def test_paid_plan_failure_is_attempted_once_and_remains_in_cumulative_ledger(self):
        fake_engine = SimpleNamespace(
            config=SimpleNamespace(api_key="secret-test-value", voice_id="CivwhXfyLTl6dlBy5smk",
                                   model_id="eleven_flash_v2_5"),
            verify_account_and_voice=Mock(return_value={
                "tier": "free", "remaining_characters": 8570, "metadata_requests": 3,
            }),
            speak_streaming=Mock(side_effect=ElevenLabsBillingError(
                "POST /v1/text-to-speech/voice/stream returned HTTP 402 (code=paid_plan_required)"
            )),
            request_count=1, characters_sent=39, metadata_request_count=3,
            last_first_audio_seconds=None, last_playback_seconds=0,
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.json"
            args = samples_cli._parser().parse_args([
                "--provider", "elevenlabs", "--single-sample", "--output-device", "4",
                "--out-dir", temp,
            ])
            with patch.object(samples_cli, "_budget_path", return_value=path), \
                 patch.object(samples_cli, "_check_memory", return_value=2.42):
                result = samples_cli._run_elevenlabs(fake_engine, args)
            self.assertEqual(result, 1)
            fake_engine.speak_streaming.assert_called_once()
            budget = samples_cli._read_budget(path)
            self.assertEqual(budget["attempted_requests"], 2)
            self.assertEqual(budget["attempted_characters"], 78)


if __name__ == "__main__":
    unittest.main()
