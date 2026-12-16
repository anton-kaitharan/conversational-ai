"""Bounded process-isolated STT requests with active cancellation.

The worker owns only one request and no application resources. Terminating it
closes its sockets at the OS level; it cannot undo provider processing.
"""

from __future__ import annotations

import multiprocessing
import threading
import time
from multiprocessing.connection import Connection
from urllib.parse import urlsplit

from santa.stt.groq import Budget, GroqSTT, GroqSTTConfig, GroqSTTError, Transcription, audio_seconds
from santa.stt.process_memory import sample_combined_mib


def _request_process(sender: Connection, config: GroqSTTConfig, wav: bytes, endpoint: str,
                     binding=None) -> None:
    try:
        if binding is not None:
            from pathlib import Path
            from santa.cloud_dashboard.budget import BudgetLedger
            from santa.cloud_dashboard.live_budget import stt_binding
            ledger_path, capability, timeout = binding
            BudgetLedger(Path(ledger_path), timeout_seconds=timeout).claim_bound(
                capability, provider='stt', payload=stt_binding(wav, config, endpoint))
        import santa.stt.groq as provider
        provider.ENDPOINT = endpoint
        duration = audio_seconds(wav)
        result = GroqSTT(config, Budget(1, duration + 0.001, 60)).transcribe(wav)
        sender.send(("ok", result))
    except BaseException:
        # Never serialize exception messages that could contain credentials.
        try:
            sender.send(("error", None))
        except (OSError, EOFError):
            pass
    finally:
        sender.close()


class CancellableSTTWorker:
    """One owned child at a time, including during cancellation and cleanup."""

    def __init__(self, config: GroqSTTConfig, budget: Budget, *,
                 total_timeout: float = 45.0, endpoint: str = "https://api.groq.com/openai/v1/audio/transcriptions") -> None:
        config.validate()
        parsed = urlsplit(endpoint)
        if endpoint != "https://api.groq.com/openai/v1/audio/transcriptions" and not (
                parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1", "localhost")):
            raise ValueError("Only Groq HTTPS and local test endpoints are permitted")
        if not 1 <= total_timeout <= 180:
            raise ValueError("Total timeout must be between 1 and 180 seconds")
        self.config, self.budget, self.total_timeout, self.endpoint = config, budget, total_timeout, endpoint
        self._lock = threading.Lock()
        self._process: multiprocessing.Process | None = None
        self._ctx = multiprocessing.get_context("spawn")
        self.peak_combined_mib: float | None = None

    def cancel_active(self) -> None:
        process = self._process
        if process is not None:
            try:
                if process.pid is not None and process.is_alive():
                    process.terminate()
            except (OSError, ValueError, AssertionError):
                pass

    def transcribe(self, wav: bytes, *, cancel: threading.Event) -> Transcription:
        if not self._lock.acquire(blocking=False):
            raise GroqSTTError("An STT worker is already active or cleaning up")
        parent = child = None
        process = None
        try:
            if self._process is not None:
                if self._process.is_alive():
                    raise GroqSTTError("Previous STT worker has not exited")
                self._process.close()
                self._process = None
            if cancel.is_set():
                raise GroqSTTError("Transcription cancelled")
            duration = audio_seconds(wav)
            reserve_audio = getattr(self.budget, 'reserve_audio', None)
            if callable(reserve_audio):
                capability = reserve_audio(wav, self.config, self.endpoint)
                binding = (str(self.budget.ledger.path), capability, self.budget.ledger.timeout_seconds)
            else:
                self.budget.reserve(duration)
                binding = None
            parent, child = self._ctx.Pipe(duplex=False)
            process = self._ctx.Process(target=_request_process, args=(child, self.config, wav, self.endpoint, binding),
                                        name="cloud-stt-request")
            process.daemon = True
            self._process = process
            process.start()
            child.close()
            child = None
            deadline = time.monotonic() + self.total_timeout
            self.peak_combined_mib = None
            next_sample = 0.0
            while True:
                if time.monotonic() >= next_sample:
                    memory = sample_combined_mib(process.pid)
                    if memory is not None:
                        self.peak_combined_mib = max(self.peak_combined_mib or 0, memory)
                    next_sample = time.monotonic() + 0.2
                if cancel.is_set():
                    raise GroqSTTError("Transcription cancelled")
                if time.monotonic() >= deadline:
                    raise GroqSTTError("STT worker exceeded total timeout")
                if parent.poll(0.02):
                    try:
                        kind, payload = parent.recv()
                    except (EOFError, OSError):
                        raise GroqSTTError("STT worker exited without a result") from None
                    if cancel.is_set():
                        raise GroqSTTError("Transcription cancelled")
                    if kind != "ok" or not isinstance(payload, Transcription):
                        raise GroqSTTError("STT request failed in isolated worker")
                    return payload
                if not process.is_alive():
                    raise GroqSTTError("STT worker exited without a result")
        except (OSError, EOFError):
            raise GroqSTTError("Unable to start or communicate with STT worker") from None
        finally:
            if child is not None:
                child.close()
            if parent is not None:
                parent.close()
            if process is not None and process.pid is not None:
                if process.is_alive():
                    process.terminate()
                process.join(timeout=1)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1)
                if not process.is_alive():
                    process.close()
                    self._process = None
            elif process is not None:
                self._process = None
            self._lock.release()
