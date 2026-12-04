"""Start the lightweight local Santa Control Center."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.dashboard.server import serve  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the local Santa Control Center")
    parser.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open-browser", action="store_true", help="Open the dashboard after the server binds")
    args = parser.parse_args()
    try:
        load_dotenv(ROOT / ".env")
        serve(args.host, args.port, open_browser=args.open_browser)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Dashboard could not start: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
