"""CPU-first Kokoro-82M speech synthesis adapter."""

from __future__ import annotations

import importlib
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .engine import SpeechChunk, SynthesisMetrics, SynthesisResult

MODEL_REPO = "hexgrad/Kokoro-82M"
SAMPLE_RATE = 24_000
SENTENCE_SPLIT_PATTERN = r"(?<=[.!?])\s+|\n+"
_VOICE_PATTERN = re.compile(r"^(?:af|am|bf|bm)_[a-z0-9_]+$")


class TTSError(RuntimeError):
    """A missing dependency, model, voice, or audio device prevented TTS."""


@dataclass(frozen=True)
class TTSConfig:
    voice: str = "am_santa"
    speed: float = 1.0
    output_device: int | str | None = None
    device: str = "cpu"
    cache_dir: Path | None = None

    @classmethod
    def from_environment(cls) -> "TTSConfig":
        cache_value = os.environ.get("HF_HOME")
        return cls(
            voice=os.environ.get("SANTA_TTS_VOICE", os.environ.get("KOKORO_VOICE", "am_santa")),
            speed=float(os.environ.get("SANTA_TTS_SPEED", os.environ.get("KOKORO_SPEED", "1.0"))),
            output_device=_parse_device(os.environ.get("SANTA_TTS_OUTPUT_DEVICE")),
            device=os.environ.get("SANTA_TTS_DEVICE", "cpu"),
            cache_dir=Path(cache_value).expanduser() if cache_value else None,
        )


def _parse_device(value: str | None) -> int | str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    return int(value) if value.isdecimal() else value


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _working_set_bytes() -> tuple[int | None, int | None]:
    """Return current and peak process working set without adding psutil."""

    if os.name != "nt":
        return None, None

    import ctypes
    from ctypes import wintypes

    class ProcessMemoryCountersEx(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = ProcessMemoryCountersEx()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(ProcessMemoryCountersEx),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    ok = psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
    if not ok:
        return None, None
    return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)


def _fallback_tag(word: str) -> str:
    """Small rule-based tagger used with Misaki's lexicon when no tagger model is allowed."""

    lower = word.lower()
    if lower in {"a", "an", "the"}:
        return "DT"
    if lower in {"i", "you", "we", "they", "he", "she", "it", "me", "us", "them", "him", "her"}:
        return "PRP"
    if lower in {"my", "your", "our", "their", "his", "its"}:
        return "PRP$"
    if lower in {"what", "who", "whom"}:
        return "WP"
    if lower in {"when", "where", "why", "how"}:
        return "WRB"
    if lower in {"and", "or", "but"}:
        return "CC"
    if lower == "to":
        return "TO"
    if lower in {"in", "on", "at", "for", "from", "with", "of", "by", "as", "into", "over", "under"}:
        return "IN"
    if lower in {"will", "would", "can", "could", "shall", "should", "may", "might", "must"}:
        return "MD"
    if lower in {"am", "are", "have", "do"}:
        return "VBP"
    if lower in {"is", "has", "does"}:
        return "VBZ"
    if lower in {"was", "were", "had", "did"}:
        return "VBD"
    if lower in {"be", "like", "tell", "welcome", "wish", "want", "love", "hope"}:
        return "VB"
    if lower.endswith("ing"):
        return "VBG"
    if lower.endswith("ed"):
        return "VBD"
    if word in {".", ",", "!", "?", ";", ":"}:
        return word
    return ""


@contextmanager
def _misaki_without_pos_model() -> Iterator[None]:
    """Construct Misaki English G2P without its implicit en_core_web_sm download."""

    try:
        import spacy
        from misaki import en
    except ImportError as exc:
        raise TTSError("Kokoro's English tokenizer dependencies are unavailable") from exc

    original_init = en.G2P.__init__
    original_tokenize = en.G2P.tokenize

    def initialize(
        self: Any,
        version: str | None = None,
        trf: bool = False,
        british: bool = False,
        fallback: Any = None,
        unk: str = "❓",
    ) -> None:
        self.version = version
        self.british = british
        self.nlp = spacy.blank("en")
        self.lexicon = en.Lexicon(british)
        self.fallback = fallback if fallback else None
        self.unk = unk

    def tokenize(self: Any, text: str, tokens: Any, features: Any) -> Any:
        result = original_tokenize(self, text, tokens, features)
        for token in result:
            token.tag = _fallback_tag(token.text)
        return result

    en.G2P.__init__ = initialize
    en.G2P.tokenize = tokenize
    try:
        yield
    finally:
        en.G2P.__init__ = original_init
        en.G2P.tokenize = original_tokenize


