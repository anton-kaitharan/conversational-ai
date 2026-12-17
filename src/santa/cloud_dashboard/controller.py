"""Own one microphone and one mock-backed cloud pipeline session."""
from __future__ import annotations

import array
import asyncio
import inspect
import math
import io
import queue
import sys
import threading
import time
import uuid
import wave
from collections import deque
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any

from santa.audio.cloud_pipeline import CloudPipeline, PipelineError
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.endpoint import EndpointConfig


def mock_providers(*, ledger=None, allowances=None, cached_playback=False, output_device=None):
    """Mock providers optionally reserve explicitly authorized mock-only budgets."""
    def reserve(provider, input_units, output_units):
        if ledger is not None:
            if not allowances or provider not in allowances:
                from santa.cloud_dashboard.budget import BudgetError
                raise BudgetError('Mock allowance missing')
            ledger.reserve(allowances[provider], scope='mock', provider=provider,
                           input_units=input_units, output_units=output_units)
    class STT:
        def transcribe(self, wav, *, cancel):
            if cancel.is_set(): raise RuntimeError('Cancelled')
            with wave.open(io.BytesIO(wav), 'rb') as audio:
                seconds = audio.getnframes() / audio.getframerate()
            reserve('stt', math.ceil(seconds * 1000), max(10, math.ceil(seconds)))
            return SimpleNamespace(text='Mock visitor speech', latency_seconds=0.0)
    class LLM:
        def respond(self, text, *, cancel):
            if cancel.is_set(): raise RuntimeError('Cancelled')
            reserve('llm', len(text.encode('utf-8')), 512)
            return SimpleNamespace(text='Hello, my friend!', used_fallback=False)
        def reset(self): pass
    class TTS:
        def synthesize(self, text, *, cancel):
            if cancel.is_set(): raise RuntimeError('Cancelled')
            reserve('tts', len(text), 0)
            if cached_playback:
                from pathlib import Path
                path = Path(__file__).resolve().parents[3] / '.cache' / 'fish-audio-validation' / 'fish_sample_1.wav'
                if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
                    raise RuntimeError('Cached speaker sample unavailable')
                wav = path.read_bytes()
            else: wav = b'mock'
            return SimpleNamespace(wav=wav, first_audio_seconds=0.0)
    class Playback:
        def play(self, wav, *, cancel): return time.monotonic()
        def stop(self): pass
    if cached_playback:
        from santa.audio.cloud_runtime import SoundDevicePlayback
        playback = SoundDevicePlayback(output_device)
    else: playback = Playback()
    return STT(), LLM(), TTS(), playback


def _pcm16_frames(samples: array.array, frame_bytes: int) -> tuple[bytes, ...]:
    """Convert processed mono float samples to aligned little-endian PCM16."""
    values = array.array('h', (max(-32768, min(32767, round(float(value) * 32767)))
                               for value in samples))
    if sys.byteorder != 'little':
        values.byteswap()
    data = values.tobytes()
    if not data or len(data) % 2:
        raise ValueError('Captured audio cannot be framed as PCM16')
    return tuple(data[offset:offset + frame_bytes]
                 for offset in range(0, len(data), frame_bytes))


