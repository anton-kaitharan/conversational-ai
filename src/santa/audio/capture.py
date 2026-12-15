"""Bounded, non-recording microphone capture for the local speech pipeline."""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from typing import Any, Iterator


class AudioCaptureError(RuntimeError):
    """A microphone could not be opened or stopped cleanly."""


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    host_api: str
    channels: int
    default_sample_rate: float
    supported_sample_rates: tuple[int, ...]


def list_input_devices() -> list[InputDevice]:
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise AudioCaptureError("SoundDevice is unavailable; install the approved audio dependencies") from exc
    host_apis = sd.query_hostapis()
    results = []
    for index, device in enumerate(sd.query_devices()):
        channels = int(device["max_input_channels"])
        if channels <= 0:
            continue
        supported = []
        for rate in (8_000, 16_000, 22_050, 32_000, 44_100, 48_000):
            try:
                sd.check_input_settings(device=index, channels=1, dtype="float32", samplerate=rate)
                supported.append(rate)
            except Exception:
                pass
        results.append(
            InputDevice(
                index=index,
                name=str(device["name"]),
                host_api=str(host_apis[int(device["hostapi"])]["name"]),
                channels=channels,
                default_sample_rate=float(device["default_samplerate"]),
                supported_sample_rates=tuple(supported),
            )
        )
    return results


def _choose_rate(sd: Any, device: int | str | None, preferred: int) -> int:
    try:
        sd.check_input_settings(device=device, channels=1, dtype="float32", samplerate=preferred)
        return preferred
    except Exception:
        details = sd.query_devices(device, "input")
        native = int(round(float(details["default_samplerate"])))
        try:
            sd.check_input_settings(device=device, channels=1, dtype="float32", samplerate=native)
        except Exception as exc:
            raise AudioCaptureError(
                f"Input device {device!r} does not support mono float32 capture at {preferred} Hz "
                f"or its reported default {native} Hz: {exc}"
            ) from exc
        return native


def resample_mono(samples: Any, source_rate: int, target_rate: int = 16_000) -> Any:
    """Convert mono float audio using NumPy interpolation without extra DSP packages."""

    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Sample rates must be positive")
    import numpy as np

    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    if source_rate == target_rate or mono.size == 0:
        return mono.copy()
    output_length = max(1, round(mono.size * target_rate / source_rate))
    filtered = mono
    if source_rate > target_rate and mono.size > 1:
        taps = 127
        offsets = np.arange(taps, dtype=np.float64) - (taps - 1) / 2
        cutoff = 0.45 * target_rate / source_rate
        kernel = 2 * cutoff * np.sinc(2 * cutoff * offsets)
        kernel *= np.blackman(taps)
        kernel /= kernel.sum()
        pad = taps // 2
        padded = np.pad(mono, (pad, pad), mode="reflect")
        filtered = np.convolve(padded, kernel, mode="valid").astype(np.float32)
    new_positions = np.arange(output_length, dtype=np.float64) * source_rate / target_rate
    return np.interp(new_positions, np.arange(filtered.size), filtered).astype(np.float32)


