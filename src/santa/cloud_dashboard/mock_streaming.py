"""Explicitly local synthetic runtime for the experimental dashboard engine."""
from __future__ import annotations

import array
import asyncio
import io
import json
import math
import struct
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

from websockets.asyncio.server import serve

from santa.cloud_dashboard.budget import BudgetLedger
from santa.cloud_dashboard.controller import SessionController
from santa.cloud_dashboard.streaming_bridge import StreamingSessionBridge
from santa.dialogue.groq import Config
from santa.dialogue.policy import validate_response
from santa.cloud_dashboard.handsfree import MockHandsFreeDriver
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.durable_budget import DurableMockBudget
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport


def _cached_sample_wav(project_root: Path) -> bytes:
    """Read the existing Fish sample and normalize its WAV container in memory."""
    import struct

    path = project_root / '.cache' / 'fish-audio-validation' / 'fish_sample_1.wav'
    if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
        raise RuntimeError('Cached speaker sample is unavailable or exceeds the safety limit')
    source = path.read_bytes()
    if len(source) < 44 or source[:4] != b'RIFF' or source[8:12] != b'WAVE':
        raise RuntimeError('Cached speaker sample is not a RIFF/WAVE file')
    offset, format_info, pcm = 12, None, None
    while offset + 8 <= len(source):
        name = source[offset:offset + 4]
        declared = struct.unpack_from('<I', source, offset + 4)[0]
        start = offset + 8
        end = min(len(source), start + declared)
        chunk = source[start:end]
        if name == b'fmt ' and len(chunk) >= 16:
            format_info = struct.unpack_from('<HHIIHH', chunk)
        elif name == b'data':
            # Historical cached Fish samples contain an oversized RIFF data
            # length. Trust the bounded file length, then normalize the header.
            pcm = chunk
        offset = start + declared + (declared & 1)
    if format_info is None or pcm is None:
        raise RuntimeError('Cached speaker sample is missing WAV format or audio data')
    encoding, channels, rate, _byte_rate, block_align, bits = format_info
    if (encoding, channels, rate, block_align, bits) != (1, 1, 44100, 2, 16):
        raise RuntimeError('Cached speaker sample must be mono 44.1 kHz PCM16')
    pcm = pcm[:len(pcm) - (len(pcm) % 2)]
    if not 0 < len(pcm) <= 44100 * 15 * 2:
        raise RuntimeError('Cached speaker sample must be mono 44.1 kHz and no longer than 15 seconds')
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return output.getvalue()


class SyntheticMicrophone:
    """Deterministic in-memory source used only by the explicit mock launcher."""

    source_rate = 16000
    channels = 1
    dropped_frames = 0

    def __init__(self, *, gain: float = 1.0, **_kwargs):
        self.gain = gain
        self._index = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def discard_pending(self) -> int:
        return 0

    def pending_blocks(self) -> int:
        return 0

    def read_with_diagnostics(self, timeout: float):
        time.sleep(min(max(timeout, 0.0), 1024 / self.source_rate))
        raw = array.array('f')
        for _ in range(1024):
            raw.append(0.055 * math.sin(2.0 * math.pi * 220.0 * self._index / 16000.0))
            self._index += 1
        processed = array.array('f', (max(-1.0, min(1.0, sample * self.gain)) for sample in raw))
        rms = math.sqrt(sum(value * value for value in processed) / len(processed))
        return processed, raw, {'rms_after_gain': rms}


