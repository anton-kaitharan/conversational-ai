"""Text-only interactive Santa conversation CLI."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Sequence

from .conversation import ConversationConfig, ConversationSession, SantaConversation
from .engine import CancellationToken, LLMConfig, LLMError, OllamaEngine
from .resources import require_memory


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Talk to local conversational Santa")
    parser.add_argument("--model", help="Ollama model name (defaults to SANTA_LLM_MODEL)")
    parser.add_argument("--endpoint", help="Ollama server base URL")
    parser.add_argument("--context", type=int, help="Context window tokens (default: 2048)")
    parser.add_argument("--max-tokens", type=int, help="Maximum generated tokens (default: 64)")
    parser.add_argument("--temperature", type=float, help="Sampling temperature (default: 0.7)")
    parser.add_argument("--timeout", type=float, help="Request timeout in seconds")
    return parser


def _metrics_line(metrics, first_sentence_seconds: float | None) -> str:
    def duration(value):
        return "n/a" if value is None else f"{value:.2f}s"

    def rate(value):
        return "n/a" if value is None else f"{value:.1f} tok/s"

    return (
        f"[LLM] load={duration(metrics.model_load_seconds)} "
        f"first-token={duration(metrics.first_token_seconds)} "
        f"first-sentence={duration(first_sentence_seconds)} "
        f"total={duration(metrics.total_seconds)} "
        f"prompt={rate(metrics.prompt_tokens_per_second)} "
        f"generation={rate(metrics.generation_tokens_per_second)} "
        f"tokens={metrics.prompt_tokens or 0}+{metrics.generated_tokens or 0}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        base = LLMConfig.from_environment()
        config = LLMConfig(
            endpoint=args.endpoint or base.endpoint,
            model=args.model or base.model,
            context_size=base.context_size if args.context is None else args.context,
            max_generated_tokens=base.max_generated_tokens if args.max_tokens is None else args.max_tokens,
            temperature=base.temperature if args.temperature is None else args.temperature,
            timeout_seconds=base.timeout_seconds if args.timeout is None else args.timeout,
            keep_alive=base.keep_alive,
        )
        engine = OllamaEngine(config)
        if not engine.check_model_available():
            print(
                f"Model {config.model!r} is not available in local Ollama at {config.endpoint}. "
                f"Pull it with `ollama pull {config.model}` first.",
                file=sys.stderr,
            )
            return 2
        minimum_memory = float(os.environ.get("SANTA_LLM_MIN_FREE_RAM_GIB", "2.5"))
        memory = require_memory(minimum_memory)
        print(
            f"RAM check passed: {memory.available_gib:.2f} GiB free of {memory.total_gib:.2f} GiB."
        )
    except (LLMError, ValueError) as exc:
        print(f"santa-chat: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"santa-chat: {exc}", file=sys.stderr)
        return 2

    session = ConversationSession(
        ConversationConfig.from_environment(
            context_size=config.context_size,
            max_generated_tokens=config.max_generated_tokens,
        )
    )
    santa = SantaConversation(engine, session)
    print(f"Local Santa ready using {config.model}. Type /reset for a new visitor or /exit to quit.")
    while True:
        try:
            visitor = input("\nVisitor: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            return 0
        if visitor.lower() in {"/exit", "/quit", "exit", "quit"}:
            print("Goodbye!")
            return 0
        if visitor.lower() == "/reset":
            santa.reset()
            print("[New conversation]")
            continue
        if not visitor:
            continue

        cancellation = CancellationToken()
        print("Santa: ", end="", flush=True)
        try:
            for event in santa.stream_turn(visitor, cancellation=cancellation):
                if event.cancelled:
                    print("\n[Generation cancelled]")
                    break
                if event.text:
                    print(event.text, end=" ", flush=True)
                if event.final:
                    print()
                    if event.metrics:
                        print(_metrics_line(event.metrics, event.first_sentence_seconds))
        except KeyboardInterrupt:
            cancellation.cancel()
            print("\n[Generation cancelled]")
        except (LLMError, ValueError) as exc:
            print("\n[Santa's local model is temporarily unavailable.]", file=sys.stderr)
            print(f"[LLM ERROR] {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
