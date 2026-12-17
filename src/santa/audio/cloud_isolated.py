"""Isolated LLM and TTS operations with bounded local cancellation."""

from __future__ import annotations

import multiprocessing
import threading
import time
from typing import Any

from santa.dialogue.groq import Config, PROMPT, Session, URL as LLM_URL, serialize_request
from santa.dialogue.policy import sanitize_visitor_text
from santa.tts.fish_audio import ENDPOINT as FISH_URL, FishAudioClient
from santa.stt.process_memory import sample_combined_mib


def _child(pipe, kind, config, text, history, binding=None, endpoint=None):
    try:
        import santa.dialogue.groq as groq_provider
        import santa.tts.fish_audio as fish_provider
        endpoint = endpoint or (LLM_URL if kind == 'llm' else FISH_URL)
        opener = None
        if binding is not None:
            from santa.cloud_dashboard.bound_transport import BoundOpener
            opener = BoundOpener(binding, kind, endpoint)
        if kind == "llm":
            groq_provider.URL = endpoint
            session = Session(config, opener=opener) if opener else Session(config)
            session.history = history
            result = session.respond(text)
            pipe.send(("ok", result, session.history))
        else:
            key, voice, model = config
            fish_provider.ENDPOINT = endpoint
            client = (FishAudioClient(key, voice_id=voice, model_id=model, opener=opener) if opener else
                      FishAudioClient(key, voice_id=voice, model_id=model))
            pipe.send(("ok", client.synthesize(text), None))
    except BaseException:
        try:
            pipe.send(("error", None, None))
        except (OSError, EOFError):
            pass
    finally:
        pipe.close()


class IsolatedCall:
    def __init__(self, timeout: float = 125) -> None:
        self.timeout = timeout
        self._lock = threading.Lock()
        self._ctx = multiprocessing.get_context("spawn")
        self._previous = None
        self.peak_combined_mib: float | None = None

    def cancel_active(self) -> None:
        process = self._previous
        if process is not None:
            try:
                if process.pid is not None and process.is_alive():
                    process.terminate()
            except (OSError, ValueError, AssertionError):
                pass

    def run(self, kind: str, config: Any, text: str, history: list, cancel: threading.Event, binding=None, endpoint=None):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Provider worker is still active")
        parent = child = process = None
        try:
            if self._previous is not None:
                if self._previous.is_alive():
                    raise RuntimeError("Previous provider worker is still active")
                self._previous.close()
                self._previous = None
            if cancel.is_set():
                raise RuntimeError("Request cancelled")
            parent, child = self._ctx.Pipe(duplex=False)
            process = self._ctx.Process(target=_child, args=(child, kind, config, text, history, binding, endpoint))
            process.daemon = True
            self._previous = process
            process.start()
            child.close()
            child = None
            deadline = time.monotonic() + self.timeout
            self.peak_combined_mib = None
            next_sample = 0.0
            while True:
                if time.monotonic() >= next_sample:
                    memory = sample_combined_mib(process.pid)
                    if memory is not None:
                        self.peak_combined_mib = max(self.peak_combined_mib or 0, memory)
                    next_sample = time.monotonic() + 0.2
                if cancel.is_set():
                    raise RuntimeError("Request cancelled")
                if time.monotonic() >= deadline:
                    raise RuntimeError("Provider timed out")
                if parent.poll(0.02):
                    kind_result, result, new_history = parent.recv()
                    if cancel.is_set():
                        raise RuntimeError("Request cancelled")
                    if kind_result != "ok":
                        raise RuntimeError("Provider request failed")
                    return result, new_history
                if not process.is_alive():
                    raise RuntimeError("Provider worker exited")
        finally:
            if parent is not None: parent.close()
            if child is not None: child.close()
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
            self._lock.release()


class IsolatedLLM:
    def __init__(self, config: Config, limits, *, inactivity_seconds: float = 300, endpoint: str = LLM_URL) -> None:
        config.validate()
        self.config, self.limits, self.inactivity_seconds = config, limits, inactivity_seconds
        self.endpoint = endpoint
        self._worker, self._lock = IsolatedCall(), threading.RLock()
        self._submission_lock = threading.Lock()
        self._history = []
        self._revision = 0
        self._last = None

    def reset(self) -> None:
        with self._lock:
            self._revision += 1
            self._history = []
            self._last = None

    def cancel_active(self) -> None:
        self._worker.cancel_active()

    def respond(self, text: str, *, cancel: threading.Event):
        if not self._submission_lock.acquire(blocking=False):
            raise RuntimeError('LLM request already active')
        try:
            return self._respond(text, cancel=cancel)
        finally:
            self._submission_lock.release()

    def _respond(self, text: str, *, cancel: threading.Event):
        if cancel.is_set():
            raise RuntimeError('Request cancelled')
        text = sanitize_visitor_text(text.strip())
        if not text or len(text) > 2000:
            raise ValueError("Invalid visitor text")
        with self._lock:
            if self._last is not None and time.monotonic() - self._last >= self.inactivity_seconds:
                self.reset()
            history, revision = list(self._history), self._revision
        messages = [{"role": "system", "content": PROMPT}, *history, {"role": "user", "content": text}]
        if cancel.is_set():
            raise RuntimeError('Request cancelled')
        body = serialize_request(self.config, messages)
        reserve_request = getattr(self.limits, 'reserve_llm_request', None)
        if callable(reserve_request):
            capability = reserve_request(body, self.config.max_completion_tokens, self.endpoint)
            binding = (str(self.limits.ledger.path), capability, self.limits.ledger.timeout_seconds,
                       self.limits.remote_enabled)
            reservation = capability.reservation_id
        else:
            reservation = self.limits.reserve_llm_values(len(body), self.config.max_completion_tokens)
            binding = None
        result, updated = self._worker.run("llm", self.config, text, history, cancel, binding, self.endpoint)
        record = getattr(self.limits, 'record_llm_usage', None)
        if callable(record) and reservation is not None:
            record(reservation, result)
        with self._lock:
            if revision != self._revision or cancel.is_set():
                raise RuntimeError("Request cancelled")
            self._history = updated
            self._last = time.monotonic()
        return result


class IsolatedFish:
    def __init__(self, key: str, voice: str, model: str, limits, *, endpoint: str = FISH_URL) -> None:
        FishAudioClient(key, voice_id=voice, model_id=model)
        self._config, self._worker, self.limits = (key, voice, model), IsolatedCall(), limits
        self.endpoint = endpoint
        self._submission_lock = threading.Lock()

    def cancel_active(self) -> None:
        self._worker.cancel_active()

    def synthesize(self, text: str, *, cancel: threading.Event):
        if not self._submission_lock.acquire(blocking=False):
            raise RuntimeError('TTS request already active')
        try:
            if cancel.is_set():
                raise RuntimeError("Request cancelled")
            reserve_fish = getattr(self.limits, 'reserve_fish', None)
            if callable(reserve_fish):
                capability = reserve_fish(text, self._config[1], self._config[2], streaming=False, endpoint=self.endpoint)
                binding = (str(self.limits.ledger.path), capability, self.limits.ledger.timeout_seconds,
                           self.limits.remote_enabled)
            else:
                self.limits.reserve_tts(text)
                binding = None
            result, _ = self._worker.run("tts", self._config, text, [], cancel, binding, self.endpoint)
            return result
        finally:
            self._submission_lock.release()
