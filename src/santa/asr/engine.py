"""Local Faster Whisper contract and reusable multilingual implementation."""

from __future__ import annotations

import os
from collections import Counter
import time
import ctypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


_WHISPER_REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")


def _model_folder_name(model: str) -> str:
    return "models--" + model.replace("/", "--")


def _is_complete_snapshot(path: Path) -> bool:
    try:
        return path.is_dir() and all((path / name).is_file() and (path / name).stat().st_size > 0
                                     for name in _WHISPER_REQUIRED_FILES)
    except OSError:
        return False


def cached_model_snapshot(model: str, cache_root: Path) -> Path | None:
    """Return a complete Faster Whisper snapshot below a Hugging Face cache root."""
    local_model = Path(model).expanduser()
    if local_model.is_dir() and all((local_model / name).is_file() for name in _WHISPER_REQUIRED_FILES):
        return local_model.resolve()
    repo = Path(cache_root).expanduser() / _model_folder_name(model)
    snapshots = repo / "snapshots"
    if not snapshots.is_dir():
        return None
    ref = repo / "refs" / "main"
    ordered: list[Path] = []
    try:
        revision = ref.read_text(encoding="utf-8").strip()
        if revision:
            ordered.append(snapshots / revision)
    except OSError:
        pass
    try:
        ordered.extend(path for path in snapshots.iterdir() if path not in ordered and path.is_dir())
    except OSError:
        return None
    return next((path.resolve() for path in ordered if _is_complete_snapshot(path)), None)


def resolve_model_download_root(
    model: str = "Systran/faster-whisper-base",
    *,
    env: dict[str, str] | None = None,
    project_root: Path | None = None,
    user_home: Path | None = None,
) -> Path:
    """Resolve existing model cache layouts and the root used by Faster Whisper download_root.

    CTranslate2/Faster Whisper passes ``download_root`` as Hugging Face Hub's
    ``cache_dir``. Its repository directory therefore lives directly under that
    root (``models--org--name``); it is not necessarily under ``HF_HOME/hub``.
    Search both conventional and legacy project layouts before selecting the
    prior E: project root as the default download target.
    """
    values = os.environ if env is None else env
    root = project_root or Path(__file__).resolve().parents[3]
    home = user_home or Path.home()
    candidates: list[Path] = []
    for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "TRANSFORMERS_CACHE"):
        value = values.get(name, "").strip()
        if value:
            candidates.append(Path(value).expanduser())
    hf_home = values.get("HF_HOME", "").strip()
    if hf_home:
        home_cache = Path(hf_home).expanduser()
        candidates.extend((home_cache / "hub", home_cache))
    project_cache = root / ".models" / "huggingface"
    candidates.extend((project_cache, project_cache / "hub"))
    candidates.append(home / ".cache" / "huggingface" / "hub")

    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        identity = os.path.normcase(str(candidate.resolve(strict=False)))
        if identity not in seen:
            seen.add(identity)
            unique.append(candidate)
    for candidate in unique:
        if cached_model_snapshot(model, candidate) is not None:
            return candidate.resolve()

    for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        value = values.get(name, "").strip()
        if value:
            return Path(value).expanduser()
    if hf_home:
        # Preserve the project’s historical HF_HOME-as-download_root behavior.
        return Path(hf_home).expanduser()
    return project_cache.resolve()


class STTError(RuntimeError):
    """Speech recognition failed or its local model is unavailable."""


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str | None
    language_probability: float | None
    processing_seconds: float
    audio_seconds: float
    real_time_factor: float
    cpu_utilization_percent: float | None = None
    process_memory_before_bytes: int | None = None
    process_memory_after_bytes: int | None = None
    process_memory_peak_bytes: int | None = None
    rejected_reason: str | None = None
    model_load_seconds: float = 0.0


def _working_set_bytes() -> tuple[int | None, int | None]:
    """Return the Windows process working set and high-water mark without psutil."""
    if os.name != "nt":
        return None, None
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    values = Counters()
    values.cb = ctypes.sizeof(values)
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(values), values.cb):
        return None, None
    return int(values.WorkingSetSize), int(values.PeakWorkingSetSize)


class STTEngine(Protocol):
    def load(self) -> None: ...

    def transcribe(self, audio: Any, *, language: str | None = None, sample_rate: int = 16_000) -> TranscriptionResult: ...


@dataclass(frozen=True)
class FasterWhisperConfig:
    model: str = "Systran/faster-whisper-base"
    device: str = "cpu"
    compute_type: str = "int8"
    cpu_threads: int = 4
    beam_size: int = 1
    min_audio_rms: float = 0.002
    no_speech_threshold: float = 0.6
    log_prob_threshold: float = -1.0
    compression_ratio_threshold: float = 2.4
    initial_prompt: str | None = None
    reject_empty_transcript: bool = True
    cache_dir: Path | None = None

    @classmethod
    def from_environment(cls) -> "FasterWhisperConfig":
        model = os.environ.get("SANTA_ASR_MODEL", "Systran/faster-whisper-base")
        return cls(
            model=model,
            device=os.environ.get("SANTA_ASR_DEVICE", "cpu"),
            compute_type=os.environ.get("SANTA_ASR_COMPUTE_TYPE", "int8"),
            cpu_threads=int(os.environ.get("SANTA_ASR_CPU_THREADS", "4")),
            beam_size=int(os.environ.get("SANTA_ASR_BEAM_SIZE", "1")),
            min_audio_rms=float(os.environ.get("SANTA_ASR_MIN_RMS", "0.002")),
            no_speech_threshold=float(os.environ.get("SANTA_ASR_NO_SPEECH_THRESHOLD", "0.6")),
            log_prob_threshold=float(os.environ.get("SANTA_ASR_LOG_PROB_THRESHOLD", "-1.0")),
            compression_ratio_threshold=float(os.environ.get("SANTA_ASR_COMPRESSION_RATIO_THRESHOLD", "2.4")),
            initial_prompt=os.environ.get("SANTA_ASR_INITIAL_PROMPT", "").strip() or None,
            reject_empty_transcript=os.environ.get("SANTA_ASR_REJECT_EMPTY", "1").strip().lower()
            not in {"0", "false", "no", "off"},
            cache_dir=resolve_model_download_root(model),
        )


