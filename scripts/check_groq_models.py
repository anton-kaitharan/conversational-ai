"""Read-only Groq model listing. No network access without --approve-live."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from santa.config import load_dotenv
from santa.stt.groq import MODEL, GroqSTTConfig, GroqSTTError, _open, sanitized_http_error

URL = "https://api.groq.com/openai/v1/models"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approve-live", action="store_true", help="Authorize one GET request")
    args = parser.parse_args()
    try:
        inherited = os.environ.pop("GROQ_API_KEY", None)
        try:
            load_dotenv(ROOT / ".env")
            dotenv_key = os.environ.pop("GROQ_API_KEY", None)
        finally:
            if inherited is not None:
                os.environ["GROQ_API_KEY"] = inherited
            elif "dotenv_key" in locals() and dotenv_key is not None:
                os.environ["GROQ_API_KEY"] = dotenv_key
        print(f".env key populated: {bool(dotenv_key)}")
        print(f"Inherited key present: {inherited is not None}")
        if inherited is not None and dotenv_key is not None:
            print(f"Inherited key matches .env: {inherited == dotenv_key}")
        config = GroqSTTConfig.from_environment()
        print(f"Expected model: {MODEL}")
        print("GET /openai/v1/models. Listing a model does not prove transcription permission.")
        if not args.approve_live:
            print("Dry run. No API request made.")
            return 0
        config.validate()
        request = urllib.request.Request(URL, method="GET", headers={"Authorization": f"Bearer {config.api_key}"})
        with _open(request, timeout=config.timeout) as response:
            status = response.status
            data = response.read(1_000_001)
        if len(data) > 1_000_000:
            raise ValueError
        payload = json.loads(data)
        entries = payload["data"]
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise ValueError
        print(f"HTTP status: {status}")
        for model in (MODEL, "openai/gpt-oss-20b"):
            print(f"{model} listed: {any(item.get('id') == model for item in entries)}")
        return 0
    except urllib.error.HTTPError as exc:
        print(sanitized_http_error(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, GroqSTTError):
        print("Unable to complete the model check. No retry made.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
