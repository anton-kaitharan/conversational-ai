"""A final wake transcript can reuse the existing protected response path."""
import asyncio
import pytest

from santa.cloud_dashboard.mock_streaming import MockStreamingRuntime
from santa.cloud_dashboard.transcript_wake import WakeDecision


def test_authoritative_wake_question_runs_without_second_stt(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, handsfree_mock=True)
    async def run():
        bridge = runtime.controller._streaming_factory(0)
        try:
            decision = WakeDecision(True, 'Tell me a story?', 'wake-id', 3)
            await bridge.run_authoritative_text(decision, generation=3, valid=lambda: True)
            snapshot = bridge.snapshot()
            assert snapshot['provider_attempts'] == {'stt': 0, 'llm': 1, 'tts': 1}
            assert snapshot['playback_handoffs'] == 1
            assert len(bridge.coordinator.history) == 1
            assert bridge.coordinator.history[0].user_text == 'Tell me a story?'
            with pytest.raises(RuntimeError):
                await bridge.run_authoritative_text(decision, generation=3, valid=lambda: True)
        finally:
            await bridge.stop()
    try:
        asyncio.run(run())
    finally:
        runtime.close_mock_resources()


def test_stale_wake_cannot_start_provider_work(tmp_path):
    runtime = MockStreamingRuntime(tmp_path, handsfree_mock=True)
    async def run():
        bridge = runtime.controller._streaming_factory(0)
        try:
            with pytest.raises(RuntimeError):
                await bridge.run_authoritative_text(WakeDecision(True, 'Tell me a story?', 'id', 3),
                                                    generation=3, valid=lambda: False)
            assert bridge.snapshot()['provider_attempts'] == {'stt': 0, 'llm': 0, 'tts': 0}
            assert bridge.snapshot()['playback_handoffs'] == 0
            assert bridge.coordinator.history == ()
        finally:
            await bridge.stop()
    try:
        asyncio.run(run())
    finally:
        runtime.close_mock_resources()