class KokoroTTSEngine:
    """Keep one Kokoro model alive and reuse it across English voices."""

    def __init__(
        self,
        config: TTSConfig | None = None,
        *,
        model_factory: Callable[..., Any] | None = None,
        pipeline_factory: Callable[..., Any] | None = None,
        player: Any | None = None,
    ) -> None:
        self.config = config or TTSConfig.from_environment()
        self._model_factory = model_factory
        self._pipeline_factory = pipeline_factory
        self._player = player
        self._model: Any | None = None
        self._pipelines: dict[str, Any] = {}
        self._loaded_voices: set[tuple[str, str]] = set()
        self._load_seconds = 0.0
        self._dependency_import_seconds = 0.0
        self._pipeline_setup_seconds = 0.0
        self._load_started = False
        self._load_memory_before: int | None = None
        self._load_memory_after: int | None = None
        self._load_memory_peak: int | None = None
        self._lock = threading.RLock()
        self._validate_voice(self.config.voice)
        self._validate_speed(self.config.speed)
        if self.config.device != "cpu":
            raise ValueError("Kokoro is configured for CPU inference in this phase")

    @staticmethod
    def _validate_voice(voice: str) -> str:
        if not _VOICE_PATTERN.fullmatch(voice):
            raise ValueError(
                f"Unsupported English Kokoro voice identifier {voice!r}; "
                "expected IDs such as am_santa, am_michael, or bm_george"
            )
        return voice

    @staticmethod
    def _validate_speed(speed: float) -> float:
        if not 0.5 <= speed <= 2.0:
            raise ValueError("Speaking speed must be between 0.5 and 2.0")
        return speed

    @property
    def cache_dir(self) -> Path:
        return (self.config.cache_dir or (_project_root() / ".models" / "huggingface")).resolve()

    @property
    def model_load_seconds(self) -> float:
        return self._load_seconds

    @property
    def dependency_import_seconds(self) -> float:
        return self._dependency_import_seconds

    @property
    def pipeline_setup_seconds(self) -> float:
        return self._pipeline_setup_seconds

    def _factories(self) -> tuple[Callable[..., Any], Callable[..., Any]]:
        if self._model_factory is not None and self._pipeline_factory is not None:
            return self._model_factory, self._pipeline_factory
        import_started = time.perf_counter()
        try:
            os.environ.setdefault("HF_HOME", str(self.cache_dir))
            from kokoro import KModel, KPipeline
        except ImportError as exc:
            raise TTSError(
                "Kokoro TTS dependencies are missing. Install the reviewed TTS extra "
                "with `uv sync --extra tts` after approving its download size."
            ) from exc
        finally:
            self._dependency_import_seconds += time.perf_counter() - import_started
        self._model_factory = self._model_factory or KModel
        if self._pipeline_factory is None:
            def offline_pipeline_factory(**kwargs: Any) -> Any:
                with _misaki_without_pos_model():
                    return KPipeline(**kwargs)

            self._pipeline_factory = offline_pipeline_factory
        return self._model_factory, self._pipeline_factory

    def _pipeline_for(self, voice: str) -> Any:
        voice = self._validate_voice(voice)
        language = voice[0]  # 'a' = American English; 'b' = British English.
        if language not in self._pipelines:
            model_factory, pipeline_factory = self._factories()
            started = time.perf_counter()
            try:
                if self._model is None:
                    memory_before, _ = _working_set_bytes()
                    self._model = model_factory(repo_id=MODEL_REPO).to(self.config.device).eval()
                    self._load_memory_before = memory_before
                    self._load_started = True
                pipeline_started = time.perf_counter()
                self._pipelines[language] = pipeline_factory(
                    lang_code=language,
                    repo_id=MODEL_REPO,
                    model=self._model,
                    device=self.config.device,
                )
                self._pipeline_setup_seconds += time.perf_counter() - pipeline_started
            except Exception as exc:
                raise TTSError(
                    f"Unable to load Kokoro-82M for voice {voice!r}: {exc}. "
                    f"Check network access on the first run and model cache {self.cache_dir}."
                ) from exc
            self._load_seconds += time.perf_counter() - started
        pipeline = self._pipelines[language]
        key = (language, voice)
        if key not in self._loaded_voices:
            started = time.perf_counter()
            try:
                pipeline.load_voice(voice)
            except Exception as exc:
                raise TTSError(
                    f"Unable to load Kokoro voice {voice!r}; check the model cache "
                    "and verify that the selected voice exists."
                ) from exc
            self._load_seconds += time.perf_counter() - started
            self._loaded_voices.add(key)
            if self._load_started:
                self._load_memory_after, self._load_memory_peak = _working_set_bytes()
                self._load_started = False
        return pipeline

    def load(self, voice: str | None = None) -> float:
        selected_voice = self._validate_voice(voice or self.config.voice)
        with self._lock:
            self._pipeline_for(selected_voice)
            return self._load_seconds

    def synthesize(
        self, text: str, *, voice: str | None = None, speed: float | None = None
    ) -> SynthesisResult:
        if not text or not text.strip():
            raise ValueError("Text to synthesize cannot be empty")
        selected_voice = self._validate_voice(voice or self.config.voice)
        selected_speed = self._validate_speed(self.config.speed if speed is None else speed)
        with self._lock:
            pipeline = self._pipeline_for(selected_voice)
            memory_before, _ = _working_set_bytes()
            started = time.perf_counter()
            try:
                outputs = pipeline(
                    text,
                    voice=selected_voice,
                    speed=selected_speed,
                    split_pattern=SENTENCE_SPLIT_PATTERN,
                )
                chunks: list[SpeechChunk] = []
                for item in outputs:
                    # Kokoro Result is tuple-compatible: (graphemes, phonemes, audio).
                    sentence, _phonemes, audio = item
                    if audio is None:
                        continue
                    waveform = audio.detach().cpu().numpy()
                    chunks.append(SpeechChunk(str(sentence).strip(), waveform, SAMPLE_RATE))
            except Exception as exc:
                raise TTSError(f"Kokoro synthesis failed for voice {selected_voice!r}: {exc}") from exc
            synthesis_seconds = time.perf_counter() - started
            if not chunks:
                raise TTSError("Kokoro returned no audio for the supplied text")
            audio_seconds = sum(chunk.duration_seconds for chunk in chunks)
            memory_after, peak_memory = _working_set_bytes()
            return SynthesisResult(
                voice=selected_voice,
                chunks=tuple(chunks),
                metrics=SynthesisMetrics(
                    model_load_seconds=self._load_seconds,
                    synthesis_seconds=synthesis_seconds,
                    audio_seconds=audio_seconds,
                    real_time_factor=synthesis_seconds / audio_seconds,
                    process_memory_before_bytes=(
                        self._load_memory_before
                        if self._load_memory_before is not None
                        else memory_before
                    ),
                    process_memory_after_bytes=memory_after,
                    process_memory_peak_bytes=peak_memory,
                ),
            )

    @staticmethod
    def _combined_audio(result: SynthesisResult) -> Any:
        if len(result.chunks) == 1:
            return result.chunks[0].audio
        try:
            import numpy as np
        except ImportError as exc:
            raise TTSError("NumPy is required to join sentence audio chunks") from exc
        return np.concatenate([chunk.audio for chunk in result.chunks])

    def save_wav(self, result: SynthesisResult, path: Path) -> Path:
        destination = Path(path).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            soundfile = importlib.import_module("soundfile")
            soundfile.write(str(destination), self._combined_audio(result), SAMPLE_RATE, format="WAV")
        except Exception as exc:
            raise TTSError(f"Unable to write WAV file {destination}: {exc}") from exc
        return destination

    def save_sentence_wavs(self, result: SynthesisResult, directory: Path, stem: str) -> list[Path]:
        output_dir = Path(directory).expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for index, chunk in enumerate(result.chunks, start=1):
            path = output_dir / f"{stem}_sentence_{index:02d}.wav"
            try:
                soundfile = importlib.import_module("soundfile")
                soundfile.write(str(path), chunk.audio, chunk.sample_rate, format="WAV")
            except Exception as exc:
                raise TTSError(f"Unable to write sentence WAV file {path}: {exc}") from exc
            paths.append(path)
        return paths

    def speak(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float | None = None,
        output_device: int | str | None = None,
    ) -> SynthesisResult:
        result = self.synthesize(text, voice=voice, speed=speed)
        self.play(result, output_device=output_device)
        return result

    def play(
        self, result: SynthesisResult, *, output_device: int | str | None = None
    ) -> None:
        device = self.config.output_device if output_device is None else output_device
        try:
            player = self._player or importlib.import_module("sounddevice")
            for chunk in result.chunks:
                player.play(chunk.audio, samplerate=chunk.sample_rate, device=device, blocking=True)
        except Exception as exc:
            raise TTSError(
                f"Audio playback failed for output device {device!r}: {exc}. "
                "Check the device with `python -m sounddevice`."
            ) from exc