class MicrophoneCapture:
    """Capture into a bounded queue; callbacks only copy/enqueue, never run inference."""

    def __init__(
        self,
        *,
        device: int | str | None = None,
        target_rate: int = 16_000,
        block_size: int = 1024,
        queue_blocks: int = 32,
        gain: float = 1.0,
    ) -> None:
        if block_size <= 0 or queue_blocks <= 0:
            raise ValueError("block_size and queue_blocks must be positive")
        if not 0.1 <= gain <= 4.0:
            raise ValueError("microphone gain must be between 0.1 and 4.0")
        self.device = device
        self.target_rate = target_rate
        self.block_size = block_size
        self.gain = gain
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=queue_blocks)
        self._queue_guard = threading.Lock()
        self._stream: Any = None
        self._numpy: Any = None
        self._source_rate = 0
        self._channels = 1
        self._stopped = threading.Event()
        self._callback_error: str | None = None
        self.dropped_blocks = 0
        self.dropped_frames = 0

    @property
    def source_rate(self) -> int:
        return self._source_rate

    @property
    def channels(self) -> int:
        return self._channels

    def start(self) -> "MicrophoneCapture":
        if self._stream is not None:
            return self
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as exc:
            raise AudioCaptureError("SoundDevice and NumPy are required for microphone capture") from exc
        self._numpy = np
        self._source_rate = _choose_rate(sd, self.device, self.target_rate)
        stream = None
        try:
            info = sd.query_devices(self.device, "input")
            self._channels = 1 if int(info["max_input_channels"]) == 1 else min(2, int(info["max_input_channels"]))
            try:
                sd.check_input_settings(device=self.device, channels=self._channels,
                                        dtype="float32", samplerate=self._source_rate)
            except Exception:
                if self._channels != 1:
                    self._channels = 1
                    sd.check_input_settings(device=self.device, channels=1,
                                            dtype="float32", samplerate=self._source_rate)
                else:
                    raise
            stream = sd.InputStream(
                device=self.device,
                samplerate=self._source_rate,
                channels=self._channels,
                dtype="float32",
                blocksize=self.block_size,
                callback=self._callback,
                finished_callback=self._stopped.set,
            )
            self._stream = stream
            stream.start()
        except Exception as exc:
            self._stream = None
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            raise AudioCaptureError(
                f"Unable to open microphone {self.device!r} at {self._source_rate} Hz: {exc}. "
                "Check available devices with `python scripts/santa_stt.py list-mics`."
            ) from exc
        return self

    def _callback(self, indata: Any, _frames: int, _time_info: Any, status: Any) -> None:
        if status:
            self._callback_error = str(status)
        if not self._queue_guard.acquire(blocking=False):
            self.dropped_blocks += 1
            self.dropped_frames += _frames
            return
        try:
            try:
                self._queue.put_nowait(indata.copy())
            except queue.Full:
                self.dropped_blocks += 1
                self.dropped_frames += _frames
        finally:
            self._queue_guard.release()

    def read(self, timeout: float = 1.0) -> Any:
        processed, _raw, _diagnostics = self.read_with_diagnostics(timeout)
        return processed

    def read_with_diagnostics(self, timeout: float = 1.0) -> tuple[Any, Any, dict[str, float | int]]:
        """Return gained audio, pre-gain audio, and numeric capture diagnostics in memory."""
        if self._callback_error:
            error, self._callback_error = self._callback_error, None
            raise AudioCaptureError(f"Microphone stream reported an audio error: {error}")
        if self._stream is None:
            raise AudioCaptureError("Microphone capture is not running")
        try:
            block = self._queue.get(timeout=timeout)
        except queue.Empty as exc:
            if not self._stream.active:
                raise AudioCaptureError("Microphone stream stopped unexpectedly") from exc
            raise TimeoutError("No microphone audio arrived before the capture timeout") from exc
        channel_rms: list[float] = []
        mono_retention = 1.0
        if block.ndim == 2 and block.shape[1] > 1:
            channel_rms = [float(self._numpy.sqrt(self._numpy.mean(
                self._numpy.square(block[:, index], dtype=self._numpy.float64))))
                for index in range(block.shape[1])]
            channel_reference = float(self._numpy.sqrt(self._numpy.mean(
                self._numpy.square(block, dtype=self._numpy.float64))))
            block = block.mean(axis=1, dtype=self._numpy.float32)
            mixed_level = float(self._numpy.sqrt(self._numpy.mean(
                self._numpy.square(block, dtype=self._numpy.float64))))
            mono_retention = mixed_level / channel_reference if channel_reference > 1e-12 else 1.0
        else:
            block = block.reshape(-1)
        raw = resample_mono(block, self._source_rate, self.target_rate)
        converted = raw
        if self.gain != 1.0:
            converted = self._numpy.clip(converted * self.gain, -1.0, 1.0).astype(self._numpy.float32)
        count = int(converted.size)
        raw_rms = float(self._numpy.sqrt(self._numpy.mean(self._numpy.square(raw, dtype=self._numpy.float64)))) if count else 0.0
        rms = float(self._numpy.sqrt(self._numpy.mean(self._numpy.square(converted, dtype=self._numpy.float64)))) if count else 0.0
        raw_peak = float(self._numpy.max(self._numpy.abs(raw))) if count else 0.0
        peak = float(self._numpy.max(self._numpy.abs(converted))) if count else 0.0
        diagnostics: dict[str, float | int] = {
            "sample_count": count,
            "raw_rms": raw_rms,
            "raw_peak": raw_peak,
            "rms_after_gain": rms,
            "peak_after_gain": peak,
            "raw_clipping_percent": float(self._numpy.count_nonzero(self._numpy.abs(raw) >= 0.999) * 100 / count) if count else 0.0,
            "clipping_percent": float(self._numpy.count_nonzero(self._numpy.abs(converted) >= 0.999) * 100 / count) if count else 0.0,
            "channel_rms": channel_rms,
            "mono_retention": mono_retention,
        }
        return converted, raw, diagnostics

    def discard_pending(self) -> int:
        """Drop queued pre-playback blocks before listening resumes."""
        dropped = 0
        with self._queue_guard:
            while True:
                try:
                    self._queue.get_nowait()
                    dropped += 1
                except queue.Empty:
                    return dropped

    def pending_blocks(self) -> int:
        """Bounded snapshot for finishing an operator-controlled capture."""
        return self._queue.qsize()

    def blocks(self, timeout: float = 1.0) -> Iterator[Any]:
        while self._stream is not None and self._stream.active:
            try:
                yield self.read(timeout)
            except TimeoutError:
                continue

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def __enter__(self) -> "MicrophoneCapture":
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()
