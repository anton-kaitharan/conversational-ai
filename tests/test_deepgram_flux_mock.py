"""Loopback-free tests for the isolated Flux protocol adapter."""

from __future__ import annotations

import asyncio
import json

import pytest

from santa.speculation.contracts import (
    CancellationToken, TranscriptEventKind as Kind,
)
from santa.speculation.deepgram_flux import (
    DeepgramFluxAdapter, FluxConfig, FluxProtocolError, PCMBufferFull,
)
from santa.speculation.coordinator import SpeculationCoordinator
from santa.speculation.fakes import (
    FakeAudioTransport, FakeBudgetAdapter, FakeLLMClient, FakeTTSStream,
)


class FakeWebSocket:
    def __init__(self, inbound=()):
        self.inbound = asyncio.Queue()
        for event in inbound:
            self.inbound.put_nowait(event)
        self.connected = False
        self.closed = False
        self.url = None
        self.headers = None
        self.binary = []
        self.text = []
        self.send_gate = None
        self.receive_gate = None

    async def connect(self, url, headers):
        self.connected, self.url, self.headers = True, url, dict(headers)

    async def send_binary(self, data):
        if self.send_gate:
            await self.send_gate.wait()
        if self.closed:
            raise asyncio.CancelledError("fake socket closed")
        self.binary.append(bytes(data))

    async def send_text(self, data):
        self.text.append(data)

    async def receive(self):
        if self.receive_gate:
            await self.receive_gate.wait()
        if self.inbound.empty():
            return None
        return await self.inbound.get()

    async def close(self):
        self.closed = True
        self.connected = False


def fixture(kind, sequence, **values):
    return {"type": "TurnInfo", "sequence_id": sequence,
            "turn_index": 0, "event": kind, **values}


def make_adapter(events=(), **kwargs):
    socket = FakeWebSocket(events)
    adapter = DeepgramFluxAdapter(socket, "test-turn", 7, "synthetic-key", **kwargs)
    return adapter, socket


def run(coro):
    return asyncio.run(coro)


def test_flux_configuration_matches_documented_endpoint_auth_model_and_keyterms():
    async def scenario():
        adapter, socket = make_adapter(config=FluxConfig(
            keyterms=("Olaf", "Santa Claus"), eager_eot_threshold=.5,
            eot_threshold=.7, eot_timeout_ms=5000,
        ))
        await adapter.open(CancellationToken())
        assert socket.url.startswith("wss://api.deepgram.com/v2/listen?")
        assert "model=flux-general-en" in socket.url
        assert "encoding=linear16" in socket.url and "sample_rate=16000" in socket.url
        assert "keyterm=Olaf" in socket.url and "keyterm=Santa+Claus" in socket.url
        assert socket.headers == {"Authorization": "Token synthetic-key"}
        await adapter.close()
    run(scenario())


def test_turn_info_fixtures_map_to_normalized_contract_without_fake_stability():
    async def scenario():
        stream = [
            {"type": "Connected", "sequence_id": 0, "request_id": "opaque"},
            fixture("StartOfTurn", 1, transcript="Hello"),
            fixture("Update", 2, transcript="Hello Olaf"),
            fixture("Update", 3, transcript="Hello Olive"),
            fixture("EagerEndOfTurn", 4, transcript="Hello Olive",
                    end_of_turn_confidence=.58),
            fixture("TurnResumed", 5, transcript="Hello Olive, how are"),
            fixture("EndOfTurn", 6, transcript="Hello Olive, how are you?",
                    end_of_turn_confidence=.91, trigger="model"),
        ]
        adapter, socket = make_adapter(stream)
        await adapter.open(CancellationToken())
        items = [item async for item in adapter.events()]
        assert [i.kind for i in items] == [
            Kind.CONNECTED, Kind.SPEECH_STARTED, Kind.INTERIM, Kind.REVISION,
            Kind.EAGER_END_OF_TURN, Kind.TURN_RESUMED, Kind.END_OF_TURN,
        ]
        assert items[2].text == "Hello Olaf"
        assert items[2].stability is None and items[2].confidence is None
        assert items[4].confidence == .58
        assert items[-1].text == "Hello Olive, how are you?"
        assert not any(hasattr(item, "provider_request_id") for item in items)
        assert not socket.closed
        assert [item async for item in adapter.events()] == []
        with pytest.raises(RuntimeError, match="not connected"):
            await adapter.send_audio(b"\x00\x00", CancellationToken())
    run(scenario())