class HandsFreeSyntheticMicrophone(SyntheticMicrophone):
    """Paced capture fixture with silence between scripted speech bursts."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._speech_samples = 0

    def start_synthetic_turn(self) -> None:
        self._speech_samples = 16000

    def read_with_diagnostics(self, timeout: float):
        if self._speech_samples > 0:
            self._speech_samples = max(0, self._speech_samples - 1024)
            return super().read_with_diagnostics(timeout)
        time.sleep(min(max(timeout, 0.0), 1024 / self.source_rate))
        silence = array.array('f', [0.0]) * 1024
        return silence, silence, {'rms_after_gain': 0.0}


HANDS_FREE_MOCK_TRANSCRIPTS = (
    'Hi Olaf, how are you?',
    'My favourite colour is blue.',
    'What is my favourite colour?',
    'Tell me something about snow.',
    'Can you tell me a short story?',
    'Do you like winter?',
    'What makes you smile?',
    'Can you tell me a joke?',
    'What is your favourite winter activity?',
    'Merry Christmas, Olaf!',
)


class LocalFluxFixture:
    """A loopback WebSocket fixture that returns one deterministic turn per stream."""

    transcript = 'Hello Olaf, how are you?'

    def __init__(self, transcripts: tuple[str, ...] | None = None, *, natural_eot: bool = False,
                 eager_transcript: str | None = None):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True,
                                        name='olaf-local-flux-fixture')
        self._ready = threading.Event()
        self._server = None
        self._closed = False
        self._lock = threading.Lock()
        self._audio_bytes = 0
        self._connection_count = 0
        self._transcripts = transcripts or (self.transcript,)
        self._natural_eot = natural_eot
        self._eager_transcript = eager_transcript
        self._thread.start()
        if not self._ready.wait(3.0):
            raise RuntimeError('Local Flux fixture did not start')
        future = asyncio.run_coroutine_threadsafe(self._open(), self._loop)
        self._server = future.result(timeout=3.0)
        port = self._server.sockets[0].getsockname()[1]
        self.endpoint = f'ws://127.0.0.1:{port}/v2/listen'

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()
        pending = [task for task in asyncio.all_tasks(self._loop) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        self._loop.close()

    async def _open(self):
        return await serve(self._handle, '127.0.0.1', 0, compression=None, max_size=8192)

    async def _handle(self, socket):
        from santa.audio.endpoint import EnergyEndpoint, EndpointConfig

        with self._lock:
            connection_index = self._connection_count
            self._connection_count += 1
        transcript = self._transcripts[min(connection_index, len(self._transcripts) - 1)]
        endpoint = EnergyEndpoint(EndpointConfig(min_rms=.0036)) if self._natural_eot else None
        pending = array.array('h')
        emitted = False
        await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
        async for message in socket:
            if isinstance(message, bytes):
                with self._lock:
                    self._audio_bytes += len(message)
                ended = False
                if endpoint is not None and not emitted:
                    samples = array.array('h')
                    samples.frombytes(message)
                    if sys.byteorder != 'little':
                        samples.byteswap()
                    pending.extend(samples)
                    while len(pending) >= endpoint.frame_samples:
                        frame = pending[:endpoint.frame_samples]
                        del pending[:endpoint.frame_samples]
                        result = endpoint.feed(value / 32768 for value in frame)
                        if result is not None:
                            ended = True
                            break
                if ended:
                    emitted = True
                    for sequence, event in ((1, 'EagerEndOfTurn'), (2, 'EndOfTurn')):
                        await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                            'turn_index': 0, 'event': event,
                            'transcript': self._eager_transcript if event == 'EagerEndOfTurn' and self._eager_transcript else transcript}))
                continue
            try:
                control = json.loads(message)
            except (TypeError, json.JSONDecodeError):
                return
            if control == {'type': 'ForceEndTurn'}:
                for sequence, event in ((1, 'EagerEndOfTurn'), (2, 'EndOfTurn')):
                    await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                        'turn_index': 0, 'event': event, 'transcript': transcript}))
                continue
            if control == {'type': 'CloseStream'}:
                return

    def metrics(self) -> dict[str, int]:
        with self._lock:
            return {'synthetic_pcm_bytes': self._audio_bytes,
                    'loopback_connections': self._connection_count}

    async def _close(self):
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            asyncio.run_coroutine_threadsafe(self._close(), self._loop).result(timeout=3.0)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=3.0)
            if self._thread.is_alive():
                raise RuntimeError('Local Flux fixture did not stop within its deadline')


def _fake_groq_response(request) -> io.BytesIO:
    messages = json.loads(request.payload.decode('utf-8'))['messages']
    user_messages = [item['content'] for item in messages if item['role'] == 'user']
    latest = user_messages[-1].casefold() if user_messages else ''
    prior = ' '.join(user_messages[:-1]).casefold()
    if ('what is my' in latest or 'what was my' in latest) and ('colour' in latest or 'color' in latest):
        if 'blue' in prior:
            text = "Your favourite colour is blue, just as you told me earlier. That is a lovely choice."
        else:
            text = "I haven't heard your favourite colour yet, friend. Would you like to tell me?"
    elif ('my favourite colour is blue' in latest or 'my favorite color is blue' in latest):
        text = "Blue is a beautiful colour, like a clear winter sky on Christmas morning."
    elif 'hello' in latest or 'how are you' in latest:
        text = "Hello, snow friend! I'm delighted you're here. How has your day been so far?"
    else:
        text = "That is a delightful thought, friend. I love sharing little bits of winter magic with you."
    events = [
        {'choices': [{'delta': {'content': text}}]},
        {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
         'usage': {'prompt_tokens': 48, 'completion_tokens': 20}},
    ]
    payload = b''.join(b'data: ' + json.dumps(item).encode('utf-8') + b'\n\n' for item in events)
    return io.BytesIO(payload + b'data: [DONE]\n\n')


def _fake_fish_wav(_request, cached_wav: bytes | None = None) -> bytes:
    if cached_wav is not None:
        return cached_wav
    out = io.BytesIO()
    with wave.open(out, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(44100)
        frames = bytearray()
        for index in range(4410):
            value = round(900 * math.sin(2 * math.pi * 440 * index / 44100))
            frames.extend(struct.pack('<h', value))
        audio.writeframes(bytes(frames))
    return out.getvalue()


class MockStreamingRuntime:
    """Owns every fixture, ephemeral budget, and controller callback in this run."""

    def __init__(self, project_root: Path, *, physical_audio: bool = False,
                 input_device: int | None = None, output_device: int | None = None,
                 gain: float = 1.0, playback=None, handsfree_mock: bool = False,
                 cloud_wake_mock: bool = False, wake_transcripts: tuple[str, ...] | None = None,
                 wake_eager_transcript: str | None = None,
                 inactivity_timeout_seconds: float = 30.0):
        cache_root = project_root / '.cache'
        cache_root.mkdir(parents=True, exist_ok=True)
        self._temporary = tempfile.TemporaryDirectory(prefix='olaf-mock-streaming-', dir=cache_root)
        self.fixture: LocalFluxFixture | None = None
        self.wake_fixture: LocalFluxFixture | None = None
        try:
            handsfree_mock = handsfree_mock or cloud_wake_mock
            self.fixture = LocalFluxFixture(HANDS_FREE_MOCK_TRANSCRIPTS if handsfree_mock else None,
                                            natural_eot=handsfree_mock)
            if cloud_wake_mock:
                self.wake_fixture = LocalFluxFixture(wake_transcripts or ('Hi Olaf',), natural_eot=True,
                                                     eager_transcript=wake_eager_transcript)
            self.handsfree_driver = (MockHandsFreeDriver(len(HANDS_FREE_MOCK_TRANSCRIPTS) + int(cloud_wake_mock),
                scripted=not physical_audio) if handsfree_mock else None)
            ledger = BudgetLedger(Path(self._temporary.name) / 'mock-ledger.sqlite')
            allowances = {
                'stt': ledger.authorize(scope='mock', provider='stt', requests=20,
                    input_units=300000, output_units=400000, confirmed=True),
                'llm': ledger.authorize(scope='mock', provider='llm', requests=40,
                    input_units=600000, output_units=5120, confirmed=True),
                'tts': ledger.authorize(scope='mock', provider='tts', requests=40,
                    input_units=20000, output_units=80000, confirmed=True),
            }
            self.ledger = ledger
            self.allowances = allowances
            wake_allowance = (ledger.authorize(scope='mock', provider='stt', requests=10,
                input_units=150000, output_units=300000, confirmed=True) if cloud_wake_mock else None)
            self.wake_allowance = wake_allowance

            def wake_stream_factory(turn_id: str, generation: int):
                config = FluxConfig(endpoint=self.wake_fixture.endpoint, mip_opt_out=True)
                budget = StreamBudget(ledger)
                capability = budget.reserve(wake_allowance, session=turn_id, generation=generation,
                    max_audio_ms=15000, max_bytes=480000, max_lifetime_ms=30000,
                    destination=config.websocket_url(), model=config.model)
                return make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
                    capability=capability, session=turn_id, generation=generation,
                    current_generation=lambda: self.controller._generation,
                    api_key='local-mock-only', config=config)
            cached_wav = _cached_sample_wav(project_root) if physical_audio else None

            if physical_audio:
                from santa.cloud_dashboard.physical_mock import PhysicalMockAudioTransport
                audio_transport = PhysicalMockAudioTransport(output_device=output_device, player=playback)
            else:
                audio_transport = FakeAudioTransport()

            def streaming_factory(controller_generation: int):
                def make_stream(turn_id: str, generation: int):
                    config = FluxConfig(endpoint=self.fixture.endpoint)
                    budget = StreamBudget(ledger)
                    capability = budget.reserve(allowances['stt'], session=turn_id,
                        generation=generation, max_audio_ms=15000, max_bytes=480000,
                        max_lifetime_ms=30000, destination=config.websocket_url(), model=config.model)
                    return make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
                        capability=capability, session=turn_id, generation=generation,
                        current_generation=lambda: generation, api_key='local-mock-only', config=config)

                llm_config = Config(api_key='local-mock-only', max_completion_tokens=128)
                budget = DurableMockBudget(ledger, allowances['llm'], allowances['tts'],
                    final_llm_bytes=12000, final_llm_tokens=128,
                    final_tts_chars=256, final_tts_bytes=1024)
                coordinator = SpeculationCoordinator(
                    llm=FakeLLMClient(), tts=FakeTTSStream(), audio=audio_transport, budget=budget,
                    validate_response=lambda text: (result.text if (result := validate_response(text)).accepted else None),
                    max_transcript_chars=512, max_response_chars=256,
                    groq_config=llm_config, groq_fake_transport=_fake_groq_response,
                    fish_fake_transport=lambda request: _fake_fish_wav(request, cached_wav), fish_streaming=False)
                return StreamingSessionBridge(coordinator, make_stream)

            capture_factory = (None if physical_audio else HandsFreeSyntheticMicrophone
                               if handsfree_mock else SyntheticMicrophone)
            self.controller = SessionController(capture_factory=capture_factory,
                mock_ledger=ledger, mock_allowances=allowances,
                streaming_factory=streaming_factory, physical_audio_mock=physical_audio,
                handsfree_driver=self.handsfree_driver,
                wake_stream_factory=wake_stream_factory if cloud_wake_mock else None,
                wake_budget_status=(lambda: ledger.status(wake_allowance)) if cloud_wake_mock else None,
                inactivity_timeout_seconds=inactivity_timeout_seconds)
            self.controller.configure({'input_device': input_device, 'output_device': output_device, 'gain': gain})
        except BaseException:
            if self.wake_fixture is not None:
                self.wake_fixture.close()
            if self.fixture is not None:
                self.fixture.close()
            self._temporary.cleanup()
            raise

    def shutdown(self):
        try:
            self.controller.shutdown()
        finally:
            if self.handsfree_driver is not None:
                self.handsfree_driver.close()
            self.close_fixtures()

    def shutdown_hooks(self):
        return (self.close_mock_resources,)

    def close_mock_resources(self):
        if self.handsfree_driver is not None:
            self.handsfree_driver.close()
        self.close_fixtures()

    def close_fixtures(self):
        if self.wake_fixture is not None:
            self.wake_fixture.close()
        if self.fixture is not None:
            self.fixture.close()
        self._temporary.cleanup()
