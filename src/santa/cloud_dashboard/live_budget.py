"""Durable live-scope reservation adapter; does not enable any network calls."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.stt.groq import billed_seconds


@dataclass(frozen=True)
class LiveSTTBudget:
    ledger: BudgetLedger
    allowance_id: str

    def reserve(self, seconds: float) -> str:
        billed = billed_seconds(seconds)
        return self.ledger.reserve(self.allowance_id, scope='live', provider='stt',
                                   input_units=math.ceil(seconds * 1000), output_units=billed)


class LiveLimits:
    """Adapter used only by explicitly authorized, isolated provider paths."""
    def __init__(self, ledger: BudgetLedger, allowances: dict[str, str]):
        if set(allowances) != {'stt', 'llm', 'tts'}:
            raise BudgetError('All live allowances are required')
        for provider, ident in allowances.items():
            status = ledger.status(ident)
            if status['scope'] != 'live' or status['provider'] != provider:
                raise BudgetError('Live allowance missing or mismatched')
        self.ledger = ledger
        self.allowances = dict(allowances)
        self.stt = LiveSTTBudget(ledger, allowances['stt'])

    def reserve_llm_values(self, input_bytes: int, output_tokens: int) -> str:
        return self.ledger.reserve(self.allowances['llm'], scope='live', provider='llm',
                                   input_units=input_bytes, output_units=output_tokens)

    def record_llm_usage(self, reservation_id: str, result) -> None:
        self.ledger.record_usage(reservation_id, input_tokens=getattr(result, 'input_tokens', None),
                                 output_tokens=getattr(result, 'output_tokens', None),
                                 reasoning_tokens=getattr(result, 'reasoning_tokens', None))

    def reserve_tts(self, text: str) -> str:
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
        return self.ledger.reserve(self.allowances['tts'], scope='live', provider='tts',
                                   input_units=len(text), output_units=len(text.encode('utf-8')))

    def status(self) -> dict:
        return {provider: self.ledger.status(ident) for provider, ident in self.allowances.items()}