class SessionController:
    """Microphone is owned by one worker. All visitor data remains in memory."""
    def __init__(self, *, capture_factory=None, providers=None, mock_ledger=None, mock_allowances=None,
                 live_ledger=None, live_allowances=None, live_factory=None, streaming_factory=None):
        from santa.cloud_dashboard.audio_checks import AudioChecks
        self.audio_checks = AudioChecks()
        self._lock = threading.RLock()
        self._capture_factory = capture_factory
        self._providers = providers
        if providers is not None and mock_ledger is not None:
            raise ValueError('Mock ledger may only wrap the built-in mock providers')
        self._mock_ledger, self._mock_allowances = mock_ledger, mock_allowances
        self._live_ledger, self._live_allowances = live_ledger, live_allowances
        self._live_factory = live_factory
        self._streaming_factory = streaming_factory
        self._streaming_bridge = None
        self._async_loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._streaming_state: dict[str, Any] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._actions: queue.Queue[tuple[str, int, str | None]] = queue.Queue(maxsize=4)
        self._engine: CloudPipeline | None = None
        self._life: CloudAudioSession | None = None
        self._state = 'STOPPED'
        self._error = ''
        self._generation = 0
        self._turns = 0
        self._rms = 0.0
        self._metrics: dict[str, Any] | None = None
        self._capture_diagnostics: dict[str, Any] | None = None
        self._capture_id: str | None = None
        self._capture_phase = 'idle'
        self._operational_events: deque[dict[str, Any]] = deque(maxlen=96)
        self._current_turn_id: str | None = None
        self._history: deque[dict[str, str]] = deque(maxlen=16)
        self._config = {'input_device': None, 'output_device': None, 'gain': 1.0,
                        'cached_playback': False, 'mode': 'mock', 'engine': 'sequential'}

    def config(self) -> dict[str, Any]:
        with self._lock: return dict(self._config)

    def _event(self, name: str, *, generation: int | None = None,
               capture_id: str | None = None, reason: str | None = None) -> None:
        """Append bounded operational metadata only; never accept conversation data."""
        with self._lock:
            event: dict[str, Any] = {
                'at_unix_ms': time.time_ns() // 1_000_000,
                'event': name,
                'generation': self._generation if generation is None else generation,
            }
            ident = capture_id if capture_id is not None else self._current_turn_id
            if ident is not None:
                event['turn_id'] = ident
            if reason is not None:
                event['reason'] = reason
            self._operational_events.append(event)

    def configure(self, values: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if ((self._thread and self._thread.is_alive()) or
                    (self._loop_thread and self._loop_thread.is_alive())):
                raise RuntimeError('Stop the session and release its resources before changing configuration')
            if self.audio_checks.busy(): raise RuntimeError('Wait for the audio check to finish')
            if set(values) - set(self._config): raise ValueError('Unsupported setting')
            updated = {**self._config, **values}
            for key in ('input_device', 'output_device'):
                if updated[key] is not None and (type(updated[key]) is not int or updated[key] < 0):
                    raise ValueError('Device must be a non-negative index or null')
            gain = updated['gain']
            if type(gain) not in (int, float) or not math.isfinite(gain) or not .1 <= gain <= 4:
                raise ValueError('Gain must be between 0.1 and 4.0')
            if type(updated['cached_playback']) is not bool:
                raise ValueError('Cached playback must be true or false')
            if updated['mode'] not in ('mock', 'live'):
                raise ValueError('Unsupported provider mode')
            if updated['mode'] == 'live' and self._live_factory is None:
                raise RuntimeError('Live mode is not enabled for this server')
            if updated['engine'] not in ('sequential', 'speculative_streaming'):
                raise ValueError('Unsupported conversation engine')
            if updated['engine'] == 'speculative_streaming':
                if self._streaming_factory is None:
                    raise RuntimeError('Speculative streaming backend is unavailable on this server')
                if updated['mode'] != 'mock':
                    raise RuntimeError('Speculative streaming is available only with mock providers')
            if updated != self._config:
                from santa.cloud_dashboard.audio_checks import AudioChecks
                self.audio_checks = AudioChecks()
            self._config = updated
            return dict(updated)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = self._life.state.value if self._state == 'ACTIVE' and self._life else self._state
            streaming = dict(self._streaming_state)
            speculative_available = self._streaming_factory is not None
            live_available = self._live_factory is not None
            if self._config['engine'] == 'speculative_streaming' and state == State.TRANSCRIBING.value:
                state = {'drafting': State.THINKING.value, 'draft_ready': State.SYNTHESIZING.value,
                         'committed': State.SPEAKING.value, 'complete': State.COOLDOWN.value}.get(
                             streaming.get('draft_status'), state)
            return {'state': state, 'generation': self._generation, 'rms': self._rms,
                    'turns': self._turns, 'history': list(self._history), 'metrics': self._metrics,
                    'capture_diagnostics': self._capture_diagnostics, 'error': self._error,
                    'mock': self._config['mode'] == 'mock', 'capture_id': self._capture_id,
                    'capture_phase': self._capture_phase, 'events': list(self._operational_events),
                    'engine': self._config['engine'],
                    'engine_options': ['sequential'] + (['speculative_streaming']
                        if self._streaming_factory is not None else []),
                    'engine_capabilities': {
                        'sequential': {'available': True},
                        'speculative_streaming': {'available': speculative_available,
                            'experimental_mock_streaming_enabled': speculative_available,
                            'reason': None if speculative_available else
                                'Restart with the explicit mock streaming launcher option.'},
                        'external_provider_execution_available': live_available,
                        'external_provider_execution_enabled': bool(
                            self._config['mode'] == 'live' and live_available),
                    },
                    'capture_state': self._capture_phase,
                    'streaming_connection': streaming.get('streaming_connection', 'idle'),
                    'interim_transcript': streaming.get('interim_transcript'),
                    'authoritative_transcript': streaming.get('authoritative_transcript'),
                    'draft_status': streaming.get('draft_status', 'idle'),
                    'committed': streaming.get('committed', False),
                    'playback_status': streaming.get('playback_status', 'idle'),
                    'speculation': streaming.get('speculation', {}),
                    'provider_attempts': streaming.get('provider_attempts', {'stt': 0, 'llm': 0, 'tts': 0}),
                    'pcm_buffer_bytes': streaming.get('pcm_buffer_bytes', 0),
                    'pcm_peak_buffer_bytes': streaming.get('pcm_peak_buffer_bytes', 0),
                    'pcm_transport': streaming.get('pcm_transport'),
                    'remaining_protected_capacity': streaming.get('capacity', {}),
                    'stream_error': streaming.get('stream_error'),
                    'resource_cleanup': streaming.get('cleanup_status', 'released' if self._state == 'STOPPED' else 'owned')}

    def budget_status(self) -> dict[str, Any]:
        if self._mock_ledger is None:
            return {'mode': 'mock', 'tracking': False, 'allowances': {}}
        from santa.cloud_dashboard.budget import BudgetError
        try:
            return {'mode': 'mock', 'tracking': True,
                    'allowances': {key: self._mock_ledger.status(value)
                                   for key, value in (self._mock_allowances or {}).items()}}
        except BudgetError:
            return {'mode': 'mock', 'tracking': True, 'error': 'Allowance ledger unavailable', 'allowances': {}}

    def live_budget_status(self) -> dict[str, Any]:
        if self._live_ledger is None:
            return {'tracking': False, 'live_enabled': False, 'allowances': {}}
        from santa.cloud_dashboard.budget import BudgetError
        try:
            result = {}
            for provider, ident in (self._live_allowances or {}).items():
                value = self._live_ledger.status(ident)
                if provider not in ('stt', 'llm', 'tts') or value['scope'] != 'live' or value['provider'] != provider:
                    raise BudgetError('Invalid allowance')
                result[provider] = value
            return {'tracking': True, 'live_enabled': self._live_factory is not None, 'allowances': result}
        except BudgetError:
            return {'tracking': True, 'live_enabled': False, 'error': 'Allowance ledger unavailable', 'allowances': {}}

    def start(self) -> dict[str, Any]:
        with self._lock:
            if ((self._thread and self._thread.is_alive()) or
                    (self._loop_thread and self._loop_thread.is_alive())):
                raise RuntimeError('A session or its resources are still active')
            if self.audio_checks.busy(): raise RuntimeError('Wait for the audio check to finish')
            if self._config['engine'] == 'speculative_streaming' and self._config['mode'] != 'mock':
                raise RuntimeError('Speculative streaming is available only with mock providers')
            if self._mock_ledger is not None:
                from santa.cloud_dashboard.budget import BudgetError
                if not self._mock_allowances or set(self._mock_allowances) != {'stt', 'llm', 'tts'}:
                    raise RuntimeError('All three mock allowances are required')
                try:
                    for provider, ident in self._mock_allowances.items():
                        allowance = self._mock_ledger.status(ident)
                        if allowance['scope'] != 'mock' or allowance['provider'] != provider or allowance['remaining_requests'] <= 0:
                            raise BudgetError('Mock allowance missing, mismatched or exhausted')
                except BudgetError:
                    raise RuntimeError('Mock allowance missing, mismatched or exhausted') from None
            self._stop.clear()
            self._actions = queue.Queue(maxsize=4)
            self._history.clear(); self._metrics = None; self._capture_diagnostics = None; self._turns = 0; self._error = ''
            self._generation += 1
            self._state = 'INITIALIZING'
            self._capture_id = None; self._capture_phase = 'idle'
            self._current_turn_id = None
            self._streaming_state = {'cleanup_status': 'starting'}
            self._event('session_started', generation=self._generation)
            self._thread = threading.Thread(target=self._run, daemon=True, name='olaf-dashboard-audio')
            self._thread.start()
            return self.snapshot()

    def start_audio_check(self, kind: str):
        with self._lock:
            if self._thread and self._thread.is_alive(): raise RuntimeError('Stop the session before testing audio')
            self.audio_checks.start(kind, self._config)
            return {'status': 'started'}

    def capture(self, action: str, generation: int, capture_id: str | None = None) -> dict[str, str | int]:
        with self._lock:
            if self._state != 'ACTIVE' or not self._life or self._life.state not in (State.LISTENING, State.CAPTURING):
                raise RuntimeError('Recording is unavailable in the current state')
            if type(generation) is not int or generation != self._generation:
                self._event('capture_rejected', reason='stale_generation')
                raise RuntimeError('Dashboard session changed; refresh before recording')
            if action == 'start':
                if capture_id is not None or self._life.state != State.LISTENING or self._capture_phase != 'idle':
                    self._event('capture_rejected', reason='start_not_available')
                    raise RuntimeError('A recording is already active or starting')
                ident = uuid.uuid4().hex
                self._capture_id, self._capture_phase = ident, 'starting'
                queued = ('capture_start', generation, ident)
            elif action == 'finish':
                if (self._life.state != State.CAPTURING or self._capture_phase != 'capturing' or
                        not isinstance(capture_id, str) or capture_id != self._capture_id):
                    self._event('capture_rejected', reason='finish_not_available')
                    raise RuntimeError('This recording is no longer active; refresh the dashboard')
                self._capture_phase = 'finishing'
                ident = capture_id
                queued = ('capture_finish', generation, ident)
            else:
                raise ValueError('Capture action must be start or finish')
            try:
                self._actions.put_nowait(queued)
            except queue.Full:
                self._capture_id = None
                self._capture_phase = 'idle'
                self._event('capture_rejected', generation=generation, capture_id=ident, reason='action_queue_full')
                raise RuntimeError('Capture action queue is busy; retry after status refresh') from None
            event_name = 'capture_start_requested' if action == 'start' else 'capture_finish_requested'
            self._event(event_name, generation=generation, capture_id=ident)
            return {'status': 'starting' if action == 'start' else 'finishing',
                    'generation': generation, 'capture_id': ident}

    def reset(self) -> dict[str, str]:
        bridge = loop = None
        with self._lock:
            engine = self._engine
            bridge, loop = self._streaming_bridge, self._async_loop
            if self._state != 'ACTIVE' or (not engine and not bridge):
                raise RuntimeError('No active session')
            self._generation += 1
            self._history.clear(); self._turns = 0; self._metrics = None; self._capture_diagnostics = None; self._error = ''
            self._capture_id = None; self._capture_phase = 'idle'
            self._current_turn_id = None
            while True:
                try: self._actions.get_nowait()
                except queue.Empty: break
            generation = self._generation
            self._event('session_reset_requested', generation=generation)
        try:
            if bridge is not None and loop is not None:
                asyncio.run_coroutine_threadsafe(bridge.reset(), loop).result(timeout=4.0)
            elif engine is not None:
                engine.reset()
            self._actions.put_nowait(('reset', generation, None))
        except Exception as exc:
            with self._lock:
                self._error = 'Streaming reset cleanup failed.'
                self._streaming_state['cleanup_status'] = 'failed'
                self._state = 'ERROR'
                self._event('session_reset_failed', generation=generation, reason=type(exc).__name__)
            raise RuntimeError('Session reset failed; resources are not safe to reuse') from None
        self._event('session_reset', generation=generation)
        return {'status': 'reset'}

    def stop(self) -> dict[str, str]:
        bridge = loop = engine = None
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                if self._loop_thread and self._loop_thread.is_alive():
                    self._state = 'ERROR'
                    self._streaming_state['cleanup_status'] = 'failed'
                    raise RuntimeError('Session event loop is still active; resources are not safe to reuse')
                self._state = 'STOPPED'
                return {'status': 'stopped'}
            self._generation += 1; self._history.clear(); self._state = 'STOPPING'; self._stop.set()
            self._capture_id = None; self._capture_phase = 'idle'
            self._event('session_stop_requested', generation=self._generation)
            engine, bridge, loop = self._engine, self._streaming_bridge, self._async_loop
        try:
            if engine:
                engine.stop()
            if bridge is not None and loop is not None:
                asyncio.run_coroutine_threadsafe(bridge.stop(), loop).result(timeout=4.0)
            thread = self._thread
            if thread:
                thread.join(timeout=5.0)
            with self._lock:
                loop_thread = self._loop_thread
                if (thread and thread.is_alive()) or (loop_thread and loop_thread.is_alive()):
                    raise TimeoutError('cleanup deadline exceeded')
                self._streaming_state['cleanup_status'] = 'released'
                self._state = 'STOPPED'
            return {'status': 'stopped'}
        except Exception as exc:
            with self._lock:
                self._error = 'Session cleanup failed or exceeded its deadline.'
                self._streaming_state['cleanup_status'] = 'failed'
                self._state = 'ERROR'
                self._event('session_cleanup_failed', reason=type(exc).__name__)
            raise RuntimeError('Session cleanup failed; resources are not safe to reuse') from None

    def shutdown(self) -> None:
        try:
            self.stop()
        finally:
            self.audio_checks.shutdown()
            thread = self._thread
            if thread: thread.join(timeout=5)

    def _run(self) -> None:
        from santa.audio.capture import MicrophoneCapture
        from santa.audio.session_lock import SessionLock
        factory = self._capture_factory or MicrophoneCapture
        try:
            with SessionLock(), factory(device=self._config['input_device'], gain=self._config['gain']) as mic:
                life = CloudAudioSession(config=EndpointConfig(min_rms=.0036), discard_audio=mic.discard_pending)
                if self._config['engine'] == 'speculative_streaming':
                    self._run_speculative_session(mic, life)
                    return
                if self._config['mode'] == 'live':
                    if self._live_factory is None: raise RuntimeError('Live mode is not enabled')
                    providers = self._live_factory(self._config['output_device'])
                else:
                    providers = self._providers or mock_providers(ledger=self._mock_ledger, allowances=self._mock_allowances,
                        cached_playback=self._config['cached_playback'], output_device=self._config['output_device'])
                turn_generation: list[int | None] = [None]
                def observe(role: str, text: str) -> None:
                    with self._lock:
                        if self._state == 'ACTIVE' and turn_generation[0] == self._generation:
                            self._history.append({'role': role, 'text': text})
                engine = CloudPipeline(life, *providers, transcript_observer=lambda t: observe('visitor', t),
                                       response_observer=lambda t: observe('olaf', t))
                token = life.start()
                with self._lock:
                    if self._stop.is_set(): return
                    self._life, self._engine, self._state = life, engine, 'ACTIVE'
                samples, raw, pending = array.array('f'), array.array('f'), array.array('f')
                dropped_start = mic.dropped_frames
                while not self._stop.is_set():
                    try: action = self._actions.get_nowait()
                    except queue.Empty: action = None
                    if action is not None:
                        action_name, action_generation, action_capture_id = action
                    else:
                        action_name, action_generation, action_capture_id = None, -1, None
                    if action_name is not None and action_generation != self._generation:
                        self._event('capture_action_discarded', generation=action_generation,
                                    capture_id=action_capture_id, reason='stale_generation')
                        continue
                    if action_name == 'reset':
                        samples, raw, pending = array.array('f'), array.array('f'), array.array('f')
                        token = life.generation()
                    elif action_name == 'capture_start':
                        with self._lock:
                            valid = (action_capture_id == self._capture_id and self._capture_phase == 'starting' and
                                     life.state == State.LISTENING and action_generation == self._generation)
                            if valid:
                                mic.discard_pending(); dropped_start = mic.dropped_frames
                                self._error = ''
                                samples, raw = array.array('f'), array.array('f')
                                life.begin_manual(); self._capture_phase = 'capturing'
                        if valid:
                            self._event('capture_started', generation=action_generation, capture_id=action_capture_id)
                        else:
                            self._event('capture_action_discarded', generation=action_generation,
                                        capture_id=action_capture_id, reason='state_changed')
                    elif action_name == 'capture_finish':
                        with self._lock:
                            valid = (action_capture_id == self._capture_id and self._capture_phase == 'finishing' and
                                     life.state == State.CAPTURING and action_generation == self._generation)
                        if not valid:
                            self._event('capture_action_discarded', generation=action_generation,
                                        capture_id=action_capture_id, reason='state_changed')
                            continue
                        for _ in range(mic.pending_blocks()):
                            try: b, r, _ = mic.read_with_diagnostics(timeout=0)
                            except TimeoutError: break
                            samples.extend(b); raw.extend(r)
                        over_limit = len(samples) > 240000
                        if over_limit:
                            samples, raw = array.array('f'), array.array('f')
                        count = len(samples)
                        dropped = mic.dropped_frames - dropped_start
                        rms = math.sqrt(sum(x*x for x in samples) / count) if count else 0.0
                        raw_rms = math.sqrt(sum(x*x for x in raw) / len(raw)) if raw else 0.0
                        duration_ms = count * 1000 // 16000
                        reason = ('too_long' if over_limit else 'dropped_audio' if dropped else
                                  'too_short' if duration_ms < 250 else 'too_quiet' if rms < .0036 else None)
                        with self._lock:
                            self._capture_diagnostics = {'rms': rms, 'raw_rms': raw_rms,
                                'peak': max((abs(x) for x in samples), default=0.0),
                                'clipping_percent': sum(abs(x) >= .999 for x in samples) * 100 / count if count else 0.0,
                                'dropped_frames': dropped, 'duration_ms': duration_ms, 'rejection_reason': reason}
                        utterance = life.finish_manual(samples, raw_samples=raw,
                            dropped_frames=dropped, capture_end=time.monotonic())
                        samples, raw = array.array('f'), array.array('f')
                        with self._lock:
                            if action_generation == self._generation and self._capture_id == action_capture_id:
                                self._capture_id = None; self._capture_phase = 'idle'
                            self._current_turn_id = action_capture_id
                        self._event('capture_finalized' if utterance else 'capture_rejected',
                                    generation=action_generation, capture_id=action_capture_id,
                                    reason='accepted' if utterance else (reason or 'rejected'))
                        if utterance:
                            with self._lock:
                                self._capture_diagnostics = {'rms': utterance.rms, 'raw_rms': utterance.raw_rms,
                                    'peak': utterance.peak, 'clipping_percent': utterance.clipping_percent,
                                    'dropped_frames': utterance.dropped_frames, 'duration_ms': utterance.duration_ms}
                            with self._lock: turn_generation[0] = self._generation
                            metrics = engine.run_turn(utterance, token, life.cancel, turn_id=action_capture_id,
                                event_observer=lambda name, ident: self._event(name, generation=action_generation,
                                                                              capture_id=ident))
                            if metrics:
                                with self._lock:
                                    if turn_generation[0] == self._generation:
                                        self._turns += 1; self._metrics = asdict(metrics)
                                        self._event('turn_completed', generation=action_generation,
                                                    capture_id=action_capture_id)
                        else:
                            with self._lock: self._error = 'Recording was too short, quiet or had dropped audio.'
                    try: block, original, levels = mic.read_with_diagnostics(timeout=.2)
                    except TimeoutError: continue
                    with self._lock: self._rms = float(levels['rms_after_gain'])
                    if life.state == State.CAPTURING:
                        samples.extend(block); raw.extend(original)
                        if len(samples) > 240000:
                            life.finish_manual(array.array('f')); samples, raw = array.array('f'), array.array('f')
                            with self._lock:
                                self._error = 'Recording exceeded 15 seconds and was discarded.'
                                old_id = self._capture_id
                                self._capture_id = None; self._capture_phase = 'idle'
                            self._event('capture_rejected', capture_id=old_id, reason='maximum_duration')
                    elif life.state == State.COOLDOWN:
                        pending.extend(block)
                        while len(pending) >= 320:
                            life.feed(pending[:320]); del pending[:320]
                engine.stop()
        except PipelineError as exc:
            from santa.cloud_dashboard.budget import BudgetError
            with self._lock:
                self._error = (('Live' if self._config['mode'] == 'live' else 'Mock') +
                               ' allowance missing, unavailable or exhausted.' if isinstance(exc.__cause__, BudgetError)
                               else ('Provider request failed or timed out. Check connectivity and allowance.'
                                     if self._config['mode'] == 'live' else 'Session failed. Check the microphone and retry.'))
                self._state = 'ERROR'
                self._capture_id = None; self._capture_phase = 'idle'
                self._event('turn_failed', generation=self._generation, reason='pipeline_error')
        except Exception:
            with self._lock:
                self._error = 'Session failed. Check the microphone and retry.'; self._state = 'ERROR'
                self._capture_id = None; self._capture_phase = 'idle'
                self._event('session_failed', generation=self._generation, reason='runtime_error')
        finally:
            with self._lock:
                self._life = self._engine = None
                self._rms = 0.0
                self._capture_id = None; self._capture_phase = 'idle'
                self._current_turn_id = None
                if self._state != 'ERROR': self._state = 'STOPPED'
                self._event('session_stopped', generation=self._generation)

    def _run_speculative_session(self, mic, life) -> None:
        """Bridge synchronous mic ownership to one owned async runner loop."""
        if self._streaming_factory is None or self._config['mode'] != 'mock':
            raise RuntimeError('Speculative streaming backend is unavailable')
        loop_ready = threading.Event()
        loop_holder: dict[str, asyncio.AbstractEventLoop] = {}

        def loop_main() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop_holder['loop'] = loop
            with self._lock:
                self._async_loop = loop
            loop_ready.set()
            try:
                loop.run_forever()
            finally:
                pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.close()

        loop_thread = threading.Thread(target=loop_main, daemon=True, name='olaf-speculative-loop')
        with self._lock:
            self._loop_thread = loop_thread
        loop_thread.start()
        if not loop_ready.wait(2.0):
            raise RuntimeError('Speculative event loop failed to start')
        loop = loop_holder['loop']
        bridge = None
        session_generation = self._generation

        async def make_bridge():
            value = self._streaming_factory(session_generation)
            return await value if inspect.isawaitable(value) else value

        try:
            bridge = asyncio.run_coroutine_threadsafe(make_bridge(), loop).result(timeout=5.0)
            if not all(callable(getattr(bridge, name, None))
                       for name in ('run_turn', 'reset', 'stop', 'snapshot')):
                raise RuntimeError('Streaming factory returned an invalid session bridge')
            token = life.start()
            with self._lock:
                if self._stop.is_set():
                    return
                self._streaming_bridge = bridge
                self._life, self._engine = life, None
                self._state = 'ACTIVE'
                self._streaming_state = {'cleanup_status': 'owned', 'streaming_connection': 'idle'}
            samples, raw = array.array('f'), array.array('f')
            dropped_start = mic.dropped_frames
            while not self._stop.is_set():
                try:
                    action = self._actions.get_nowait()
                except queue.Empty:
                    action = None
                if action is not None:
                    action_name, action_generation, action_capture_id = action
                else:
                    action_name, action_generation, action_capture_id = None, -1, None
                if action_name is not None and action_generation != self._generation:
                    self._event('capture_action_discarded', generation=action_generation,
                                capture_id=action_capture_id, reason='stale_generation')
                    continue
                if action_name == 'reset':
                    samples, raw = array.array('f'), array.array('f')
                    token = life.reset()
                    mic.discard_pending()
                    dropped_start = mic.dropped_frames
                elif action_name == 'capture_start':
                    with self._lock:
                        valid = (action_capture_id == self._capture_id and self._capture_phase == 'starting'
                                 and life.state == State.LISTENING and action_generation == self._generation)
                        if valid:
                            mic.discard_pending(); dropped_start = mic.dropped_frames
                            self._error = ''
                            samples, raw = array.array('f'), array.array('f')
                            life.begin_manual(); self._capture_phase = 'capturing'
                    if valid:
                        self._event('capture_started', generation=action_generation,
                                    capture_id=action_capture_id)
                elif action_name == 'capture_finish':
                    with self._lock:
                        valid = (action_capture_id == self._capture_id and self._capture_phase == 'finishing'
                                 and life.state == State.CAPTURING and action_generation == self._generation)
                    if valid:
                        for _ in range(mic.pending_blocks()):
                            try:
                                block, original, _levels = mic.read_with_diagnostics(timeout=0)
                            except TimeoutError:
                                break
                            samples.extend(block); raw.extend(original)
                        over_limit = len(samples) > 240000
                        if over_limit:
                            samples, raw = array.array('f'), array.array('f')
                        count = len(samples)
                        dropped = mic.dropped_frames - dropped_start
                        rms = math.sqrt(sum(x*x for x in samples) / count) if count else 0.0
                        raw_rms = math.sqrt(sum(x*x for x in raw) / len(raw)) if raw else 0.0
                        duration_ms = count * 1000 // 16000
                        reason = ('too_long' if over_limit else 'dropped_audio' if dropped else
                                  'too_short' if duration_ms < 250 else 'too_quiet' if rms < .0036 else None)
                        self._capture_diagnostics = {'rms': rms, 'raw_rms': raw_rms,
                            'peak': max((abs(x) for x in samples), default=0.0),
                            'clipping_percent': sum(abs(x) >= .999 for x in samples) * 100 / count if count else 0.0,
                            'dropped_frames': dropped, 'duration_ms': duration_ms,
                            'rejection_reason': reason}
                        utterance = life.finish_manual(samples, raw_samples=raw, dropped_frames=dropped,
                                                       capture_end=time.monotonic())
                        samples, raw = array.array('f'), array.array('f')
                        with self._lock:
                            if action_generation == self._generation and self._capture_id == action_capture_id:
                                self._capture_id = None; self._capture_phase = 'idle'
                            self._current_turn_id = action_capture_id
                        self._event('capture_finalized' if utterance else 'capture_rejected',
                            generation=action_generation, capture_id=action_capture_id,
                            reason='accepted' if utterance else (reason or 'rejected'))
                        if utterance:
                            frames = _pcm16_frames(utterance.samples, 2560)
                            with self._lock:
                                self._capture_diagnostics = {'rms': utterance.rms,
                                    'raw_rms': utterance.raw_rms, 'peak': utterance.peak,
                                    'clipping_percent': utterance.clipping_percent,
                                    'dropped_frames': utterance.dropped_frames,
                                    'duration_ms': utterance.duration_ms}
                            started = time.monotonic()
                            turn_future = asyncio.run_coroutine_threadsafe(bridge.run_turn(frames), loop)
                            turn_generation = action_generation
                            failure = None
                            while True:
                                self._publish_streaming_state(bridge)
                                if turn_future.done():
                                    try:
                                        turn_future.result()
                                    except Exception as exc:
                                        failure = exc
                                    break
                                if self._stop.is_set() or turn_generation != self._generation:
                                    # stop/reset runs concurrently on the owned loop;
                                    # do not synchronously cancel a provider thread.
                                    pass
                                time.sleep(.025)
                            self._publish_streaming_state(bridge)
                            if failure is not None:
                                if self._stop.is_set() or turn_generation != self._generation:
                                    continue
                                raise RuntimeError('Speculative turn failed') from None
                            bridge_state = bridge.snapshot()
                            coordinator = bridge.coordinator
                            if (action_generation == self._generation and coordinator.history):
                                last = coordinator.history[-1]
                                with self._lock:
                                    if action_generation == self._generation:
                                        self._history.extend(({'role': 'visitor', 'text': last.user_text},
                                                              {'role': 'olaf', 'text': last.assistant_text}))
                                        self._turns += 1
                                        self._metrics = {'total_seconds': time.monotonic() - started,
                                            'engine': 'speculative_streaming',
                                            'provider_attempts': bridge_state.get('provider_attempts', {})}
                                        self._event('turn_completed', generation=action_generation,
                                                    capture_id=action_capture_id)
                            life.reset()
                            mic.discard_pending()
                            dropped_start = mic.dropped_frames
                        else:
                            with self._lock:
                                self._error = 'Recording was too short, quiet or had dropped audio.'
                    else:
                        self._event('capture_action_discarded', generation=action_generation,
                                    capture_id=action_capture_id, reason='state_changed')
                try:
                    block, _original, levels = mic.read_with_diagnostics(timeout=.2)
                except TimeoutError:
                    continue
                with self._lock:
                    self._rms = float(levels['rms_after_gain'])
                if life.state == State.CAPTURING:
                    samples.extend(block); raw.extend(_original)
                    if len(samples) > 240000:
                        life.finish_manual(array.array('f'))
                        samples, raw = array.array('f'), array.array('f')
                        with self._lock:
                            self._error = 'Recording exceeded 15 seconds and was discarded.'
                            old_id = self._capture_id
                            self._capture_id = None; self._capture_phase = 'idle'
                        self._event('capture_rejected', capture_id=old_id, reason='maximum_duration')
            if bridge is not None:
                asyncio.run_coroutine_threadsafe(bridge.stop(), loop).result(timeout=4.0)
                self._streaming_state.update(bridge.snapshot())
                self._streaming_state['cleanup_status'] = 'released'
        finally:
            if bridge is not None:
                try:
                    asyncio.run_coroutine_threadsafe(bridge.stop(), loop).result(timeout=4.0)
                except Exception:
                    with self._lock:
                        self._streaming_state['cleanup_status'] = 'failed'
                    raise RuntimeError('Speculative resources could not be released') from None
            loop.call_soon_threadsafe(loop.stop)
            loop_thread.join(timeout=3.0)
            with self._lock:
                self._async_loop = None
                if loop_thread.is_alive():
                    self._streaming_state['cleanup_status'] = 'failed'
                    self._state = 'ERROR'
                    self._error = 'Speculative event loop did not stop safely.'
                self._loop_thread = loop_thread if loop_thread.is_alive() else None
                self._streaming_bridge = None

    def _publish_streaming_state(self, bridge) -> None:
        value = bridge.snapshot()
        with self._lock:
            self._streaming_state = value
