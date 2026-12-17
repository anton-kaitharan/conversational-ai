"""Synthetic only: benchmark EOT-to-audio-handoff with an already ready draft."""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.speculation import (  # noqa: E402
    SpeculationCoordinator,
    TranscriptEvent,
    TranscriptEventKind,
)
from santa.speculation.fakes import (  # noqa: E402
    FakeAudioTransport, FakeBudgetAdapter, FakeLLMClient, FakeTTSStream,
)


async def run(iterations: int = 200) -> dict[str, float | int | str]:
    elapsed_ms: list[float] = []
    for index in range(iterations):
        llm = FakeLLMClient(response="Synthetic safe response.")
        audio = FakeAudioTransport()
        coordinator = SpeculationCoordinator(
            llm=llm,
            tts=FakeTTSStream(frames=(b"\0\0" * 160,)),
            audio=audio,
            budget=FakeBudgetAdapter(),
            validate_response=lambda text: text.strip() or None,
        )
        turn_id, generation = await coordinator.begin_turn()
        await coordinator.handle_event(TranscriptEvent(
            turn_id, generation, 1, TranscriptEventKind.INTERIM,
            "synthetic benchmark utterance", draft_eligible=True,
        ))
        if not await coordinator.wait_for_draft():
            raise RuntimeError("synthetic draft did not become ready")
        start = time.perf_counter_ns()
        await coordinator.handle_event(TranscriptEvent(
            turn_id, generation, 2, TranscriptEventKind.END_OF_TURN,
            "synthetic benchmark utterance",
        ))
        elapsed_ms.append((time.perf_counter_ns() - start) / 1_000_000)
    values = sorted(elapsed_ms)
    return {
        "kind": "synthetic_ready_buffer_only_not_conversation_latency",
        "iterations": iterations,
        "p50_ms": statistics.median(values),
        "p95_ms": values[min(len(values) - 1, int(len(values) * 0.95))],
        "max_ms": max(values),
        "under_50ms_all_iterations": max(values) < 50.0,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
