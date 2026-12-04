"""Bounded in-memory session management and guarded streamed Santa turns."""

from __future__ import annotations

import re
import os
import time
import threading
from difflib import SequenceMatcher
from dataclasses import dataclass
from typing import Iterator

from .engine import (
    CancellationToken,
    GenerationCancelled,
    GenerationMetrics,
    LLMEngine,
    LLMError,
)
from .policy import ERROR_FALLBACK, SAFE_FALLBACK, SYSTEM_PROMPT, sanitize_visitor_text, validate_response


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_REPEAT_REPLIES = (
    "I may have said that already! What else is on your Christmas mind?",
    "Let's try a new bit of Christmas cheer. What would you like to tell me?",
    "I want to hear something new from you. What has made you smile lately?",
)


def _avoid_recent_repeat(sentence: str, history: list[dict[str, str]]) -> str:
    """Replace highly repetitive answers using only recent in-memory assistant turns."""
    normalized = " ".join(sentence.casefold().split())
    previous = [item["content"] for item in history if item.get("role") == "assistant"][-3:]
    if any(SequenceMatcher(None, normalized, " ".join(value.casefold().split())).ratio() >= 0.88
           for value in previous):
        return _REPEAT_REPLIES[len(previous) % len(_REPEAT_REPLIES)]
    return sentence


@dataclass(frozen=True)
class ConversationConfig:
    context_size: int = 2048
    max_generated_tokens: int = 64
    max_history_turns: int = 8
    inactivity_timeout_seconds: float = 300.0

    @classmethod
    def from_environment(
        cls, *, context_size: int = 2048, max_generated_tokens: int = 64
    ) -> "ConversationConfig":
        return cls(
            context_size=context_size,
            max_generated_tokens=max_generated_tokens,
            max_history_turns=int(os.environ.get("SANTA_LLM_MAX_HISTORY_TURNS", "8")),
            inactivity_timeout_seconds=float(os.environ.get("SANTA_LLM_INACTIVITY_TIMEOUT", "300")),
        )

    def __post_init__(self) -> None:
        if self.context_size < 256 or self.max_generated_tokens < 1:
            raise ValueError("context size must be at least 256 and max tokens must be positive")
        if self.max_history_turns < 1 or self.inactivity_timeout_seconds <= 0:
            raise ValueError("history turns and inactivity timeout must be positive")

    @property
    def history_char_limit(self) -> int:
        # Conservative English estimate: four characters per token, reserving room for
        # the system prompt, current visitor message, and generated answer.
        system_token_estimate = (len(SYSTEM_PROMPT) + 3) // 4
        reserved_tokens = system_token_estimate + self.max_generated_tokens + 32
        return max(64, (self.context_size - reserved_tokens) * 4)


@dataclass(frozen=True)
class ConversationEvent:
    text: str = ""
    metrics: GenerationMetrics | None = None
    final: bool = False
    cancelled: bool = False
    used_fallback: bool = False
    first_sentence_seconds: float | None = None


class ConversationSession:
    """A non-persistent conversation with bounded history and inactivity reset."""

    def __init__(self, config: ConversationConfig | None = None) -> None:
        self.config = config or ConversationConfig()
        self.history: list[dict[str, str]] = []
        self.last_activity: float | None = None
        self.revision = 0
        self._lock = threading.RLock()

    def reset(self) -> None:
        with self._lock:
            self.revision += 1
            self.history.clear()
            self.last_activity = None

    def prepare_turn(
        self, visitor_text: str, *, now: float | None = None, with_revision: bool = False,
    ) -> tuple[list[dict[str, str]], str] | tuple[list[dict[str, str]], str, int]:
        current_time = time.monotonic() if now is None else now
        with self._lock:
            if self.last_activity is not None and current_time - self.last_activity >= self.config.inactivity_timeout_seconds:
                self.reset()
            revision = self.revision
            clean_text = sanitize_visitor_text(visitor_text.strip())
            if not clean_text:
                raise ValueError("Visitor text cannot be empty")
            limit = self.config.history_char_limit
            if len(clean_text) > limit:
                clean_text = "[Earlier visitor text omitted.] " + clean_text[-(limit - 32):]

            kept = list(self.history)
            history_chars = sum(len(item["content"]) for item in kept)
            # Drop complete oldest turns, never leave an orphan assistant message.
            while kept and (
                history_chars + len(clean_text) > limit
                or len(kept) // 2 >= self.config.max_history_turns
            ):
                removed = kept[:2] if len(kept) >= 2 else kept[:1]
                history_chars -= sum(len(item["content"]) for item in removed)
                kept = kept[len(removed):]
            self.history = kept
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                *[dict(item) for item in kept],
                {"role": "user", "content": clean_text},
            ]
            if with_revision:
                return messages, clean_text, revision
            return messages, clean_text

    def complete_turn(self, visitor_text: str, assistant_text: str, *, now: float | None = None,
                      expected_revision: int | None = None) -> bool:
        with self._lock:
            if expected_revision is not None and expected_revision != self.revision:
                return False
            self.history.extend(
                ({"role": "user", "content": visitor_text}, {"role": "assistant", "content": assistant_text})
            )
            max_messages = self.config.max_history_turns * 2
            if len(self.history) > max_messages:
                self.history = self.history[-max_messages:]
            self.last_activity = time.monotonic() if now is None else now
            return True


