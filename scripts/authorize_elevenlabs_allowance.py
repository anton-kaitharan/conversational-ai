"""Interactively authorize one additive, bounded ElevenLabs test allowance."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from santa.tts.request_budget import TTSBudgetError, create_additional_allowance


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Add one explicitly confirmed ElevenLabs test allowance without resetting historical usage"
    )
    parser.add_argument("--requests", type=int, required=True, help="Maximum TTS requests for this allowance")
    parser.add_argument("--characters", type=int, required=True, help="Maximum input characters for this allowance")
    args = parser.parse_args(argv)
    if args.requests < 1 or args.characters < 1:
        parser.error("--requests and --characters must both be positive")
    expected = f"AUTHORIZE {args.requests} REQUESTS {args.characters} CHARACTERS"
    print("This appends one persistent additional allowance. The historical ledger is preserved.")
    print("No automatic renewal or provider overage setting is changed.")
    print(f"To activate these limits, type exactly: {expected}")
    try:
        confirmation = input("> ").strip()
        if confirmation != expected:
            print("Allowance not activated; confirmation did not match.", file=sys.stderr)
            return 1
        record = create_additional_allowance(args.requests, args.characters, confirmed=True)
    except (EOFError, OSError, TTSBudgetError, ValueError) as exc:
        print(f"Allowance not activated: {exc}", file=sys.stderr)
        return 1
    print(f"Activated allowance {record['id']}: {args.requests} requests, {args.characters} characters.")
    print("This is an application test cap; it does not change or report the ElevenLabs account quota.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
