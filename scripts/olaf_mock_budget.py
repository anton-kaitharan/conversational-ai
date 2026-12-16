"""Explicitly authorize a mock-only operational allowance; never calls providers."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.cloud_dashboard.budget import BudgetError, BudgetLedger


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=ROOT / '.cache' / 'olaf-mock-budget.sqlite3')
    parser.add_argument('--provider', choices=('stt', 'llm', 'tts'), required=True)
    parser.add_argument('--requests', type=int, required=True)
    parser.add_argument('--input-units', type=int, required=True)
    parser.add_argument('--output-units', type=int, required=True)
    parser.add_argument('--confirm', action='store_true', help='Explicitly authorize these mock limits')
    args = parser.parse_args()
    try:
        ident = BudgetLedger(args.database).authorize(scope='mock', provider=args.provider,
            requests=args.requests, input_units=args.input_units, output_units=args.output_units,
            confirmed=args.confirm)
        print(f'Mock {args.provider} allowance created: {ident}')
        return 0
    except BudgetError as exc:
        print(f'Allowance not created: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__': raise SystemExit(main())
