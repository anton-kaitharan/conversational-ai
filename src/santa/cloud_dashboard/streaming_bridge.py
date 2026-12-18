"""Small sync-controller bridge to the isolated accounted streaming runner.

The bridge owns a coordinator for one dashboard session and creates a fresh
accounted Flux runner for each submitted turn, whether that turn came from an
explicit manual capture or the isolated scripted hands-free mock. Dashboard
factories supply only mock-scope streams and fake provider/playback transports.
"""
from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterable, Callable, Sequence
import ipaddress
from urllib.parse import urlsplit

from santa.speculation.accounted_flux import _BudgetedFlux
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.session_runner import StreamingSessionRunner
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind
from santa.cloud_dashboard.transcript_wake import WakeDecision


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
        self._playback_handoffs = 0
        self._consumed_wakes: set[tuple[int, str]] = set()

    async def run_turn(self, frames: Sequence[bytes]) -> StreamingSessionRunner:
        runner = await self._start_runner()
        try:
            for frame in frames:
                await runner.submit_pcm_backpressured(frame, generation=runner.generation, timeout=5.0)
                await asyncio.sleep(0)
            await runner.finish_audio(generation=runner.generation)
            await runner.wait_complete(timeout=15.0)
            self._record_handoff()
            return runner
        except BaseException:
            await runner.stop(reason='controller_turn_failed')
            raise

    async def run_authoritative_text(self, decision: WakeDecision, *, generation: int,
                                     valid: Callable[[], bool]) -> None:
        """Run accepted wake text through protected final response without another STT call."""
        if (self._closed or not valid() or not isinstance(decision, WakeDecision)
                or not decision.accepted or not decision.turn_id or decision.generation != generation):
            raise RuntimeError('An accepted wake from the active session is required')
        key = (generation, decision.turn_id)
        if key in self._consumed_wakes or len(self._consumed_wakes) >= 1024:
            raise RuntimeError('Wake decision was already consumed or the session is full')
        self._consumed_wakes.add(key)
        text = decision.question or 'Hello Olaf, please greet me.'
        turn_id, generation = await self.coordinator.begin_turn()
        try:
            if not valid():
                raise RuntimeError('Accepted wake belongs to a stale session')
            await self.coordinator.handle_event(TranscriptEvent(
                turn_id, generation, 0, TranscriptEventKind.END_OF_TURN, text=text))
            turn = self.coordinator._turn
            terminal = (turn.eot_task or turn.fallback_task) if turn else None
            if terminal is not None:
                await asyncio.wait_for(asyncio.shield(terminal), timeout=20.0)
            state = self.coordinator.state
            if not state or state.status.value != 'complete' or state.playback_count != 1:
                raise RuntimeError('Accepted wake response did not complete')
            self._record_handoff()
        except BaseException:
            if self.coordinator.state and self.coordinator.state.turn_id == turn_id:
                await self.coordinator.reset()
            raise

    async def run_streaming_turn(self, frames: AsyncIterable[bytes], *,
                                 validate_end: Callable[[], bool]) -> StreamingSessionRunner:
        """Stream captured frames until authoritative EOT, without forcing it.

        The producer is cancelled as soon as the reader terminates. Its owner
        must bound any blocking capture read and discard pending device audio
        before rearming after playback.
        """
        runner = await self._start_runner(validate_end=validate_end)

        async def pump() -> None:
            async for frame in frames:
                await runner.submit_pcm_backpressured(frame, generation=runner.generation, timeout=5.0)

        producer = asyncio.create_task(pump(), name='olaf-capture-producer')
        try:
            done, _ = await asyncio.wait(
                {producer, runner._reader, runner._writer}, timeout=20.0,
                return_when=asyncio.FIRST_COMPLETED)
            if not done:
                raise TimeoutError('Streaming capture exceeded its deadline')
            if runner._reader not in done:
                for task in done:
                    task.result()
                raise RuntimeError('Capture or transport ended before authoritative EOT')
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
            await runner.wait_natural_complete(timeout=20.0)
            self._record_handoff()
            return runner
        except BaseException:
            await runner.stop(reason='controller_turn_failed')
            raise
        finally:
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)

    def _record_handoff(self) -> None:
        state = self.coordinator.state
        if state is not None and state.playback_count == 1:
            self._playback_handoffs += 1

    async def _start_runner(self, *, validate_end: Callable[[], bool] | None = None) -> StreamingSessionRunner:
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
        runner = StreamingSessionRunner(self.coordinator, stream, validate_end=validate_end)
        self.current_runner = runner
        # A one-use accounted stream capability is claimed during open(); even
        # a rejected/failed connection consumes that bounded request attempt.
        self._stt_attempts += 1
        try:
            await runner.start()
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
        audio = None
        if runner is not None:
            wrapped = runner.stream.transport
            try:
                pcm_transport = wrapped.budget.status(wrapped.capability.reservation_id)
            except Exception:
                pcm_transport = {'status': 'unavailable'}
        audio_transport = getattr(self.coordinator, '_audio', None)
        if callable(getattr(audio_transport, 'snapshot', None)):
            audio = audio_transport.snapshot()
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
            'playback_handoffs': self._playback_handoffs,
            'capacity': self.coordinator._budget.capacity_snapshot(),
            'cleanup_status': 'released' if runner and runner.stream._transport_closed else 'owned',
            'stream_error': state.reason_code if state and state.status.value == 'failed' else None,
            **(audio or {}),
        }
