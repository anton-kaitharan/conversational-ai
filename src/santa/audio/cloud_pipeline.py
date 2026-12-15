"""Single-turn cloud orchestration with session-generation guards."""

from __future__ import annotations

import array
import math
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.wav_pcm import wav_from_pcm


class PipelineError(RuntimeError):
    pass


@dataclass(frozen=True)
class TurnMetrics:
    audio_preparation: float
    stt_total: float
    stt_api: float | None
    stt_startup_and_ipc: float | None
    llm_total: float
    llm_api: float | None
    tts_first_audio: float | None
    tts_total: float
    tts_api: float | None
    playback_handoff: float
    endpoint_to_handoff: float
    total: float
    parent_cpu_seconds: float
    sampled_combined_peak_mib: float | None


def encode_audio(samples: array.array) -> bytes:
    pcm = array.array("h", (max(-32768, min(32767, round(x * 32768)))
                            for x in samples if math.isfinite(x)))
    if len(pcm) != len(samples):
        raise PipelineError("Invalid microphone audio")
    if sys.byteorder != "little":
        pcm.byteswap()
    return wav_from_pcm(pcm.tobytes())


class CloudPipeline:
    """The caller owns the capture loop and serializes turns."""

    def __init__(self, lifecycle: CloudAudioSession, stt: Any, llm: Any, tts: Any,
                 playback: Any, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.life, self.stt, self.llm, self.tts, self.playback = lifecycle, stt, llm, tts, playback
        self.clock = clock
        self._turn = threading.Lock()

    def stop(self) -> None:
        self.life.stop()
        self.llm.reset()
        self._cancel_providers()
        self.playback.stop()

    def reset(self) -> int:
        generation = self.life.reset()
        self.llm.reset()
        self._cancel_providers()
        self.playback.stop()
        return generation

    def _cancel_providers(self) -> None:
        for provider in (self.stt, self.llm, self.tts):
            cancel = getattr(provider, "cancel_active", None)
            if callable(cancel):
                cancel()

    def run_turn(self, utterance: Any, generation: int, cancel: threading.Event) -> TurnMetrics | None:
        if not self._turn.acquire(blocking=False):
            raise PipelineError("Another turn is still active")
        start = self.clock()
        cpu_start = time.process_time()
        try:
            if not self.life.current(generation):
                return None
            wav = encode_audio(utterance.samples)
            prepared = self.clock()
            transcript = self.stt.transcribe(wav, cancel=cancel)
            stt_end = self.clock()
            if not self.life.current(generation):
                return None
            if not transcript.text.strip():
                raise PipelineError("Empty transcription")
            if not self.life.advance(generation, State.TRANSCRIBING, State.THINKING):
                return None
            reply = self.llm.respond(transcript.text, cancel=cancel)
            llm_end = self.clock()
            if not self.life.current(generation):
                return None
            if reply.used_fallback:
                raise PipelineError("Response validation rejected the generated reply")
            if not self.life.advance(generation, State.THINKING, State.SYNTHESIZING):
                return None
            audio = self.tts.synthesize(reply.text, cancel=cancel)
            tts_end = self.clock()
            if not self.life.current(generation):
                return None
            if not self.life.advance(generation, State.SYNTHESIZING, State.SPEAKING):
                return None
            handoff = self.playback.play(audio.wav, cancel=cancel)
            finished = self.clock()
            if not self.life.current(generation):
                return None
            self.life.playback_complete(generation)
            stt_api = getattr(transcript, "latency_seconds", None)
            memory = [getattr(self.stt, "peak_combined_mib", None),
                      getattr(getattr(self.llm, "_worker", None), "peak_combined_mib", None),
                      getattr(getattr(self.tts, "_worker", None), "peak_combined_mib", None)]
            samples = [value for value in memory if type(value) in (int, float)]
            return TurnMetrics(prepared-start, stt_end-prepared, stt_api,
                               max(0.0, stt_end-prepared-stt_api) if stt_api is not None else None,
                               llm_end-stt_end, getattr(reply, "total_seconds", None),
                               getattr(audio, "first_audio_seconds", None),
                               tts_end-llm_end, getattr(audio, "generation_seconds", None),
                               handoff-tts_end, handoff-start, finished-start, time.process_time() - cpu_start,
                               max(samples) if samples else None)
        except Exception as exc:
            if self.life.current(generation):
                self.life.fail(generation)
                raise PipelineError("Cloud conversation stage failed") from exc
            return None
        finally:
            self._turn.release()
