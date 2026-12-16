"""Record an explicitly approved bounded live allowance; network stays disabled."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.cloud_dashboard.budget import BudgetError, BudgetLedger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--provider', required=True, choices=('stt', 'llm', 'tts'))
    parser.add_argument('--requests', required=True, type=int)
    parser.add_argument('--input-units', required=True, type=int)
    parser.add_argument('--output-units', required=True, type=int)
    args = parser.parse_args()
    print('Units: STT input milliseconds/output billable seconds; LLM input serialized bytes/output tokens; '
          'TTS input characters/output UTF-8 bytes.')
    try:
        ident = BudgetLedger(args.database).authorize_live_interactive(
            provider=args.provider, requests=args.requests, input_units=args.input_units,
            output_units=args.output_units)
    except (BudgetError, ValueError) as exc:
        print(f'Authorization failed: {exc}', file=sys.stderr)
        return 1
    print(f'Allowance created: {ident}. Live requests remain disabled.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
