"""Small sync-controller bridge to the isolated accounted streaming runner.

The bridge owns a coordinator for one dashboard session and creates a fresh
accounted Flux runner for each explicitly finished manual capture. Factories
must supply only mock-scope streams and fake provider/playback transports.
"""
from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Sequence
import ipaddress
from urllib.parse import urlsplit

from santa.speculation.accounted_flux import _BudgetedFlux
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.session_runner import StreamingSessionRunner


class StreamingSessionBridge:
    def __init__(self, coordinator: SpeculationCoordinator,
                 stream_factory: Callable[[str, int], object], *, close_resources=None):
        if not isinstance(coordinator, SpeculationCoordinator) or not callable(stream_factory):
            raise TypeError('A speculative coordinator and accounted stream factory are required')
        self.coordinator = coordinator
        self._stream_factory = stream_factory
        self._close_resources = close_resources
        self.current_runner: StreamingSessionRunner | None = None
        self._closed = False
        self._stt_attempts = 0

    async def run_turn(self, frames: Sequence[bytes]) -> StreamingSessionRunner:
        if self._closed:
            raise RuntimeError('Streaming session is stopped')
        turn_id, generation = await self.coordinator.begin_turn()
        try:
            stream = self._stream_factory(turn_id, generation)
            if inspect.isawaitable(stream):
                stream = await stream
            self._validate_mock_stream(stream, turn_id, generation)
        except BaseException:
            # A bad/failed factory must not strand the turn's protected final
            # capacity or leave a usable coordinator turn behind.
            await self.coordinator.reset()
            raise
        runner = StreamingSessionRunner(self.coordinator, stream)
        self.current_runner = runner
        # A one-use accounted stream capability is claimed during open(); even
        # a rejected/failed connection consumes that bounded request attempt.
        self._stt_attempts += 1
        await runner.start()
        try:
            for frame in frames:
                await runner.submit_pcm_backpressured(frame, generation=generation, timeout=5.0)
                # Give the bounded sender task an opportunity to drain without
                # delaying provider/network work on the controller thread.
                await asyncio.sleep(0)
            await runner.finish_audio(generation=generation)
            await runner.wait_complete(timeout=15.0)
            return runner
        except BaseException:
            await runner.stop(reason='controller_turn_failed')
            raise

    @staticmethod
    def _validate_mock_stream(stream: object, turn_id: str, generation: int) -> None:
        """Fail closed unless this is the matching accounted loopback stream.

        This guards the controller integration from accidentally routing an
        injected live-scope adapter. It is not a sandbox for arbitrary trusted
        Python transports supplied by the application.
        """
        if not isinstance(stream, _BudgetedFlux):
            raise RuntimeError('Speculative dashboard requires an accounted Flux stream')
        wrapped = stream.transport
        capability = getattr(wrapped, 'capability', None)
        budget = getattr(wrapped, 'budget', None)
        config = getattr(stream, 'config', None)
        endpoint = getattr(config, 'endpoint', None)
        try:
            parsed = urlsplit(endpoint)
            is_loopback = (parsed.scheme in {'ws', 'wss'} and parsed.port is not None
                           and parsed.hostname is not None
                           and ipaddress.ip_address(parsed.hostname).is_loopback
                           and parsed.path == '/v2/listen' and not parsed.query
                           and not parsed.fragment and not parsed.username
                           and not parsed.password)
        except (TypeError, ValueError):
            is_loopback = False
        if (getattr(budget, 'scope', None) != 'mock'
                or getattr(capability, 'scope', None) != 'mock'
                or getattr(wrapped, 'session', None) != turn_id
                or getattr(wrapped, 'generation', None) != generation
                or getattr(stream, 'turn_id', None) != turn_id
                or getattr(stream, 'generation', None) != generation
                or not is_loopback):
            raise RuntimeError('Speculative dashboard stream authorization does not match this mock turn')

    async def reset(self) -> None:
        if self.current_runner is not None:
            await self.current_runner.stop(reason='controller_reset')
            self.current_runner = None
        await self.coordinator.reset()
        self._closed = False

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.current_runner is not None:
            await self.current_runner.stop(reason='controller_stop')
        await self.coordinator.stop()
        if self._close_resources is not None:
            result = self._close_resources()
            if inspect.isawaitable(result):
                await result

    def snapshot(self) -> dict[str, object]:
        state = self.coordinator.state
        runner = self.current_runner
        pcm_transport = None
        if runner is not None:
            wrapped = runner.stream.transport
            try:
                pcm_transport = wrapped.budget.status(wrapped.capability.reservation_id)
            except Exception:
                pcm_transport = {'status': 'unavailable'}
        return {
            'streaming_connection': ('closed' if runner and runner.stream._transport_closed
                                    else 'connected' if runner and runner._reader is not None
                                    else 'idle'),
            'interim_transcript': runner.interim_transcript if runner else None,
            'authoritative_transcript': runner.authoritative_transcript if runner else None,
            'draft_status': state.status.value if state else 'idle',
            'committed': bool(state and state.committed),
            'playback_status': ('complete' if state and state.status.value == 'complete'
                                else 'pending' if state and state.committed else 'idle'),
            'speculation': self.coordinator.telemetry,
            'pcm_buffer_bytes': runner.buffer_bytes if runner else 0,
            'pcm_peak_buffer_bytes': runner.peak_buffer_bytes if runner else 0,
            'pcm_transport': pcm_transport,
            'provider_attempts': ({'stt': self._stt_attempts,
                                  'llm': self.coordinator.telemetry.get('speculative_llm_attempts', 0)
                                  + self.coordinator.telemetry.get('final_llm_attempts', 0),
                                  'tts': self.coordinator.telemetry.get('speculative_tts_attempts', 0)
                                  + self.coordinator.telemetry.get('final_tts_attempts', 0)}),
            'capacity': self.coordinator._budget.capacity_snapshot(),
            'cleanup_status': 'released' if runner and runner.stream._transport_closed else 'owned',
            'stream_error': state.reason_code if state and state.status.value == 'failed' else None,
        }
