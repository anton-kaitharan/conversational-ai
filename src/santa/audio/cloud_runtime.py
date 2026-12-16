"""Cloud provider adapters and explicit per-run budgets."""

from __future__ import annotations

import io
import json
import threading
import time
import wave

from santa.dialogue.groq import Config, GroqLLMError, Session, _open
from santa.stt.cancellable_worker import CancellableSTTWorker
from santa.stt.groq import Budget, GroqSTTConfig
from santa.tts.fish_audio import FishAudioClient


class Limits:
    def __init__(self, *, stt_requests: int, stt_seconds: float, stt_billed: int,
                 llm_requests: int, llm_input_bytes: int, llm_output_tokens: int,
                 tts_requests: int, tts_characters: int) -> None:
        if min(stt_requests, stt_seconds, stt_billed, llm_requests, llm_input_bytes,
               llm_output_tokens, tts_requests, tts_characters) <= 0:
            raise ValueError("Every provider requires a positive explicit budget")
        self.stt = Budget(stt_requests, stt_seconds, stt_billed)
        self.llm_max = (llm_requests, llm_input_bytes, llm_output_tokens)
        self.tts_max = (tts_requests, tts_characters)
        self.llm_used = [0, 0, 0]
        self.tts_used = [0, 0]
        self.lock = threading.Lock()

    def reserve_llm(self, request, timeout):
        body = json.loads(request.data)
        self.reserve_llm_values(sum(len(item["content"].encode("utf-8")) for item in body["messages"]),
                                body["max_completion_tokens"])
        return _open(request, timeout=timeout)

    def reserve_llm_values(self, input_bytes: int, output_tokens: int) -> None:
        amount = (1, input_bytes, output_tokens)
        with self.lock:
            if any(a + b > c for a, b, c in zip(self.llm_used, amount, self.llm_max)):
                raise GroqLLMError("LLM budget exhausted")
            self.llm_used = [a + b for a, b in zip(self.llm_used, amount)]

    def reserve_tts(self, text: str) -> None:
        with self.lock:
            if self.tts_used[0] + 1 > self.tts_max[0] or self.tts_used[1] + len(text) > self.tts_max[1]:
                raise RuntimeError("Fish Audio budget exhausted")
            self.tts_used[0] += 1
            self.tts_used[1] += len(text)


class BudgetedFish:
    def __init__(self, client: FishAudioClient, limits: Limits) -> None:
        self.client, self.limits = client, limits

    def synthesize(self, text: str):
        self.limits.reserve_tts(text)
        return self.client.synthesize(text)


def make_providers(limits: Limits, fish_key: str, voice: str, model: str):
    from santa.cloud_dashboard.live_budget import LiveLimits
    if not isinstance(limits, LiveLimits):
        raise RuntimeError('Durable live-scope allowances are required')
    from santa.audio.cloud_isolated import IsolatedFish, IsolatedLLM
    stt = CancellableSTTWorker(GroqSTTConfig.from_environment(), limits.stt)
    llm = IsolatedLLM(Config.from_environment(), limits)
    tts = IsolatedFish(fish_key, voice, model, limits)
    return stt, llm, tts


class SoundDevicePlayback:
    """Bounded PCM playback, with stop requested between small output blocks."""

    def __init__(self, device: int | None = None) -> None:
        self.device = device
        self._lock = threading.Lock()
        self._stream = None
        self.underruns = 0
        self.last_info = None

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass

    def play(self, wav: bytes, *, cancel: threading.Event) -> float:
        import numpy as np
        import sounddevice as sd
        import soundfile as sf
        data, rate = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
        info = sf.info(io.BytesIO(wav))
        if not len(data):
            raise ValueError("Empty output audio")
        self.last_info = {"sample_rate": rate, "channels": int(data.shape[1]), "subtype": info.subtype,
                          "sample_width_bytes": {"PCM_16": 2, "PCM_24": 3, "PCM_32": 4}.get(info.subtype),
                          "duration_seconds": len(data) / rate,
                          "peak": float(np.max(np.abs(data))),
                          "clipping_percent": float(np.count_nonzero(np.abs(data) >= 0.999) * 100 / data.size),
                          "underruns": 0}
        with sd.OutputStream(device=self.device, samplerate=rate, channels=data.shape[1], dtype="float32") as stream:
            self.underruns = 0
            with self._lock:
                self._stream = stream
            try:
                first = None
                for offset in range(0, len(data), max(1, int(rate * 0.05))):
                    if cancel.is_set():
                        raise RuntimeError("Playback cancelled")
                    if stream.write(np.ascontiguousarray(data[offset:offset + int(rate * 0.05)])):
                        self.underruns += 1
                        self.last_info["underruns"] = self.underruns
                    if first is None:
                        first = time.monotonic()
                return first if first is not None else time.monotonic()
            finally:
                with self._lock:
                    self._stream = None
