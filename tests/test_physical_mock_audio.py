"""Physical-mock playback adapter tests without opening audio devices."""
import asyncio
import io
import time
import threading
import wave

import pytest

from santa.cloud_dashboard.physical_mock import PhysicalMockAudioTransport
from santa.speculation.contracts import CancellationToken


class FakePlayer:
    def __init__(self, *, block=False):
        self.started = threading.Event()
        self.release = threading.Event()
        self.block = block
        self.last_info = None
        self.stops = 0
        self.calls = 0
        if not block:
            self.release.set()

    def play(self, payload, *, cancel):
        self.calls += 1
        with wave.open(io.BytesIO(payload), 'rb') as stream:
            assert (stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) == (44100, 1, 2)
            self.last_info = {'sample_rate': 44100, 'channels': 1,
                              'duration_seconds': stream.getnframes() / 44100,
                              'peak': 0.0, 'clipping_percent': 0.0, 'underruns': 0}
        self.started.set()
        if self.block:
            self.release.wait(2)
        if cancel.is_set():
            raise RuntimeError('fake playback aborted')
        return time.monotonic()

    def stop(self):
        self.stops += 1
        self.release.set()


def test_committed_pcm_is_wrapped_as_single_physical_handoff():
    async def scenario():
        player = FakePlayer()
        audio = PhysicalMockAudioTransport(output_device=6, player=player)
        token = CancellationToken()
        await audio.handoff((b'\x01\x00' * 160, b'\x02\x00' * 160), token, 'turn', 'draft')
        with pytest.raises(RuntimeError, match='Duplicate or overlapping'):
            await audio.handoff((b'\x00\x00' * 160,), token, 'turn', 'draft-2')
        status = audio.snapshot()
        assert player.calls == 1
        assert status['playback_count'] == 1
        assert status['playback_status'] == 'complete'
        assert status['playback_sample_rate'] == 44100
        assert status['playback_channels'] == 1
        assert status['playback_duration_seconds'] == pytest.approx(320 / 44100)
        assert status['playback_underruns'] == 0
        assert status['playback_cleanup'] == 'released'
    asyncio.run(scenario())


def test_cancellation_stops_active_playback_and_releases_owned_resources():
    async def scenario():
        player = FakePlayer(block=True)
        audio = PhysicalMockAudioTransport(output_device=6, player=player, shutdown_timeout=1.0)
        token = CancellationToken()
        task = asyncio.create_task(audio.handoff((b'\x00\x00' * 320,), token, 'turn-cancel', 'draft'))
        assert await asyncio.to_thread(player.started.wait, 1.0)
        token.cancel('operator_stop')
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1.0)
        status = audio.snapshot()
        assert player.stops >= 1
        assert status['playback_status'] == 'stopped'
        assert status['playback_cleanup'] == 'released'
    asyncio.run(scenario())
