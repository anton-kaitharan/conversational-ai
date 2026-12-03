"""Tests for the guarded benchmark's request-scoped cancellation lifecycle."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from scripts.benchmark_santa_llm import ResourceMonitor  # noqa: E402
from santa.dialogue.engine import CancellationToken  # noqa: E402


class ResourceMonitorTests(unittest.TestCase):
    def test_policy_cancellation_does_not_cancel_the_next_request(self) -> None:
        first = CancellationToken()
        second = CancellationToken()
        monitor = ResourceMonitor(min_free_ram_gib=2.5, cancellation=first)

        monitor.attach_request(first)
        first.cancel()
        monitor.attach_request(second)

        self.assertTrue(first.cancelled)
        self.assertFalse(second.cancelled)

    def test_low_memory_cancels_the_new_active_request(self) -> None:
        monitor = ResourceMonitor(min_free_ram_gib=2.5, cancellation=CancellationToken())
        monitor._low_memory.set()
        active = CancellationToken()

        monitor.attach_request(active)

        self.assertTrue(active.cancelled)


if __name__ == "__main__":
    unittest.main()
