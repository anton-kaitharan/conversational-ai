"""Experimental bounded PCM streaming with isolated network ownership."""

from __future__ import annotations

import json
import array
import multiprocessing
import queue
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from santa.tts.fish_audio import ENDPOINT, MODEL_ID, VOICE_ID, FishAudioClient, _open
from santa.stt.process_memory import sample_combined_mib

RATE = 44100
FRAME_BYTES = 2
CHUNK_BYTES = 4096
MAX_BYTES = 16 * 1024 * 1024


def _fetch(events, key: str, voice: str, text: str, endpoint: str, binding=None) -> None:
    """Child emits bounded raw chunks; no exception or credential text leaves it."""
    try:
        from santa.cloud_dashboard.network_guard import require_loopback
        require_loopback(endpoint)
        if binding is not None:
            from pathlib import Path
            from santa.cloud_dashboard.budget import BudgetLedger
            from santa.cloud_dashboard.live_budget import fish_binding
            ledger_path, capability, timeout = binding
            BudgetLedger(Path(ledger_path), timeout_seconds=timeout).claim_bound(
                capability, provider='tts', payload=fish_binding(text, voice, MODEL_ID, streaming=True, endpoint=endpoint))
        body = json.dumps({"text": text, "reference_id": voice, "format": "pcm", "sample_rate": RATE}).encode()
        req = urllib.request.Request(endpoint, data=body, method="POST", headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json", "model": MODEL_ID,
        })
        with _open(req, timeout=30) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if "json" in content_type or content_type.startswith("text/"):
                raise ValueError("Unexpected response type")
            total = 0
            reader = getattr(response, "read1", response.read)
            while True:
                chunk = reader(CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    raise ValueError("Audio limit exceeded")
                events.put(("audio", (time.monotonic(), chunk)))
            if getattr(response, "length", None) not in (None, 0):
                raise ValueError("Incomplete response")
        events.put(("done", time.monotonic()))
    except BaseException:
        try:
            events.put(("error", b""), timeout=0.2)
        except BaseException:
            pass


@dataclass(frozen=True)
class StreamResult:
    handoff: float
    first_audio_seconds: float
    first_playable_seconds: float
    buffering_seconds: float
    stream_total_seconds: float
    duration_seconds: float
    underruns: int
    peak_buffer_bytes: int
    download_complete_seconds: float
    handoff_before_download_complete: bool
    sampled_peak_queue_chunks: int | None
    peak_amplitude: float
    clipping_percent: float


class StreamingFish:
    """One process, bounded queue, and one playback stream per request."""

    is_streaming = True

    def __init__(self, key: str, voice: str, model: str, limits, *, device: int | None = None,
                 endpoint: str = ENDPOINT, output_factory: Callable | None = None,
                 buffer_ms: int = 200, timeout: float = 125) -> None:
        FishAudioClient(key, voice_id=voice, model_id=model)
        parsed = urlsplit(endpoint)
        if endpoint != ENDPOINT and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1", "localhost")):
            raise ValueError("Only the Fish endpoint and loopback test endpoints are allowed")
        if sys.byteorder != "little" or not 40 <= buffer_ms <= 500 or not 1 <= timeout <= 180:
            raise ValueError("Unsupported PCM platform or streaming bounds")
        self._key, self._voice, self._limits, self._device = key, voice, limits, device
        self._endpoint, self._output_factory, self._timeout = endpoint, output_factory, timeout
        self._buffer_bytes = RATE * FRAME_BYTES * buffer_ms // 1000
        self._ctx = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._stream = self._process = None
        self._previous = None
        self.peak_combined_mib = None

    def cancel_active(self) -> None:
        with self._stream_lock:
            stream = self._stream
        if stream is not None:
            try: stream.abort()
            except Exception: pass
        process = self._process
        if process is not None:
            try:
                if process.pid is not None and process.is_alive(): process.terminate()
            except (OSError, ValueError, AssertionError):
                pass

    def synthesize_and_play(self, text: str, *, cancel: threading.Event,
                            on_start: Callable[[], bool], current: Callable[[], bool]) -> StreamResult:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Streaming provider already active")
        events = process = stream = None
        started = time.monotonic()
        first = playable = handoff = None
        data = bytearray()
        carry = b""
        total = peak = underruns = 0
        sample_peak = clipped = sample_count = 0
        queue_peak = None
        downloaded = None
        next_memory_sample = 0.0
        prefix = b""
        try:
            if self._previous is not None:
                if self._previous.is_alive():
                    raise RuntimeError("Previous stream worker still active")
                self._previous.close()
                self._previous = None
            if cancel.is_set() or not current():
                raise RuntimeError("Streaming request cancelled")
            reserve_fish = getattr(self._limits, 'reserve_fish', None)
            if callable(reserve_fish):
                capability = reserve_fish(text, self._voice, MODEL_ID, streaming=True, endpoint=self._endpoint)
                binding = (str(self._limits.ledger.path), capability, self._limits.ledger.timeout_seconds)
            else:
                self._limits.reserve_tts(text)
                binding = None
            events = self._ctx.Queue(maxsize=8)
            process = self._ctx.Process(target=_fetch, args=(events, self._key, self._voice, text, self._endpoint, binding))
            process.daemon = True
            self._previous = self._process = process
            process.start()
            self.peak_combined_mib = None
            done = False
            while True:
                if time.monotonic() >= next_memory_sample:
                    memory = sample_combined_mib(process.pid)
                    if memory is not None:
                        self.peak_combined_mib = max(self.peak_combined_mib or 0, memory)
                    next_memory_sample = time.monotonic() + 0.2
                if cancel.is_set() or not current():
                    raise RuntimeError("Streaming request cancelled")
                if time.monotonic() - started > self._timeout:
                    raise RuntimeError("Streaming request timed out")
                try:
                    kind, chunk = events.get(timeout=0.05)
                except queue.Empty:
                    if not process.is_alive():
                        raise RuntimeError("Streaming worker stopped unexpectedly")
                    continue
                try:
                    occupancy = min(8, events.qsize() + 1)
                    queue_peak = max(queue_peak or 0, occupancy)
                except (NotImplementedError, OSError):
                    pass
                if kind == "error":
                    raise RuntimeError("Streaming request failed")
                if kind == "done":
                    done = True
                    downloaded = chunk
                    if carry:
                        raise RuntimeError("Incomplete PCM frame")
                elif kind == "audio":
                    received_at, chunk = chunk
                    if len(prefix) < 4:
                        prefix = (prefix + chunk)[:4]
                        if prefix == b"RIFF":
                            raise RuntimeError("Unexpected WAV instead of PCM")
                    if first is None:
                        first = received_at
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise RuntimeError("Audio limit exceeded")
                    merged = carry + chunk
                    aligned = len(merged) - len(merged) % FRAME_BYTES
                    data.extend(merged[:aligned])
                    pcm = array.array("h")
                    pcm.frombytes(merged[:aligned])
                    if pcm:
                        sample_peak = max(sample_peak, max(abs(value) for value in pcm))
                        clipped += sum(abs(value) >= 32735 for value in pcm)
                        sample_count += len(pcm)
                    carry = merged[aligned:]
                    peak = max(peak, len(data))
                else:
                    raise RuntimeError("Invalid streaming event")
                if stream is None and data and (len(data) >= self._buffer_bytes or done):
                    playable = time.monotonic()
                    if not on_start() or cancel.is_set() or not current():
                        raise RuntimeError("Streaming request cancelled")
                    if self._output_factory is None:
                        import sounddevice as sd
                        stream = sd.RawOutputStream(device=self._device, samplerate=RATE, channels=1, dtype="int16")
                    else:
                        stream = self._output_factory()
                    with self._stream_lock:
                        self._stream = stream
                    stream.start()
                if stream is not None and data:
                    if cancel.is_set() or not current():
                        raise RuntimeError("Streaming request cancelled")
                    underruns += int(bool(stream.write(bytes(data))))
                    data.clear()
                    if handoff is None:
                        handoff = time.monotonic()
                if done:
                    if first is None or handoff is None:
                        raise RuntimeError("Empty PCM response")
                    stream.stop()  # Drain before cooldown.
                    completed = time.monotonic()
                    return StreamResult(handoff, first - started, playable - started, playable - first,
                                        completed - started, total / (RATE * FRAME_BYTES), underruns, peak,
                                        downloaded - started, handoff < downloaded, queue_peak,
                                        sample_peak / 32768, clipped * 100 / sample_count)
        finally:
            with self._stream_lock:
                self._stream = None
            if stream is not None:
                try: stream.close()
                except Exception: pass
            self._process = None
            if process is not None and process.pid is not None:
                if process.is_alive(): process.terminate()
                process.join(1)
                if process.is_alive():
                    process.kill()
                    process.join(1)
                if not process.is_alive():
                    process.close()
                    self._previous = None
            elif process is not None:
                self._previous = None
            if events is not None:
                events.cancel_join_thread()
                events.close()
            self._lock.release()
