"""Read-only live-provider configuration preflight; never constructs clients."""
from __future__ import annotations

import os
from typing import Mapping


def configuration_status(environ: Mapping[str, str] | None = None) -> dict[str, object]:
    env = os.environ if environ is None else environ
    expected = {'GROQ_STT_MODEL': 'whisper-large-v3-turbo',
                'GROQ_LLM_MODEL': 'openai/gpt-oss-20b',
                'FISH_MODEL_ID': 's3-pro-free',
                'FISH_VOICE_ID': '9008533e334c4452839ab9df2fe5a078'}
    return {'live_enabled': False,
            'credentials_present_in_process': {'groq': bool(env.get('GROQ_API_KEY', '').strip()),
                'fish': any(env.get(key, '').strip() for key in ('FISH_API_KEY', 'FISH_AUDIO_API_KEY'))},
            'allowed_configuration': all(env.get(k, v).strip() == v for k, v in expected.items()),
            'note': 'Process environment only; provider access and billing not checked.'}
