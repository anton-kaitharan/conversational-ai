"""Durable live-scope reservation adapter; does not enable any network calls."""
from __future__ import annotations

import math
import re
import json
from dataclasses import dataclass

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.stt.groq import billed_seconds


def stt_binding(wav: bytes, config, endpoint: str) -> bytes:
    metadata = {'endpoint': endpoint, 'model': config.model, 'language': config.language, 'prompt': config.prompt}
    return json.dumps(metadata, sort_keys=True, ensure_ascii=True).encode('utf-8') + b'\0' + wav


def fish_binding(text: str, voice: str, model: str, *, streaming: bool, endpoint: str) -> bytes:
    data = {'endpoint': endpoint, 'text': text, 'reference_id': voice, 'model': model,
            'format': 'pcm' if streaming else 'wav'}
    if streaming: data['sample_rate'] = 44100
    return json.dumps(data, sort_keys=True, ensure_ascii=True).encode('utf-8')


@dataclass(frozen=True)
class LiveSTTBudget:
    ledger: BudgetLedger
    allowance_id: str
    remote_enabled: bool = False

    def reserve(self, seconds: float) -> str:
        billed = billed_seconds(seconds)
        return self.ledger.reserve(self.allowance_id, scope='live', provider='stt',
                                   input_units=math.ceil(seconds * 1000), output_units=billed)

    def reserve_audio(self, wav: bytes, config, endpoint: str):
        from santa.stt.groq import audio_seconds
        seconds = audio_seconds(wav)
        return self.ledger.reserve_bound(self.allowance_id, provider='stt',
            input_units=math.ceil(seconds * 1000), output_units=billed_seconds(seconds),
            payload=stt_binding(wav, config, endpoint))


class LiveLimits:
    """Adapter used only by explicitly authorized, isolated provider paths."""
    def __init__(self, ledger: BudgetLedger, allowances: dict[str, str], *, remote_enabled: bool = False):
        if type(remote_enabled) is not bool:
            raise BudgetError('Invalid live execution setting')
        if set(allowances) != {'stt', 'llm', 'tts'}:
            raise BudgetError('All live allowances are required')
        for provider, ident in allowances.items():
            status = ledger.status(ident)
            if status['scope'] != 'live' or status['provider'] != provider:
                raise BudgetError('Live allowance missing or mismatched')
        self.ledger = ledger
        self.remote_enabled = remote_enabled
        self.allowances = dict(allowances)
        self.stt = LiveSTTBudget(ledger, allowances['stt'], remote_enabled)

    def reserve_llm_values(self, input_bytes: int, output_tokens: int) -> str:
        return self.ledger.reserve(self.allowances['llm'], scope='live', provider='llm',
                                   input_units=input_bytes, output_units=output_tokens)

    def reserve_llm_request(self, body: bytes, output_tokens: int, endpoint: str):
        if not isinstance(body, bytes) or not body:
            raise BudgetError('Invalid LLM request')
        try:
            payload = json.loads(body)
            if payload['model'] != 'openai/gpt-oss-20b' or payload['max_completion_tokens'] != output_tokens:
                raise BudgetError('LLM request and allowance do not match')
        except (KeyError, ValueError, TypeError):
            raise BudgetError('Invalid LLM request') from None
        return self.ledger.reserve_bound(self.allowances['llm'], provider='llm',
            input_units=len(body), output_units=output_tokens, payload=endpoint.encode('utf-8') + b'\0' + body)

    def record_llm_usage(self, reservation_id: str, result) -> None:
        self.ledger.record_usage(reservation_id, input_tokens=getattr(result, 'input_tokens', None),
                                 output_tokens=getattr(result, 'output_tokens', None),
                                 reasoning_tokens=getattr(result, 'reasoning_tokens', None))

    def reserve_tts(self, text: str) -> str:
        self._validate_tts(text)
        return self.ledger.reserve(self.allowances['tts'], scope='live', provider='tts',
                                   input_units=len(text), output_units=len(text.encode('utf-8')))

    def reserve_fish(self, text: str, voice: str, model: str, *, streaming: bool, endpoint: str):
        from santa.tts.fish_audio import VOICE_ID, MODEL_ID
        if voice != VOICE_ID or model != MODEL_ID:
            raise BudgetError('Unapproved Fish voice or model')
        self._validate_tts(text)
        return self.ledger.reserve_bound(self.allowances['tts'], provider='tts',
            input_units=len(text), output_units=len(text.encode('utf-8')),
            payload=fish_binding(text, voice, model, streaming=streaming, endpoint=endpoint))

    @staticmethod
    def _validate_tts(text: str) -> None:
        if not isinstance(text, str) or not text.strip():
            raise BudgetError('Invalid speech text')
        from santa.dialogue.policy import validate_response
        from santa.dialogue.groq import PROMPT
        normalized = ' '.join(text.casefold().split())
        prompt = ' '.join(PROMPT.casefold().split())
        disclosure = len(normalized) >= 45 and any(normalized[i:i + 45] in prompt for i in range(len(normalized) - 44))
        affiliation = re.search(r'\b(?:official(?:ly)?.{0,35}\bdisney|disney\b.{0,35}\bofficial(?:ly)?|official(?:ly)?\s+(?:licensed|product|character))\b', text, re.I)
        if not validate_response(text, max_words=160).accepted or disclosure or affiliation or '<think' in normalized or '</think' in normalized:
            raise BudgetError('Speech text did not pass validation')

    def status(self) -> dict:
        return {provider: self.ledger.status(ident) for provider, ident in self.allowances.items()}
