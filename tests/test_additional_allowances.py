"""Persistent additive test-budget behavior; no network requests are made."""

from __future__ import annotations

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.tts.request_budget import (  # noqa: E402
    TTSBudgetError,
    allowance_status,
    create_additional_allowance,
    read_additional_allowances,
    read_budget,
    remaining_budget,
    reserve_request,
)


def _legacy_ledger(path: Path) -> bytes:
    payload = {"version": 1, "attempted_requests": 5, "attempted_characters": 333,
               "sample_indices": [1, 2], "pipeline_requests": 3}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path.read_bytes()


class AdditionalAllowanceTests(unittest.TestCase):
    def test_new_allowance_requires_explicit_confirmation_and_keeps_history_unchanged(self):
        with TemporaryDirectory() as temp:
            historical = Path(temp) / "history.json"
            original = _legacy_ledger(historical)
            extra = Path(temp) / "additional.json"
            with self.assertRaisesRegex(TTSBudgetError, "explicit operator confirmation"):
                create_additional_allowance(2, 80, path=extra)
            self.assertFalse(extra.exists())
            self.assertEqual(historical.read_bytes(), original)

            record = create_additional_allowance(2, 80, confirmed=True, path=extra)
            self.assertEqual((record["authorized_requests"], record["authorized_characters"]), (2, 80))
            self.assertEqual(read_budget(historical)["attempted_requests"], 5)
            self.assertEqual(historical.read_bytes(), original)

    def test_reservations_are_persistent_and_failed_remote_attempts_stay_consumed(self):
        with TemporaryDirectory() as temp:
            historical = Path(temp) / "history.json"
            original = _legacy_ledger(historical)
            extra = Path(temp) / "additional.json"
            create_additional_allowance(2, 80, confirmed=True, path=extra)

            reserved = reserve_request("Merry Christmas!", path=historical, additional_path=extra)
            self.assertNotEqual(reserved["reserved_allowance"], "historical")
            # A transport failure occurs after reservation; there is intentionally no refund API.
            restored = read_additional_allowances(extra)["allowances"][0]
            self.assertEqual((restored["consumed_requests"], restored["consumed_characters"]), (1, 16))
            self.assertEqual(historical.read_bytes(), original)
            self.assertEqual(remaining_budget(historical, additional_path=extra), (1, 64))
            status = allowance_status(historical, additional_path=extra)
            self.assertEqual(status["historical"]["consumed_requests"], 5)
            self.assertEqual(status["current"]["status"], "active")
            self.assertEqual(status["requests_consumed"], 6)

    def test_allowance_exhaustion_does_not_renew_automatically(self):
        with TemporaryDirectory() as temp:
            historical = Path(temp) / "history.json"
            _legacy_ledger(historical)
            extra = Path(temp) / "additional.json"
            create_additional_allowance(1, 4, confirmed=True, path=extra)
            reserve_request("snow", path=historical, additional_path=extra)
            self.assertEqual(read_additional_allowances(extra)["allowances"][0]["status"], "exhausted")
            with self.assertRaisesRegex(TTSBudgetError, "no separately authorized"):
                reserve_request("x", path=historical, additional_path=extra)
            self.assertEqual(allowance_status(historical, additional_path=extra)["current"]["status"], "exhausted")
            create_additional_allowance(1, 10, confirmed=True, path=extra)
            self.assertEqual(allowance_status(historical, additional_path=extra)["current"]["status"], "active")

    def test_corrupt_additional_ledger_fails_closed(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "additional.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(TTSBudgetError, "will not be reset"):
                read_additional_allowances(path)

    def test_concurrent_reservations_never_exceed_authorized_limits(self):
        with TemporaryDirectory() as temp:
            historical = Path(temp) / "history.json"
            _legacy_ledger(historical)
            extra = Path(temp) / "additional.json"
            create_additional_allowance(1, 20, confirmed=True, path=extra)

            def attempt(_index):
                try:
                    reserve_request("Merry Santa!!", path=historical, additional_path=extra)
                    return True
                except TTSBudgetError:
                    return False

            with ThreadPoolExecutor(max_workers=12) as pool:
                successes = sum(pool.map(attempt, range(12)))
            self.assertEqual(successes, 1)
            state = read_additional_allowances(extra)["allowances"][0]
            self.assertEqual((state["consumed_requests"], state["consumed_characters"]), (1, 13))
            self.assertEqual(state["status"], "exhausted")


if __name__ == "__main__":
    unittest.main()
