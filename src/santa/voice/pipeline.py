"""Single-turn half-duplex orchestration, independent of audio/model APIs."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from santa.dialogue.conversation import SantaConversation
from santa.dialogue.engine import GenerationCancelled

from .state import ConversationState, ConversationStateMachine, InvalidStateTransition


class VoicePipelineError(RuntimeError):
    """A stage failed and the coordinator moved to its safe recovery state."""


@dataclass(frozen=True)
class PipelineMetrics:
    endpoint_seconds: float = 0.0
    vad_load_seconds: float = 0.0
    asr_load_seconds: float = 0.0
    transcription_seconds: float = 0.0
    llm_seconds: float = 0.0
    llm_model_load_seconds: float | None = None
    llm_first_token_seconds: float | None = None
    llm_first_sentence_seconds: float | None = None
    llm_generation_tokens_per_second: float | None = None
    tts_load_seconds: float = 0.0
    synthesis_seconds: float = 0.0
    playback_seconds: float = 0.0
    audio_seconds: float = 0.0
    real_time_factor: float = 0.0
    total_seconds: float = 0.0
    min_available_ram_gib: float | None = None
    peak_vram_used_mib: int | None = None
    total_vram_mib: int | None = None
    vad_process_peak_bytes: int | None = None
    asr_process_peak_bytes: int | None = None
    tts_process_peak_bytes: int | None = None
    tts_provider: str = "kokoro"
    tts_first_audio_seconds: float | None = None
    audio_api_submit_seconds: float | None = None
    audio_api_call_seconds: float | None = None
    playback_completion_seconds: float | None = None
    end_to_end_to_audio_api_submit_seconds: float | None = None
    acknowledgement_seconds: float = 0.0
    acknowledgement_overlap_with_llm_seconds: float = 0.0
    acknowledgement_wait_after_llm_seconds: float = 0.0
    tts_api_request_count: int = 0
    tts_characters_sent: int = 0
    tts_fallback_reason: str = ""
    tts_worker_roundtrip_seconds: float | None = None
    tts_worker_startup_seconds: float | None = None
    tts_worker_overhead_seconds: float | None = None
    tts_import_seconds: float | None = None
    tts_synthesis_call_seconds: float | None = None
    tts_dependency_import_seconds: float | None = None
    tts_pipeline_setup_seconds: float | None = None


class VoiceConversationPipeline:
    """Run at most one turn at a time and retain visitor context only in memory."""

    def __init__(
        self,
        conversation: SantaConversation,
        *,
        transcribe: Callable[[Any], Any],
        generate: Callable[[str], tuple[str, Any]],
        speak: Callable[[str, Callable[[], None]], dict[str, float]],
        playback_tail_seconds: float = 0.4,
        sleep: Callable[[float], None] = time.sleep,
        on_state: Callable[[ConversationState], None] | None = None,
        on_transcript: Callable[[str], None] | None = None,
        on_transcription: Callable[[Any], None] | None = None,
        on_response: Callable[[str], None] | None = None,
        on_rejection: Callable[[str], None] | None = None,
        start_acknowledgement: Callable[[], Callable[[], dict[str, float]] | None] | None = None,
    ) -> None:
        if playback_tail_seconds < 0:
            raise ValueError("playback tail delay cannot be negative")
        self.conversation = conversation
        self._transcribe = transcribe
        self._generate = generate
        self._speak = speak
        self.playback_tail_seconds = playback_tail_seconds
        self._sleep = sleep
        self._on_transcript = on_transcript
        self._on_transcription = on_transcription
        self._on_response = on_response
        self._on_rejection = on_rejection
        self._start_acknowledgement = start_acknowledgement
        self.machine = ConversationStateMachine(on_state)
        self._turn_lock = threading.Lock()
        self._control_lock = threading.RLock()
        self._control_revision = 0
        self._seen: set[str] = set()
        self._seen_order: list[str] = []
        self._consecutive_errors = 0

    @property
    def state(self) -> ConversationState:
        return self.machine.state

    @property
    def consecutive_errors(self) -> int:
        return self._consecutive_errors

    def start(self) -> None:
        """Begin in INITIALIZING; the audio adapter confirms readiness explicitly."""

    def mark_ready(self) -> None:
        """Enter LISTENING only after VAD and the microphone input are ready."""
        if self.state == ConversationState.INITIALIZING:
            self.machine.transition(ConversationState.LISTENING)

    def reset_session(self) -> None:
        with self._control_lock:
            self._control_revision += 1
            self.conversation.reset()
            self._cancel_output()

    def accept_utterance(self, utterance_id: str, audio: Any, *, endpoint_seconds: float = 0.0,
                         vad_load_seconds: float = 0.0,
                         minimum_available_ram_gib: float | None = None,
                         vad_process_peak_bytes: int | None = None) -> tuple[str, str, PipelineMetrics] | None:
        if not self._turn_lock.acquire(blocking=False):
            raise InvalidStateTransition("A voice turn is already in progress")
        started = time.perf_counter()
        with self._control_lock:
            control_revision = self._control_revision
        try:
            if self.state not in {ConversationState.LISTENING, ConversationState.SPEECH_DETECTED}:
                raise InvalidStateTransition(f"Cannot accept speech while state is {self.state}")
            if not utterance_id or utterance_id in self._seen:
                return None
            self._remember(utterance_id)
            if self.state == ConversationState.LISTENING:
                self.machine.transition(ConversationState.SPEECH_DETECTED)
            self.machine.transition(ConversationState.TRANSCRIBING)
            result = self._transcribe(audio)
            if self._on_transcription:
                self._on_transcription(result)
            if self.state == ConversationState.STOPPED:
                return None
            if control_revision != self._control_revision:
                self.machine.transition(ConversationState.LISTENING)
                return None
            if not result.text.strip() or result.rejected_reason:
                if self._on_rejection:
                    self._on_rejection(result.rejected_reason or "empty transcript")
                self.machine.transition(ConversationState.LISTENING)
                self._consecutive_errors = 0
                return None
            if self._on_transcript:
                self._on_transcript(result.text)
            self.machine.transition(ConversationState.THINKING)
            acknowledgement_finish = self._start_acknowledgement() if self._start_acknowledgement else None
            llm_started = time.perf_counter()
            try:
                response, llm_metrics = self._generate(result.text)
            finally:
                llm_finished = time.perf_counter()
                acknowledgement_values = acknowledgement_finish() if acknowledgement_finish else {}
            if self.state == ConversationState.STOPPED:
                return None
            if control_revision != self._control_revision:
                self.machine.transition(ConversationState.LISTENING)
                return None
            if self._on_response:
                self._on_response(response)
            self.machine.transition(ConversationState.SYNTHESIZING)
            speak_started = time.perf_counter()

            speaking_marked = False
            playback_started_at: float | None = None

            def mark_speaking() -> None:
                nonlocal speaking_marked, playback_started_at
                if not speaking_marked:
                    playback_started_at = time.perf_counter()
                    self.machine.transition(ConversationState.SPEAKING)
                    speaking_marked = True

            speak_values = self._speak(
                response,
                mark_speaking,
            )
            if self.state == ConversationState.STOPPED:
                return None
            playback_seconds = time.perf_counter() - speak_started
            # The capture worker is already closed. This quiet interval lets Bluetooth/room
            # output and device buffers settle before a newly opened microphone starts.
            if not speaking_marked and speak_values.get("no_audio"):
                self.machine.transition(ConversationState.LISTENING)
            elif self.playback_tail_seconds:
                self._sleep(self.playback_tail_seconds)
                self.machine.transition(ConversationState.LISTENING)
            else:
                self.machine.transition(ConversationState.LISTENING)
            self._consecutive_errors = 0
            metrics = PipelineMetrics(
                endpoint_seconds=endpoint_seconds,
                vad_load_seconds=vad_load_seconds,
                asr_load_seconds=float(getattr(result, "model_load_seconds", 0.0)),
                transcription_seconds=float(result.processing_seconds),
                llm_seconds=float(getattr(llm_metrics, "total_seconds", 0.0)),
                llm_model_load_seconds=getattr(llm_metrics, "model_load_seconds", None),
                llm_first_token_seconds=getattr(llm_metrics, "first_token_seconds", None),
                llm_first_sentence_seconds=getattr(llm_metrics, "first_sentence_seconds", None),
                llm_generation_tokens_per_second=getattr(llm_metrics, "generation_tokens_per_second", None),
                tts_load_seconds=speak_values.get("load_seconds", 0.0),
                synthesis_seconds=speak_values.get("synthesis_seconds", 0.0),
                playback_seconds=speak_values.get("playback_seconds", playback_seconds),
                audio_seconds=speak_values.get("audio_seconds", 0.0),
                real_time_factor=speak_values.get("real_time_factor", 0.0),
                total_seconds=time.perf_counter() - started,
                min_available_ram_gib=min(
                    (value for value in (
                        minimum_available_ram_gib,
                        getattr(llm_metrics, "min_available_ram_gib", None),
                        speak_values.get("minimum_available_gib"),
                    ) if value is not None),
                    default=None,
                ),
                peak_vram_used_mib=getattr(llm_metrics, "peak_vram_used_mib", None),
                total_vram_mib=getattr(llm_metrics, "total_vram_mib", None),
                vad_process_peak_bytes=vad_process_peak_bytes,
                asr_process_peak_bytes=getattr(result, "process_memory_peak_bytes", None),
                tts_process_peak_bytes=int(speak_values.get("process_memory_peak_bytes", 0)) or None,
                tts_provider=str(speak_values.get("provider", "kokoro")),
                tts_first_audio_seconds=speak_values.get("first_audio_seconds"),
                audio_api_submit_seconds=(playback_started_at - speak_started
                                          if playback_started_at is not None else None),
                audio_api_call_seconds=speak_values.get("audio_api_call_seconds"),
                playback_completion_seconds=speak_values.get(
                    "playback_seconds", speak_values.get("audio_api_call_seconds")
                ),
                end_to_end_to_audio_api_submit_seconds=(endpoint_seconds + playback_started_at - started
                                                        if playback_started_at is not None else None),
                acknowledgement_seconds=acknowledgement_values.get("duration_seconds", 0.0),
                acknowledgement_overlap_with_llm_seconds=min(
                    max(0.0, acknowledgement_values.get("duration_seconds", 0.0)),
                    max(0.0, llm_finished - llm_started),
                ),
                acknowledgement_wait_after_llm_seconds=max(
                    0.0, acknowledgement_values.get("completed_at", llm_finished) - llm_finished
                ),
                tts_api_request_count=int(speak_values.get("api_request_count", 0)),
                tts_characters_sent=int(speak_values.get("characters_sent", 0)),
                tts_fallback_reason=str(speak_values.get("fallback_reason", "")),
                tts_worker_roundtrip_seconds=speak_values.get("worker_roundtrip_seconds"),
                tts_worker_startup_seconds=speak_values.get("worker_startup_seconds"),
                tts_worker_overhead_seconds=speak_values.get("worker_overhead_seconds"),
                tts_import_seconds=speak_values.get("import_seconds"),
                tts_synthesis_call_seconds=speak_values.get("synthesis_call_seconds"),
                tts_dependency_import_seconds=speak_values.get("dependency_import_seconds"),
                tts_pipeline_setup_seconds=speak_values.get("pipeline_setup_seconds"),
            )
            return result.text, response, metrics
        except GenerationCancelled:
            if self.state == ConversationState.THINKING:
                self.machine.transition(ConversationState.LISTENING)
            return None
        except InvalidStateTransition:
            raise
        except Exception as exc:
            self._consecutive_errors += 1
            if self.state not in {ConversationState.RECOVERING, ConversationState.STOPPED}:
                self.machine.transition(ConversationState.RECOVERING)
            raise VoicePipelineError(
                f"Voice turn failed ({self._consecutive_errors}/3 consecutive errors): {exc}"
            ) from exc
        finally:
            if self._turn_lock.locked():
                self._turn_lock.release()

    def recover(self, *, stop: bool = False) -> None:
        if self.state == ConversationState.RECOVERING:
            self.machine.transition(ConversationState.STOPPED if stop else ConversationState.LISTENING)

    def report_stage_error(self, error: Exception) -> None:
        self._consecutive_errors += 1
        if self.state not in {ConversationState.RECOVERING, ConversationState.STOPPED}:
            self.machine.transition(ConversationState.RECOVERING)
        raise VoicePipelineError(
            f"Voice stage failed ({self._consecutive_errors}/3 consecutive errors): {error}"
        ) from error

    def stop(self) -> None:
        with self._control_lock:
            self._control_revision += 1
            self.conversation.reset()
            if self.state != ConversationState.STOPPED:
                self.machine.transition(ConversationState.STOPPED)
            self._cancel_output()

    def _cancel_output(self) -> None:
        output_owner = getattr(self._speak, "__self__", None)
        cancel = getattr(output_owner, "cancel_playback", None)
        if cancel:
            cancel()
        transcribe_owner = getattr(self._transcribe, "__self__", None)
        if transcribe_owner is not output_owner:
            cancel_stage = getattr(transcribe_owner, "cancel_current_stage", None)
            if cancel_stage:
                cancel_stage()
        if self.state in {ConversationState.THINKING, ConversationState.SYNTHESIZING,
                          ConversationState.SPEAKING}:
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass

    def _remember(self, utterance_id: str) -> None:
        self._seen.add(utterance_id)
        self._seen_order.append(utterance_id)
        if len(self._seen_order) > 128:
            self._seen.discard(self._seen_order.pop(0))
