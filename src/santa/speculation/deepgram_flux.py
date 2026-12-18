"""Deepgram Flux v2 protocol adapter with bounded audio buffering."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlencode, urlsplit

from .contracts import CancellationToken, TranscriptEvent, TranscriptEventKind


FLUX_ENDPOINT = "wss://api.deepgram.com/v2/listen"
FLUX_MODEL_ENGLISH = "flux-general-en"
PCM_CHUNK_BYTES_16K_MONO_80MS = 2560


class FluxProtocolError(ValueError):
    """Malformed or unsupported protocol input; message is always sanitized."""


class PCMBufferFull(BufferError):
    """Backpressure signal: caller must pause rather than dropping frames."""


class FluxTransport(Protocol):
    """Transport boundary; tests use loopback and production uses an authorized socket."""

    async def connect(self, url: str, headers: Mapping[str, str]) -> None: ...

    async def send_binary(self, data: bytes) -> None: ...

    async def send_text(self, data: str) -> None: ...

    async def receive(self) -> str | bytes | Mapping[str, object] | None: ...

    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class FluxConfig:
    model: str = FLUX_MODEL_ENGLISH
    sample_rate: int = 16000
    encoding: str = "linear16"
    keyterms: tuple[str, ...] = ("Olaf",)
    eot_threshold: float | None = None
    eager_eot_threshold: float | None = None
    eot_timeout_ms: int | None = None
    mip_opt_out: bool = False
    endpoint: str = FLUX_ENDPOINT

    def __post_init__(self) -> None:
        if type(self.mip_opt_out) is not bool:
            raise ValueError('mip_opt_out must be a boolean')
        parsed_endpoint = urlsplit(self.endpoint)
        endpoint_ok = (parsed_endpoint.scheme == "wss" and parsed_endpoint.hostname == "api.deepgram.com"
                       and parsed_endpoint.path == "/v2/listen" and parsed_endpoint.port is None
                       and not parsed_endpoint.query and not parsed_endpoint.fragment)
        try:
            loopback_host = (parsed_endpoint.hostname is not None
                             and ipaddress.ip_address(parsed_endpoint.hostname).is_loopback)
        except ValueError:
            loopback_host = False
        loopback_ok = (parsed_endpoint.scheme in {"ws", "wss"} and loopback_host
                       and parsed_endpoint.port is not None and parsed_endpoint.path == "/v2/listen"
                       and not parsed_endpoint.query and not parsed_endpoint.fragment)
        if not (endpoint_ok or loopback_ok):
            raise ValueError("Flux endpoint must be Deepgram WSS or literal loopback")
        if self.model not in {"flux-general-en", "flux-general-multi"}:
            raise ValueError("unsupported Flux model")
        if self.encoding != "linear16" or self.sample_rate not in {8000, 16000, 24000, 44100, 48000}:
            raise ValueError("Flux raw audio requires supported linear16 sample rate")
        if self.model == FLUX_MODEL_ENGLISH and self.sample_rate != 16000:
            # Santa's prototype deliberately fixes the tested audio format.
            raise ValueError("English Flux prototype uses 16 kHz PCM")
        if any(not term or "\n" in term or "\r" in term for term in self.keyterms):
            raise ValueError("keyterms must be non-empty single-line terms")
        if self.eot_threshold is not None and not 0.5 <= self.eot_threshold <= 1:
            raise ValueError("eot_threshold must be in [0.5, 1.0]")
        if self.eager_eot_threshold is not None and not 0.3 <= self.eager_eot_threshold <= 0.9:
            raise ValueError("eager_eot_threshold must be in [0.3, 0.9]")
        if (self.eager_eot_threshold is not None and self.eot_threshold is not None
                and self.eager_eot_threshold > self.eot_threshold):
            raise ValueError("eager threshold cannot exceed end-of-turn threshold")
        if self.eot_timeout_ms is not None and not 500 <= self.eot_timeout_ms <= 60000:
            raise ValueError("eot_timeout_ms must be in [500, 60000]")

    def websocket_url(self) -> str:
        """Build documented URL without secrets or a network operation."""
        params: list[tuple[str, str]] = [
            ("model", self.model), ("encoding", self.encoding),
            ("sample_rate", str(self.sample_rate)),
        ]
        params.extend(("keyterm", term) for term in self.keyterms)
        if self.mip_opt_out:
            params.append(("mip_opt_out", "true"))
        for name in ("eot_threshold", "eager_eot_threshold", "eot_timeout_ms"):
            value = getattr(self, name)
            if value is not None:
                params.append((name, str(value)))
        return f"{self.endpoint}?{urlencode(params)}"


class PCMFrameBuffer:
    """Bounded FIFO for raw mono PCM16 bytes; overflow rejects, never drops."""

    def __init__(self, max_bytes: int = 64 * 1024,
                 chunk_bytes: int = PCM_CHUNK_BYTES_16K_MONO_80MS) -> None:
        if max_bytes < 2 or chunk_bytes < 2 or max_bytes % 2 or chunk_bytes % 2:
            raise ValueError("PCM limits must be positive even byte counts")
        self.max_bytes = max_bytes
        self.chunk_bytes = chunk_bytes
        self._data = bytearray()
        self.peak_bytes = 0

    @property
    def buffered_bytes(self) -> int:
        return len(self._data)

    def append(self, frame: bytes) -> None:
        if not frame or len(frame) % 2:
            raise FluxProtocolError("pcm16_frame_must_be_nonempty_and_aligned")
        if len(self._data) + len(frame) > self.max_bytes:
            raise PCMBufferFull("pcm_backpressure_buffer_full")
        self._data.extend(frame)
        self.peak_bytes = max(self.peak_bytes, len(self._data))

    def pop_ready(self) -> tuple[bytes, ...]:
        chunks: list[bytes] = []
        while len(self._data) >= self.chunk_bytes:
            chunks.append(bytes(self._data[:self.chunk_bytes]))
            del self._data[:self.chunk_bytes]
        return tuple(chunks)

    def drain(self) -> bytes:
        data = bytes(self._data)
        self._data.clear()
        return data

    def clear(self) -> None:
        self._data.clear()


@dataclass(slots=True)
class DeepgramFluxAdapter:
    """Maps documented Flux v2 messages to the shared transcript contract."""

    transport: FluxTransport
    turn_id: str
    generation: int
    api_key: str = field(repr=False)
    config: FluxConfig = field(default_factory=FluxConfig)
    max_pcm_buffer_bytes: int = 64 * 1024
    _sequence: int = 0
    _last_provider_sequence: int = -1
    _last_transcript: str = ""
    _latest_turn_index: int = -1
    _connected: bool = False
    _closed: bool = False
    _transport_closed: bool = False
    _turn_finalized: bool = False
    _pcm: PCMFrameBuffer = field(init=False, repr=False)
    _send_tasks: set[asyncio.Task[object]] = field(default_factory=set, repr=False)
    _receive_tasks: set[asyncio.Task[object]] = field(default_factory=set, repr=False)
    _send_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    diagnostics: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (not self.turn_id or self.generation < 0 or not self.api_key
                or "\r" in self.api_key or "\n" in self.api_key):
            raise ValueError("invalid Flux adapter identity or key format")
        self._pcm = PCMFrameBuffer(max_bytes=self.max_pcm_buffer_bytes)

    @property
    def peak_pcm_buffer_bytes(self) -> int:
        return self._pcm.peak_bytes

    async def open(self, token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if self._connected or self._closed:
            raise RuntimeError("Flux adapter is already opened or closed")
        try:
            await self.transport.connect(
                self.config.websocket_url(),
                {"Authorization": f"Token {self.api_key}"},
            )
        except asyncio.CancelledError:
            self._closed = True
            await self._release_transport()
            raise
        except Exception:
            self._closed = True
            await self._release_transport()
            raise RuntimeError("Flux transport connection failed") from None
        try:
            token.raise_if_cancelled()
        except asyncio.CancelledError:
            self._closed = True
            await self._release_transport()
            raise
        self._connected = True

    async def send_audio(self, pcm_frame: bytes, token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if not self._connected or self._closed or self._turn_finalized:
            raise RuntimeError("Flux adapter is not connected")
        task = asyncio.current_task()
        if task is not None:
            self._send_tasks.add(task)
        try:
            async with self._send_lock:
                if self._closed:
                    raise asyncio.CancelledError("Flux stream closed")
                self._pcm.append(pcm_frame)
                for chunk in self._pcm.pop_ready():
                    token.raise_if_cancelled()
                    # Awaited transport writes provide backpressure. There is no lossy
                    # callback queue; a full local bound raises PCMBufferFull.
                    await self.transport.send_binary(chunk)
        finally:
            if task is not None:
                self._send_tasks.discard(task)

    async def end_audio(self, token: CancellationToken) -> None:
        token.raise_if_cancelled()
        if not self._connected or self._closed or self._turn_finalized:
            raise RuntimeError("Flux adapter is not connected")
        task = asyncio.current_task()
        if task is not None:
            self._send_tasks.add(task)
        try:
            async with self._send_lock:
                token.raise_if_cancelled()
                remainder = self._pcm.drain()
                if remainder:
                    await self.transport.send_binary(remainder)
                token.raise_if_cancelled()
                await self.transport.send_text(json.dumps({"type": "ForceEndTurn"}))
        finally:
            if task is not None:
                self._send_tasks.discard(task)

    async def events(self) -> AsyncIterator[TranscriptEvent]:
        if self._turn_finalized:
            return
        if not self._connected or self._closed:
            raise RuntimeError("Flux adapter is not connected")
        while not self._closed:
            task = asyncio.current_task()
            if task is not None:
                self._receive_tasks.add(task)
            try:
                raw = await self.transport.receive()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._closed = True
                self.diagnostics["transport_error"] = self.diagnostics.get("transport_error", 0) + 1
                await self._release_transport()
                yield self._event(TranscriptEventKind.ERROR, error_code="transport_error")
                return
            finally:
                if task is not None:
                    self._receive_tasks.discard(task)
            if raw is None:
                self.diagnostics['last_event_received_perf_counter_ns'] = time.perf_counter_ns()
                self._closed = True
                await self._release_transport()
                yield self._event(TranscriptEventKind.CLOSED)
                return
            try:
                self.diagnostics['last_event_received_perf_counter_ns'] = time.perf_counter_ns()
                message = _decode_message(raw)
                mapped = self._map_message(message)
            except FluxProtocolError as exc:
                self.diagnostics["malformed"] = self.diagnostics.get("malformed", 0) + 1
                self._closed = True
                await self._release_transport()
                yield self._event(TranscriptEventKind.ERROR, error_code=_safe_code(str(exc)))
                return
            if mapped is None:
                continue
            if mapped.kind is TranscriptEventKind.ERROR:
                self._closed = True
                await self._release_transport()
            if mapped.kind is TranscriptEventKind.END_OF_TURN:
                self._turn_finalized = True
            yield mapped
            if mapped.kind in {TranscriptEventKind.ERROR, TranscriptEventKind.END_OF_TURN}:
                return

    def _map_message(self, message: Mapping[str, object]) -> TranscriptEvent | None:
        message_type = message.get("type")
        if message_type == "Connected":
            if not self._accept_sequence(message):
                return None
            return self._event(TranscriptEventKind.CONNECTED)
        if message_type == "Warning":
            if not self._accept_sequence(message):
                return None
            self.diagnostics["warnings"] = self.diagnostics.get("warnings", 0) + 1
            # Warning is not a transcript event; its text is deliberately not
            # forwarded into conversation state.
            return None
        if message_type == "Error":
            if not self._accept_sequence(message):
                return None
            return self._event(TranscriptEventKind.ERROR,
                               error_code=_safe_code(message.get("code")))
        if message_type != "TurnInfo":
            raise FluxProtocolError("unknown_provider_event")

        if not self._accept_sequence(message):
            return None
        turn_index = message.get("turn_index")
        if isinstance(turn_index, int) and not isinstance(turn_index, bool):
            if turn_index < self._latest_turn_index:
                self.diagnostics["stale"] = self.diagnostics.get("stale", 0) + 1
                return None
            self._latest_turn_index = turn_index
        event_name = message.get("event")
        transcript = message.get("transcript", "")
        if not isinstance(transcript, str):
            raise FluxProtocolError("malformed_transcript")
        confidence = message.get("end_of_turn_confidence")
        if confidence is not None and (not isinstance(confidence, (int, float))
                                       or isinstance(confidence, bool)):
            raise FluxProtocolError("malformed_confidence")
        if event_name == "StartOfTurn":
            if not transcript.strip():
                # Docs state StartOfTurn carries transcript; empty fixtures
                # are malformed rather than interpreted as speech.
                raise FluxProtocolError("empty_start_of_turn_transcript")
            self._last_transcript = transcript
            return self._event(TranscriptEventKind.SPEECH_STARTED, text=transcript,
                               confidence=_optional_confidence(confidence))
        if event_name == "Update":
            if not transcript.strip():
                return None
            changed = transcript != self._last_transcript
            kind = (TranscriptEventKind.INTERIM if not self._last_transcript or
                    transcript.startswith(self._last_transcript)
                    else TranscriptEventKind.REVISION)
            self._last_transcript = transcript
            if not changed:
                self.diagnostics["duplicates"] = self.diagnostics.get("duplicates", 0) + 1
                return None
            return self._event(kind, text=transcript)
        if event_name == "EagerEndOfTurn":
            if not transcript.strip():
                raise FluxProtocolError("empty_eager_transcript")
            self._last_transcript = transcript
            return self._event(TranscriptEventKind.EAGER_END_OF_TURN, text=transcript,
                               confidence=_optional_confidence(confidence))
        if event_name == "TurnResumed":
            return self._event(TranscriptEventKind.TURN_RESUMED,
                               text=transcript if transcript else None)
        if event_name == "EndOfTurn":
            if not transcript.strip():
                raise FluxProtocolError("empty_final_transcript")
            self._last_transcript = transcript
            return self._event(TranscriptEventKind.END_OF_TURN, text=transcript,
                               confidence=_optional_confidence(confidence))
        self.diagnostics["unknown_event"] = self.diagnostics.get("unknown_event", 0) + 1
        raise FluxProtocolError("unknown_turn_event")

    def _accept_sequence(self, message: Mapping[str, object]) -> bool:
        value = message.get("sequence_id")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise FluxProtocolError("malformed_sequence_id")
        if value <= self._last_provider_sequence:
            self.diagnostics["duplicates"] = self.diagnostics.get("duplicates", 0) + 1
            return False
        self._last_provider_sequence = value
        return True

    def _event(self, kind: TranscriptEventKind, *, text: str | None = None,
               confidence: float | None = None,
               error_code: str | None = None) -> TranscriptEvent:
        sequence = self._sequence
        self._sequence += 1
        return TranscriptEvent(
            turn_id=self.turn_id, generation=self.generation, sequence=sequence,
            kind=kind, text=text, confidence=confidence, error_code=error_code,
        )

    async def close(self) -> None:
        if self._transport_closed:
            return
        try:
            if self._connected and not self._closed:
                async with self._send_lock:
                    remainder = self._pcm.drain()
                    if remainder:
                        await self.transport.send_binary(remainder)
                    await self.transport.send_text(json.dumps({"type": "CloseStream"}))
        finally:
            self._pcm.clear()
            self._closed = True
            self._connected = False
            await self._release_transport()

    async def cancel(self) -> None:
        """Cancel locally, clear unsent audio and close fake transport promptly."""
        self._pcm.clear()
        self._closed = True
        self._connected = False
        current = asyncio.current_task()
        pending = [task for task in (*self._send_tasks, *self._receive_tasks)
                   if task is not current and not task.done()]
        for task in pending:
            task.cancel()
        try:
            await self._release_transport()
        finally:
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def _release_transport(self) -> None:
        if not self._transport_closed:
            self._transport_closed = True
            await self.transport.close()


def _decode_message(raw: str | bytes | Mapping[str, object]) -> Mapping[str, object]:
    if isinstance(raw, Mapping):
        message = raw
    else:
        try:
            decoded = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            message = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            raise FluxProtocolError("malformed_json_message") from None
    if not isinstance(message, Mapping):
        raise FluxProtocolError("malformed_message_object")
    return message


def _safe_code(value: object) -> str:
    if not isinstance(value, str):
        return "provider_error"
    normalized = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return (normalized[:64] or "provider_error")


def _optional_confidence(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise FluxProtocolError("malformed_confidence")
    number = float(value)
    if not 0 <= number <= 1:
        raise FluxProtocolError("malformed_confidence")
    return number