class SantaConversation:
    """Orchestrate one LLM engine with an in-memory session and output guard."""

    def __init__(self, engine: LLMEngine, session: ConversationSession | None = None) -> None:
        self.engine = engine
        self.session = session or ConversationSession()
        self._active_lock = threading.RLock()
        self._active_cancellation: CancellationToken | None = None

    def reset(self) -> None:
        with self._active_lock:
            if self._active_cancellation is not None:
                self._active_cancellation.cancel()
        self.session.reset()

    def stream_turn(
        self,
        visitor_text: str,
        *,
        cancellation: CancellationToken | None = None,
    ) -> Iterator[ConversationEvent]:
        messages, clean_visitor, revision = self.session.prepare_turn(visitor_text, with_revision=True)
        token = cancellation or CancellationToken()
        with self._active_lock:
            self._active_cancellation = token
            if revision != self.session.revision:
                token.cancel()
        started = time.perf_counter()
        raw_parts: list[str] = []
        displayed_parts: list[str] = []
        pending = ""
        metrics: GenerationMetrics | None = None
        first_sentence_seconds: float | None = None
        used_fallback = False
        updates = self.engine.stream_chat(messages, cancellation=token)
        try:
            for update in updates:
                if token.cancelled:
                    raise GenerationCancelled("Generation was cancelled")
                if update.metrics is not None:
                    metrics = update.metrics
                if not update.text:
                    continue
                raw_parts.append(update.text)
                pending += update.text
                while True:
                    match = _SENTENCE_END.search(pending)
                    if match is None:
                        break
                    sentence = pending[:match.start() + 1].strip()
                    pending = pending[match.end():]
                    validation = validate_response(sentence, max_words=32)
                    if not validation.accepted:
                        token.cancel()
                        used_fallback = True
                        sentence = SAFE_FALLBACK
                        pending = ""
                        displayed_parts.append(sentence)
                        first_sentence_seconds = first_sentence_seconds or time.perf_counter() - started
                        yield ConversationEvent(text=sentence, used_fallback=True)
                        break
                    natural_sentence = _avoid_recent_repeat(validation.text, self.session.history)
                    displayed_parts.append(natural_sentence)
                    first_sentence_seconds = first_sentence_seconds or time.perf_counter() - started
                    yield ConversationEvent(text=natural_sentence)
                if used_fallback:
                    break
            if token.cancelled and not used_fallback:
                yield ConversationEvent(final=True, cancelled=True, metrics=metrics)
                return
        except GenerationCancelled:
            yield ConversationEvent(final=True, cancelled=True, metrics=metrics)
            return
        except LLMError:
            if not displayed_parts:
                displayed_parts = [ERROR_FALLBACK]
                used_fallback = True
                yield ConversationEvent(text=ERROR_FALLBACK, used_fallback=True)
            else:
                displayed_parts.append(ERROR_FALLBACK)
                used_fallback = True
                yield ConversationEvent(text=ERROR_FALLBACK, used_fallback=True)
        finally:
            close = getattr(updates, "close", None)
            if close:
                close()
            with self._active_lock:
                if self._active_cancellation is token:
                    self._active_cancellation = None

        if not used_fallback:
            trailing = pending.strip()
            if trailing:
                validation = validate_response(trailing, max_words=32)
                if validation.accepted:
                    natural_sentence = _avoid_recent_repeat(validation.text, self.session.history)
                    displayed_parts.append(natural_sentence)
                    first_sentence_seconds = first_sentence_seconds or time.perf_counter() - started
                    yield ConversationEvent(text=natural_sentence)
                else:
                    displayed_parts = [SAFE_FALLBACK]
                    used_fallback = True
                    yield ConversationEvent(text=SAFE_FALLBACK, used_fallback=True)
            whole = validate_response(" ".join(raw_parts))
            if not whole.accepted and not used_fallback:
                displayed_parts = [SAFE_FALLBACK]
                used_fallback = True
                yield ConversationEvent(text=SAFE_FALLBACK, used_fallback=True)
        final_text = " ".join(displayed_parts).strip()
        if token.cancelled or revision != self.session.revision:
            yield ConversationEvent(final=True, cancelled=True, metrics=metrics)
            return
        if final_text and not self.session.complete_turn(
            clean_visitor, final_text, expected_revision=revision
        ):
            yield ConversationEvent(final=True, cancelled=True, metrics=metrics)
            return
        yield ConversationEvent(
            metrics=metrics,
            final=True,
            used_fallback=used_fallback,
            first_sentence_seconds=first_sentence_seconds,
        )
