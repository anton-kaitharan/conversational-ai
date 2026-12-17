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
    captured_audio_seconds: float
    endpoint_silence_seconds: float | None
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
    estimated_speech_end_to_handoff: float | None
    total: float
    parent_cpu_seconds: float
    sampled_combined_peak_mib: float | None
    stt_estimated_usd: float | None
    llm_input_tokens: int | None
    llm_output_tokens: int | None
    llm_reasoning_tokens: int | None
    llm_estimated_usd: float | None
    capture_end_to_handoff: float | None
    output_audio: dict[str, Any] | None
    stream_first_playable_seconds: float | None
    stream_buffering_seconds: float | None
    stream_peak_buffer_bytes: int | None
    stream_download_complete_seconds: float | None
    stream_handoff_before_download_complete: bool | None
    stream_peak_queue_chunks: int | None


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
                 playback: Any, *, clock: Callable[[], float] = time.monotonic,
                 transcript_observer: Callable[[str], None] | None = None,
                 response_observer: Callable[[str], None] | None = None) -> None:
        self.life, self.stt, self.llm, self.tts, self.playback = lifecycle, stt, llm, tts, playback
        self.clock = clock
        self.transcript_observer = transcript_observer
        self.response_observer = response_observer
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

    def run_turn(self, utterance: Any, generation: int, cancel: threading.Event, *, turn_id: str | None = None,
                 event_observer: Callable[[str, str | None], None] | None = None) -> TurnMetrics | None:
        if not self._turn.acquire(blocking=False):
            raise PipelineError("Another turn is still active")
        start = self.clock()
        cpu_start = time.process_time()
        try:
            if not self.life.current(generation):
                return None
            if getattr(utterance, 'dropped_frames', 0):
                raise PipelineError('Dropped microphone frames; utterance rejected before submission')
            wav = encode_audio(utterance.samples)
            prepared = self.clock()
            if event_observer: event_observer('stt_submission_started', turn_id)
            try:
                transcript = self.stt.transcribe(wav, cancel=cancel)
            except Exception:
                if event_observer: event_observer('stt_failed_or_cancelled', turn_id)
                raise
            if event_observer: event_observer('stt_response_received', turn_id)
            stt_end = self.clock()
            if not self.life.current(generation):
                if event_observer: event_observer('stt_stale_result_discarded', turn_id)
                return None
            if not transcript.text.strip():
                raise PipelineError("Empty transcription")
            if self.transcript_observer is not None:
                self.transcript_observer(transcript.text)
            if not self.life.advance(generation, State.TRANSCRIBING, State.THINKING):
                return None
            if event_observer: event_observer('llm_submission_started', turn_id)
            try:
                reply = self.llm.respond(transcript.text, cancel=cancel)
            except Exception:
                if event_observer: event_observer('llm_failed_or_cancelled', turn_id)
                raise
            if event_observer: event_observer('llm_response_received', turn_id)
            llm_end = self.clock()
            if not self.life.current(generation):
                if event_observer: event_observer('llm_stale_result_discarded', turn_id)
                return None
            if reply.used_fallback:
                raise PipelineError("Response validation rejected the generated reply")
            if self.response_observer is not None:
                self.response_observer(reply.text)
            if not self.life.advance(generation, State.THINKING, State.SYNTHESIZING):
                return None
            if event_observer: event_observer('tts_submission_started', turn_id)
            streaming = getattr(type(self.tts), "is_streaming", False) is True
            try:
                if streaming:
                    audio = self.tts.synthesize_and_play(
                        reply.text, cancel=cancel,
                        on_start=lambda: self.life.advance(generation, State.SYNTHESIZING, State.SPEAKING),
                        current=lambda: self.life.current(generation))
                    handoff = audio.handoff
                    finished = tts_end = self.clock()
                else:
                    audio = self.tts.synthesize(reply.text, cancel=cancel)
                    tts_end = self.clock()
                    if not self.life.current(generation):
                        if event_observer: event_observer('tts_stale_result_discarded', turn_id)
                        return None
                    if not self.life.advance(generation, State.SYNTHESIZING, State.SPEAKING):
                        return None
                    handoff = self.playback.play(audio.wav, cancel=cancel)
                    finished = self.clock()
            except Exception:
                if event_observer: event_observer('tts_or_playback_failed_or_cancelled', turn_id)
                raise
            if event_observer: event_observer('tts_audio_handed_off', turn_id)
            if not self.life.current(generation):
                return None
            self.life.playback_complete(generation)
            stt_api = getattr(transcript, "latency_seconds", None)
            memory = [getattr(self.stt, "peak_combined_mib", None),
                      getattr(getattr(self.llm, "_worker", None), "peak_combined_mib", None),
                      getattr(getattr(self.tts, "_worker", None), "peak_combined_mib", None),
                      getattr(self.tts, "peak_combined_mib", None)]
            samples = [value for value in memory if type(value) in (int, float)]
            capture_end = getattr(utterance, "capture_end_monotonic", None)
            audio_info = ({"sample_rate": 44100, "channels": 1, "sample_width_bytes": 2,
                           "duration_seconds": audio.duration_seconds, "underruns": audio.underruns,
                           "peak": getattr(audio, "peak_amplitude", None),
                           "clipping_percent": getattr(audio, "clipping_percent", None)}
                          if streaming else getattr(self.playback, "last_info", None))
            silence = self.life.endpoint.config.trailing_ms / 1000 if getattr(utterance, "reason", None) == "silence" else None
            return TurnMetrics(len(utterance.samples) / 16000, silence, prepared-start, stt_end-prepared, stt_api,
                               max(0.0, stt_end-prepared-stt_api) if stt_api is not None else None,
                               llm_end-stt_end, getattr(reply, "total_seconds", None),
                               getattr(audio, "first_audio_seconds", None),
                               tts_end-llm_end, getattr(audio, "generation_seconds", None),
                               handoff-(llm_end if streaming else tts_end), handoff-start, (handoff-start+silence) if silence is not None else None,
                               finished-start, time.process_time() - cpu_start,
                               max(samples) if samples else None, getattr(transcript, "estimated_usd", None),
                               getattr(reply, "input_tokens", None), getattr(reply, "output_tokens", None),
                               getattr(reply, "reasoning_tokens", None), getattr(reply, "estimated_usd", None),
                               handoff - capture_end if isinstance(capture_end, (int, float)) else None,
                               audio_info if isinstance(audio_info, dict) else None,
                               getattr(audio, "first_playable_seconds", None),
                               getattr(audio, "buffering_seconds", None),
                               getattr(audio, "peak_buffer_bytes", None),
                               getattr(audio, "download_complete_seconds", None),
                               getattr(audio, "handoff_before_download_complete", None),
                               getattr(audio, "sampled_peak_queue_chunks", None))
        except Exception as exc:
            if self.life.current(generation):
                self.life.fail(generation)
                raise PipelineError("Cloud conversation stage failed") from exc
            return None
        finally:
            self.life.playback_stopped()
            self._turn.release()