def test_duplicate_sequences_and_duplicate_transcripts_are_ignored():
    async def scenario():
        events = [
            {"type": "Connected", "sequence_id": 1},
            {"type": "Connected", "sequence_id": 1},
            fixture("Update", 2, transcript="Olaf"),
            fixture("Update", 3, transcript="Olaf"),
            fixture("EndOfTurn", 4, transcript="Olaf"),
        ]
        adapter, _ = make_adapter(events)
        await adapter.open(CancellationToken())
        mapped = [event async for event in adapter.events()]
        assert [e.kind for e in mapped] == [Kind.CONNECTED, Kind.INTERIM, Kind.END_OF_TURN]
        assert adapter.diagnostics["duplicates"] == 2
    run(scenario())


@pytest.mark.parametrize("raw,code", [
    ("not-json", "malformed_json_message"),
    ("[]", "malformed_message_object"),
    (json.dumps({"type": "TurnInfo", "sequence_id": 1, "event": "Update",
                 "transcript": 5}), "malformed_transcript"),
    (json.dumps({"type": "TurnInfo", "sequence_id": 1, "event": "Mystery",
                 "transcript": "secret"}), "unknown_turn_event"),
    (json.dumps({"type": "Unrecognized", "sequence_id": 1}), "unknown_provider_event"),
])
def test_malformed_and_unknown_provider_events_are_sanitized(raw, code):
    async def scenario():
        adapter, _ = make_adapter([raw])
        await adapter.open(CancellationToken())
        mapped = [event async for event in adapter.events()]
        assert len(mapped) == 1 and mapped[0].kind is Kind.ERROR
        assert mapped[0].error_code == code
        assert "secret" not in repr(mapped)
        assert adapter._transport_closed
    run(scenario())


def test_provider_fatal_error_and_unexpected_close_end_stream():
    async def scenario():
        adapter, _ = make_adapter([{
            "type": "Error", "sequence_id": 1, "code": "INTERNAL_SERVER_ERROR",
            "description": "must not enter diagnostics",
        }])
        await adapter.open(CancellationToken())
        result = [event async for event in adapter.events()]
        assert result[0].kind is Kind.ERROR
        assert result[0].error_code == "internal_server_error"
        assert "description" not in repr(result)

        closed, _ = make_adapter([])
        await closed.open(CancellationToken())
        result = [event async for event in closed.events()]
        assert result[0].kind is Kind.CLOSED
        assert closed._transport_closed
    run(scenario())


def test_documented_flux_eager_then_matching_eot_commits_exactly_one_turn():
    async def scenario():
        events = [
            {"type": "Connected", "sequence_id": 0},
            fixture("Update", 1, transcript="Hello Olaf"),
            fixture("EagerEndOfTurn", 2, transcript="Hello Olaf",
                    end_of_turn_confidence=.6),
            fixture("EndOfTurn", 3, transcript="Hello Olaf",
                    end_of_turn_confidence=.9, trigger="model"),
        ]
        llm = FakeLLMClient(response="A warm reply.")
        tts = FakeTTSStream()
        audio = FakeAudioTransport()
        coordinator = SpeculationCoordinator(
            llm=llm, tts=tts, audio=audio, budget=FakeBudgetAdapter(),
            validate_response=lambda text: text.strip(),
        )
        turn, generation = await coordinator.begin_turn()
        socket = FakeWebSocket(events)
        adapter = DeepgramFluxAdapter(socket, turn, generation, "synthetic-key")
        await adapter.open(CancellationToken())
        async for provider_event in adapter.events():
            await coordinator.handle_event(provider_event)
            if provider_event.kind is Kind.EAGER_END_OF_TURN:
                assert await coordinator.wait_for_draft()
        assert len(llm.calls) == 1 and len(tts.calls) == 1
        assert len(audio.handoffs) == 1 and len(coordinator.history) == 1
        assert coordinator.history[0].user_text == "Hello Olaf"
        await adapter.close()
    run(scenario())


def test_stale_turn_index_is_ignored_after_current_provider_turn():
    async def scenario():
        adapter, _ = make_adapter([
            fixture("Update", 1, transcript="current", turn_index=2),
            fixture("Update", 2, transcript="stale", turn_index=1),
            fixture("EndOfTurn", 3, transcript="current", turn_index=2),
        ])
        await adapter.open(CancellationToken())
        result = [event async for event in adapter.events()]
        assert [e.text for e in result] == ["current", "current"]
        assert adapter.diagnostics["stale"] == 1
    run(scenario())


