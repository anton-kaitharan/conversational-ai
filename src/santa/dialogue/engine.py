"""Standard-library Ollama chat client with local streaming and cancellation."""

from __future__ import annotations

import json
import http.client
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterator, Mapping, Protocol, Sequence
from urllib.parse import urlsplit


class LLMError(RuntimeError):
    """The local language model could not complete a request."""


class GenerationCancelled(LLMError):
    """Generation was cancelled by the caller."""


@dataclass(frozen=True)
class GenerationMetrics:
    total_seconds: float
    first_token_seconds: float | None
    model_load_seconds: float | None
    prompt_tokens: int | None
    prompt_eval_seconds: float | None
    prompt_tokens_per_second: float | None
    generated_tokens: int | None
    generation_seconds: float | None
    generation_tokens_per_second: float | None


@dataclass(frozen=True)
class StreamUpdate:
    text: str = ""
    metrics: GenerationMetrics | None = None


@dataclass(frozen=True)
class LLMConfig:
    endpoint: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:3b"
    context_size: int = 2048
    max_generated_tokens: int = 64
    temperature: float = 0.7
    timeout_seconds: float = 120.0
    keep_alive: str = "5m"

    @classmethod
    def from_environment(cls) -> "LLMConfig":
        return cls(
            endpoint=os.environ.get("SANTA_LLM_ENDPOINT", cls.endpoint).rstrip("/"),
            model=os.environ.get("SANTA_LLM_MODEL", cls.model),
            context_size=int(os.environ.get("SANTA_LLM_CONTEXT", "2048")),
            max_generated_tokens=int(os.environ.get("SANTA_LLM_MAX_TOKENS", "64")),
            temperature=float(os.environ.get("SANTA_LLM_TEMPERATURE", "0.7")),
            timeout_seconds=float(os.environ.get("SANTA_LLM_TIMEOUT", "120")),
            keep_alive=os.environ.get("SANTA_LLM_KEEP_ALIVE", "5m"),
        )

    def __post_init__(self) -> None:
        parsed = urlsplit(self.endpoint)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Ollama endpoint must be a localhost URL; remote inference is disabled")
        if not self.model.strip():
            raise ValueError("Ollama model name cannot be empty")
        if self.context_size < 256 or self.max_generated_tokens < 1:
            raise ValueError("context size must be at least 256 and max tokens must be positive")
        if not 0.0 <= self.temperature <= 2.0:
            raise ValueError("temperature must be between 0 and 2")
        if self.timeout_seconds <= 0:
            raise ValueError("request timeout must be positive")