class FasterWhisperEngine:
    SAMPLE_RATE = 16_000

    def __init__(self, config: FasterWhisperConfig | None = None, *, model_factory: Any = None) -> None:
        self.config = config or FasterWhisperConfig.from_environment()
        self._model_factory = model_factory
        self._model: Any = None
        self.model_load_seconds = 0.0
        self.model_memory_before_bytes: int | None = None
        self.model_memory_after_bytes: int | None = None
        self.model_memory_peak_bytes: int | None = None

    def load(self) -> None:
        if self._model is not None:
            return
        factory = self._model_factory
        if factory is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise STTError("Faster Whisper is missing; install with `uv sync --extra tts --extra stt --locked`") from exc
            factory = WhisperModel
        started = time.perf_counter()
        memory_before, _ = _working_set_bytes()
        try:
            kwargs: dict[str, Any] = {
                "device": self.config.device,
                "compute_type": self.config.compute_type,
                "cpu_threads": self.config.cpu_threads,
                "num_workers": 1,
            }
            if self.config.cache_dir:
                kwargs["download_root"] = str(self.config.cache_dir)
            self._model = factory(self.config.model, **kwargs)
            self.model_load_seconds = time.perf_counter() - started
            self.model_memory_before_bytes = memory_before
            self.model_memory_after_bytes, self.model_memory_peak_bytes = _working_set_bytes()
        except Exception as exc:
            raise STTError(f"Unable to load Faster Whisper model {self.config.model!r}: {exc}") from exc

    def transcribe(
        self, audio: Any, *, language: str | None = None, sample_rate: int = 16_000
    ) -> TranscriptionResult:
        import numpy as np

        if sample_rate != self.SAMPLE_RATE:
            raise ValueError("Faster Whisper input must be resampled to 16000 Hz")
        if language not in {None, "en", "ml"}:
            raise ValueError("language must be auto (None), 'en', or 'ml'")
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        duration = samples.size / sample_rate
        if samples.size == 0:
            return TranscriptionResult("", None, None, 0.0, 0.0, 0.0)
        rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
        if rms < self.config.min_audio_rms:
            return TranscriptionResult(
                "", None, None, 0.0, duration, 0.0,
                rejected_reason=f"audio RMS {rms:.5f} is below minimum {self.config.min_audio_rms:.5f}",
            )
        self.load()
        started = time.perf_counter()
        cpu_started = time.process_time()
        memory_before, _ = _working_set_bytes()
        try:
            options = {
                "language": language,
                "beam_size": self.config.beam_size,
                "vad_filter": False,
                "condition_on_previous_text": False,
                "no_speech_threshold": self.config.no_speech_threshold,
                "log_prob_threshold": self.config.log_prob_threshold,
                "compression_ratio_threshold": self.config.compression_ratio_threshold,
            }
            if self.config.initial_prompt:
                options["initial_prompt"] = self.config.initial_prompt
            segments, info = self._model.transcribe(samples, **options)
            decoded_segments = list(segments)
            text = "".join(segment.text for segment in decoded_segments).strip()
            rejected_reason = None
            if not text and self.config.reject_empty_transcript:
                rejected_reason = "no-speech rejection" if not decoded_segments else "empty transcript"
            words = [word.casefold().strip(".,!?;:'\"()[]{}") for word in text.split()]
            words = [word for word in words if word]
            if (rejected_reason is None and len(words) >= 8
                    and len(set(words)) / len(words) < 0.35):
                rejected_reason = "repetitive transcript likely caused by background audio"
            elapsed = time.perf_counter() - started
            cpu_elapsed = time.process_time() - cpu_started
            memory_after, peak_memory = _working_set_bytes()
            return TranscriptionResult(
                text=text,
                language=getattr(info, "language", None),
                language_probability=getattr(info, "language_probability", None),
                processing_seconds=elapsed,
                audio_seconds=duration,
                real_time_factor=elapsed / duration if duration else 0.0,
                cpu_utilization_percent=100 * cpu_elapsed / elapsed if elapsed else 0.0,
                process_memory_before_bytes=memory_before,
                process_memory_after_bytes=memory_after,
                process_memory_peak_bytes=peak_memory,
                rejected_reason=rejected_reason,
                model_load_seconds=self.model_load_seconds,
            )
        except Exception as exc:
            raise STTError(f"Faster Whisper transcription failed: {exc}") from exc