def test_raw_pcm_is_fifo_chunked_aligned_bounded_and_closed_cleanly():
    async def scenario():
        adapter, socket = make_adapter(max_pcm_buffer_bytes=4096)
        await adapter.open(CancellationToken())
        for _ in range(4):
            await adapter.send_audio(b"\x01\x00" * 320, CancellationToken())
        assert socket.binary == [b"\x01\x00" * 1280]
        assert adapter.peak_pcm_buffer_bytes == 2560
        await adapter.send_audio(b"\x02\x00" * 100, CancellationToken())
        await adapter.end_audio(CancellationToken())
        assert socket.binary[-1] == b"\x02\x00" * 100
        assert json.loads(socket.text[-1]) == {"type": "ForceEndTurn"}
        await adapter.close()
        assert json.loads(socket.text[-1]) == {"type": "CloseStream"}
        assert socket.closed
    run(scenario())


def test_pcm_rejects_odd_byte_frames_and_backpressure_without_dropping():
    async def scenario():
        adapter, socket = make_adapter(max_pcm_buffer_bytes=1280)
        await adapter.open(CancellationToken())
        with pytest.raises(FluxProtocolError):
            await adapter.send_audio(b"\x00", CancellationToken())
        await adapter.send_audio(b"\x00\x00" * 640, CancellationToken())
        with pytest.raises(PCMBufferFull):
            await adapter.send_audio(b"\x00\x00" * 1, CancellationToken())
        assert not socket.binary
        await adapter.cancel()
        assert adapter._pcm.buffered_bytes == 0 and socket.closed
    run(scenario())


def test_cancel_during_blocked_audio_send_closes_transport_and_prevents_later_frames():
    async def scenario():
        adapter, socket = make_adapter(max_pcm_buffer_bytes=4096)
        await adapter.open(CancellationToken())
        socket.send_gate = asyncio.Event()
        send = asyncio.create_task(adapter.send_audio(b"\x01\x00" * 1280,
                                                       CancellationToken()))
        await asyncio.sleep(0)
        await adapter.cancel()
        socket.send_gate.set()
        await asyncio.gather(send, return_exceptions=True)
        assert socket.closed and not socket.binary
        assert adapter._pcm.buffered_bytes == 0
    run(scenario())


def test_cancel_during_blocked_event_read_releases_receive_task_and_transport():
    async def scenario():
        adapter, socket = make_adapter()
        await adapter.open(CancellationToken())
        socket.receive_gate = asyncio.Event()
        receiver = asyncio.create_task(_consume_events(adapter))
        await asyncio.sleep(0)
        await adapter.cancel()
        result = await asyncio.gather(receiver, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError)
        assert socket.closed and not adapter._receive_tasks
    run(scenario())


async def _consume_events(adapter):
    return [event async for event in adapter.events()]


def test_disconnect_during_speculation_cancels_draft_without_fallback_or_history():
    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLMClient(response="private reply", gate=gate)
        audio = FakeAudioTransport()
        coordinator = SpeculationCoordinator(
            llm=llm, tts=FakeTTSStream(), audio=audio,
            budget=FakeBudgetAdapter(), validate_response=lambda text: text,
        )
        turn, generation = await coordinator.begin_turn()
        from santa.speculation.contracts import TranscriptEvent
        await coordinator.handle_event(TranscriptEvent(
            turn, generation, 1, Kind.EAGER_END_OF_TURN, "synthetic question"))
        await asyncio.wait_for(llm.started.wait(), .5)
        await coordinator.handle_event(TranscriptEvent(
            turn, generation, 2, Kind.CLOSED))
        gate.set()
        await asyncio.sleep(0)
        assert coordinator.state.status.value == "failed"
        assert coordinator.state.reason_code == "stream_closed"
        assert not audio.handoffs and coordinator.history == ()
    run(scenario())


def test_turn_resumed_before_eot_discards_draft_then_final_uses_single_fallback():
    async def scenario():
        from santa.speculation.contracts import TranscriptEvent
        llm = FakeLLMClient(response="safe reply")
        audio = FakeAudioTransport()
        c = SpeculationCoordinator(llm=llm, tts=FakeTTSStream(), audio=audio,
                                   budget=FakeBudgetAdapter(),
                                   validate_response=lambda text: text)
        turn, generation = await c.begin_turn()
        await c.handle_event(TranscriptEvent(turn, generation, 1,
                                             Kind.EAGER_END_OF_TURN, "draft"))
        await c.handle_event(TranscriptEvent(turn, generation, 2, Kind.TURN_RESUMED))
        await c.handle_event(TranscriptEvent(turn, generation, 3,
                                             Kind.END_OF_TURN, "final full question"))
        # Resume won before the scheduled draft began submitting, so only the
        # separately identified final fallback reaches the fake provider.
        assert len(llm.calls) == 1
        assert llm.calls[0][1] == "final full question"
        assert len(audio.handoffs) == 1 and len(c.history) == 1
    run(scenario())