class CancellationToken:
    """Thread-safe cancellation signal that can close an active local response."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: dict[int, Any] = {}
        self._next_key = 0

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            callbacks = tuple(self._callbacks.values())
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def add_callback(self, callback: Any) -> Any:
        with self._lock:
            if self.cancelled:
                callback()
                return lambda: None
            key = self._next_key
            self._next_key += 1
            self._callbacks[key] = callback

        def remove() -> None:
            with self._lock:
                self._callbacks.pop(key, None)

        return remove


class LLMEngine(Protocol):
    def check_model_available(self) -> bool: ...

    def stream_chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        cancellation: CancellationToken | None = None,
    ) -> Iterator[StreamUpdate]: ...


def _seconds(nanoseconds: Any) -> float | None:
    if not isinstance(nanoseconds, (int, float)) or nanoseconds < 0:
        return None
    return float(nanoseconds) / 1_000_000_000


def _rate(count: Any, seconds: float | None) -> float | None:
    if not isinstance(count, (int, float)) or seconds is None or seconds <= 0:
        return None
    return float(count) / seconds


class OllamaEngine:
    """Reusable streaming client for Ollama's local `/api/chat` endpoint."""

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_environment()

    def _open(self, request: urllib.request.Request):
        try:
            return urllib.request.urlopen(request, timeout=self.config.timeout_seconds)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise LLMError(f"Ollama returned HTTP {exc.code}: {body or exc.reason}") from exc
        except (urllib.error.URLError, OSError, socket.timeout) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise LLMError(f"Ollama request timed out after {self.config.timeout_seconds:g}s") from exc
            raise LLMError(
                f"Cannot reach local Ollama at {self.config.endpoint}: {reason}. "
                "Start Ollama and check the configured endpoint."
            ) from exc

    def list_models(self) -> tuple[str, ...]:
        request = urllib.request.Request(
            f"{self.config.endpoint}/api/tags", headers={"Accept": "application/json"}
        )
        with self._open(request) as response:
            try:
                payload = json.loads(response.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise LLMError("Ollama returned an invalid model list") from exc
        models = payload.get("models")
        if not isinstance(models, list):
            raise LLMError("Ollama model list did not contain a models array")
        return tuple(str(item.get("name", "")) for item in models if isinstance(item, dict))

    def check_model_available(self) -> bool:
        names = self.list_models()
        return self.config.model in names or any(
            name.split(":", 1)[0] == self.config.model.split(":", 1)[0]
            and (":" not in self.config.model or name.endswith(self.config.model.split(":", 1)[1]))
            for name in names
        )

    def unload(self) -> None:
        """Ask local Ollama to release this model before a memory-heavy fallback."""
        body = json.dumps({"model": self.config.model, "prompt": "", "stream": False,
                           "keep_alive": 0}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.config.endpoint}/api/generate", data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with self._open(request) as response:
            try:
                payload = json.loads(response.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise LLMError("Ollama returned an invalid model-unload response") from exc
        if payload.get("error"):
            raise LLMError(f"Ollama could not unload model: {payload['error']}")

    def stream_chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        cancellation: CancellationToken | None = None,
    ) -> Iterator[StreamUpdate]:
        token = cancellation or CancellationToken()
        if token.cancelled:
            raise GenerationCancelled("Generation was cancelled before it started")
        body = json.dumps(
            {
                "model": self.config.model,
                "messages": list(messages),
                "stream": True,
                "keep_alive": self.config.keep_alive,
                "options": {
                    "num_ctx": self.config.context_size,
                    "num_predict": self.config.max_generated_tokens,
                    "temperature": self.config.temperature,
                },
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.config.endpoint}/api/chat",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
            method="POST",
        )
        started = time.perf_counter()
        first_token: float | None = None
        response = self._open(request)
        remove_callback = token.add_callback(response.close)
        completed = False
        try:
            for raw_line in response:
                if time.perf_counter() - started > self.config.timeout_seconds:
                    raise LLMError(f"Ollama request timed out after {self.config.timeout_seconds:g}s")
                if token.cancelled:
                    raise GenerationCancelled("Generation was cancelled")
                if not raw_line.strip():
                    continue
                try:
                    payload = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise LLMError("Ollama returned malformed streaming JSON") from exc
                if not isinstance(payload, dict):
                    raise LLMError("Ollama returned a malformed streaming event")
                if payload.get("error"):
                    raise LLMError(f"Ollama generation failed: {payload['error']}")
                message = payload.get("message") or {}
                text = message.get("content", "") if isinstance(message, dict) else ""
                if text:
                    if first_token is None:
                        first_token = time.perf_counter() - started
                    yield StreamUpdate(text=str(text))
                if payload.get("done") is True:
                    total = time.perf_counter() - started
                    prompt_seconds = _seconds(payload.get("prompt_eval_duration"))
                    generation_seconds = _seconds(payload.get("eval_duration"))
                    metrics = GenerationMetrics(
                        total_seconds=_seconds(payload.get("total_duration")) or total,
                        first_token_seconds=first_token,
                        model_load_seconds=_seconds(payload.get("load_duration")),
                        prompt_tokens=payload.get("prompt_eval_count"),
                        prompt_eval_seconds=prompt_seconds,
                        prompt_tokens_per_second=_rate(payload.get("prompt_eval_count"), prompt_seconds),
                        generated_tokens=payload.get("eval_count"),
                        generation_seconds=generation_seconds,
                        generation_tokens_per_second=_rate(payload.get("eval_count"), generation_seconds),
                    )
                    completed = True
                    yield StreamUpdate(metrics=metrics)
                    return
            if token.cancelled:
                raise GenerationCancelled("Generation was cancelled")
            if not completed:
                raise LLMError("Ollama stream ended before a final response event")
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if token.cancelled:
                raise GenerationCancelled("Generation was cancelled") from exc
            if isinstance(exc, (socket.timeout, TimeoutError)):
                raise LLMError(f"Ollama request timed out after {self.config.timeout_seconds:g}s") from exc
            raise LLMError(f"Ollama stream failed: {exc}") from exc
        finally:
            remove_callback()
            response.close()
