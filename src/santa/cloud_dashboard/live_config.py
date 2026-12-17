"""Read-only live-provider configuration preflight; never constructs clients."""
from __future__ import annotations

import os
from typing import Mapping


def configuration_status(environ: Mapping[str, str] | None = None) -> dict[str, object]:
    if environ is None:
        # The dashboard's mock-default launch does not otherwise need provider
        # configuration, but its operator panel should still report sanitized
        # presence status from the project .env file. Loading never prints or
        # returns values and does not construct a provider or submit a request.
        from santa.config import load_dotenv
        load_dotenv()
        env = os.environ
    else:
        env = environ
    expected = {'GROQ_STT_MODEL': 'whisper-large-v3-turbo',
                'GROQ_LLM_MODEL': 'openai/gpt-oss-20b',
                'FISH_MODEL_ID': 's3-pro-free',
                'FISH_VOICE_ID': '9008533e334c4452839ab9df2fe5a078'}
    return {'live_enabled': False,
            'credentials_present_in_process': {'groq': bool(env.get('GROQ_API_KEY', '').strip()),
                'fish': any(env.get(key, '').strip() for key in ('FISH_API_KEY', 'FISH_AUDIO_API_KEY'))},
            'allowed_configuration': all(env.get(k, v).strip() == v for k, v in expected.items()),
            'note': 'Configuration presence only; provider access and billing not checked.'}
