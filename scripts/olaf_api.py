"""Run the mock-only localhost Olaf dashboard API."""
import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

if __name__ == '__main__':
    import uvicorn
    from santa.cloud_dashboard.api import create_app
    from santa.cloud_dashboard.budget import BudgetLedger
    from santa.cloud_dashboard.controller import SessionController
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mock-budget-db', type=Path)
    for name in ('stt', 'llm', 'tts'):
        parser.add_argument(f'--mock-{name}-allowance')
    args = parser.parse_args()
    ids = {name: getattr(args, f'mock_{name}_allowance') for name in ('stt', 'llm', 'tts')}
    if bool(args.mock_budget_db) != all(ids.values()) or (not args.mock_budget_db and any(ids.values())):
        parser.error('Provide a mock budget database and all three allowance IDs together')
    control = SessionController(mock_ledger=BudgetLedger(args.mock_budget_db) if args.mock_budget_db else None,
                                mock_allowances=ids if args.mock_budget_db else None)
    uvicorn.run(create_app(control), host='127.0.0.1', port=8766, log_level='warning')
