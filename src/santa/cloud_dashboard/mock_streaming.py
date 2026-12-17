"""Explicitly local synthetic runtime for the experimental dashboard engine."""
from __future__ import annotations

import array
import asyncio
import io
import json
import math
import struct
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
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.durable_budget import DurableMockBudget
from santa.speculation.fakes import FakeAudioTransport, FakeLLMClient, FakeTTSStream
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport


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


class LocalFluxFixture:
    """A loopback WebSocket fixture that returns one deterministic turn per stream."""

    transcript = 'Hello Olaf, how are you?'

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True,
                                        name='olaf-local-flux-fixture')
        self._ready = threading.Event()
        self._server = None
        self._closed = False
        self._lock = threading.Lock()
        self._audio_bytes = 0
        self._connection_count = 0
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
        with self._lock:
            self._connection_count += 1
        await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
        async for message in socket:
            if isinstance(message, bytes):
                with self._lock:
                    self._audio_bytes += len(message)
                continue
            try:
                control = json.loads(message)
            except (TypeError, json.JSONDecodeError):
                return
            if control == {'type': 'ForceEndTurn'}:
                for sequence, event in ((1, 'EagerEndOfTurn'), (2, 'EndOfTurn')):
                    await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
                        'turn_index': 0, 'event': event, 'transcript': self.transcript}))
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


def _fake_groq_response(_request) -> io.BytesIO:
    text = "Hello, snow friend! I'm having a wonderful day, especially with all this sparkle in the air."
    events = [
        {'choices': [{'delta': {'content': text}}]},
        {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
         'usage': {'prompt_tokens': 48, 'completion_tokens': 20}},
    ]
    payload = b''.join(b'data: ' + json.dumps(item).encode('utf-8') + b'\n\n' for item in events)
    return io.BytesIO(payload + b'data: [DONE]\n\n')


def _fake_fish_wav(_request) -> bytes:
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

    def __init__(self, project_root: Path):
        cache_root = project_root / '.cache'
        cache_root.mkdir(parents=True, exist_ok=True)
        self._temporary = tempfile.TemporaryDirectory(prefix='olaf-mock-streaming-', dir=cache_root)
        self.fixture: LocalFluxFixture | None = None
        try:
            self.fixture = LocalFluxFixture()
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

            def streaming_factory(_controller_generation: int):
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
                    llm=FakeLLMClient(), tts=FakeTTSStream(), audio=FakeAudioTransport(), budget=budget,
                    validate_response=lambda text: (result.text if (result := validate_response(text)).accepted else None),
                    max_transcript_chars=512, max_response_chars=256,
                    groq_config=llm_config, groq_fake_transport=_fake_groq_response,
                    fish_fake_transport=_fake_fish_wav, fish_streaming=False)
                return StreamingSessionBridge(coordinator, make_stream)

            self.controller = SessionController(capture_factory=SyntheticMicrophone,
                mock_ledger=ledger, mock_allowances=allowances,
                streaming_factory=streaming_factory)
        except BaseException:
            if self.fixture is not None:
                self.fixture.close()
            self._temporary.cleanup()
            raise

    def shutdown(self):
        try:
            self.controller.shutdown()
        finally:
            self.close_fixtures()

    def shutdown_hooks(self):
        return (self.close_fixtures,)

    def close_fixtures(self):
        if self.fixture is not None:
            self.fixture.close()
        self._temporary.cleanup()
