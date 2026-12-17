"""Mock-only durable budget adapter for the isolated coordinator."""
from __future__ import annotations

import secrets
import sqlite3

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from .contracts import BudgetCapability, BudgetExhausted, BudgetProvider, BudgetRequest, BudgetScope


class DurableMockBudget:
    """Use existing ledger reservations; never authorize a real transport."""

    def __init__(self, ledger: BudgetLedger, llm_allowance: str, tts_allowance: str,
                 *, final_llm_bytes: int, final_llm_tokens: int,
                 final_tts_chars: int, final_tts_bytes: int):
        self.ledger = ledger
        self.allowances = {BudgetProvider.LLM: llm_allowance, BudgetProvider.TTS: tts_allowance}
        self.bounds = {BudgetProvider.LLM: (final_llm_bytes, final_llm_tokens),
                       BudgetProvider.TTS: (final_tts_chars, final_tts_bytes)}
        if any(type(n) is not int or n <= 0 for pair in self.bounds.values() for n in pair):
            raise ValueError('Final response bounds must be positive integers')
        self._capabilities = {}

    async def protect(self, turn_id: str, generation: int) -> str:
        try:
            return self.ledger.protect_final(scope='mock', generation=generation, turn_id=turn_id,
                llm=(self.allowances[BudgetProvider.LLM], *self.bounds[BudgetProvider.LLM]),
                tts=(self.allowances[BudgetProvider.TTS], *self.bounds[BudgetProvider.TTS]))
        except BudgetError as exc:
            raise BudgetExhausted('final_capacity_unavailable') from exc

    def check_final_bounds(self, llm_usage, max_response_chars: int) -> None:
        if (llm_usage.input_bytes > self.bounds[BudgetProvider.LLM][0]
                or llm_usage.completion_tokens > self.bounds[BudgetProvider.LLM][1]
                or max_response_chars > self.bounds[BudgetProvider.TTS][0]
                or max_response_chars * 4 > self.bounds[BudgetProvider.TTS][1]):
            raise BudgetExhausted('configured_final_bounds_insufficient')

    async def release(self, protection: str, turn_id: str, generation: int) -> None:
        self.ledger.release_final(protection, generation=generation, turn_id=turn_id)

    def capacity_snapshot(self) -> dict[str, dict[str, int]]:
        """Numeric mock allowance and protected capacity in one SQLite snapshot."""
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN')
                result = {}
                exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='final_capacity'").fetchone()
                for provider, ident in self.allowances.items():
                    row = con.execute('SELECT max_requests-used_requests,max_input-used_input,max_output-used_output '
                                      'FROM allowances WHERE id=? AND scope=? AND provider=?',
                                      (ident, 'mock', provider.value)).fetchone()
                    if row is None:
                        raise BudgetError('Mock allowance missing')
                    held = (con.execute('SELECT COUNT(*),COALESCE(SUM(input_units),0),COALESCE(SUM(output_units),0) '
                            'FROM final_capacity WHERE allowance_id=? AND state=?', (ident, 'held')).fetchone()
                            if exists else (0, 0, 0))
                    result[provider.value] = dict(zip(('remaining_requests', 'remaining_input', 'remaining_output',
                        'protected_requests', 'protected_input', 'protected_output'), (*row, *held)))
                con.commit()
                return result
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Mock capacity snapshot unavailable') from None

    @staticmethod
    def _units(request: BudgetRequest) -> tuple[int, int]:
        if request.provider is BudgetProvider.LLM:
            return request.units.input_bytes, request.units.completion_tokens
        if request.provider is BudgetProvider.TTS:
            return request.units.characters, request.units.utf8_bytes
        raise BudgetExhausted('unsupported_mock_provider')

    async def reserve(self, request: BudgetRequest) -> BudgetCapability:
        if request.scope is not BudgetScope.MOCK:
            raise BudgetExhausted('durable_mock_cannot_authorize_live')
        try:
            inputs, outputs = self._units(request)
            self.ledger.reserve(self.allowances[request.provider], scope='mock',
                                provider=request.provider.value, input_units=inputs, output_units=outputs)
        except BudgetError as exc:
            raise BudgetExhausted('speculative_capacity_unavailable') from exc
        return self._issue(request)

    async def reserve_final(self, protection: str, generation: int,
                            request: BudgetRequest) -> BudgetCapability:
        if request.scope is not BudgetScope.MOCK:
            raise BudgetExhausted('durable_mock_cannot_authorize_live')
        try:
            inputs, outputs = self._units(request)
            self.ledger.convert_final(protection, generation=generation, turn_id=request.turn_id,
                provider=request.provider.value, input_units=inputs, output_units=outputs,
                payload=b'offline-fake-provider')
        except BudgetError as exc:
            raise BudgetExhausted('final_capacity_unavailable') from exc
        return self._issue(request)

    def _issue(self, request: BudgetRequest) -> BudgetCapability:
        cap = BudgetCapability(secrets.token_hex(24))
        self._capabilities[id(cap)] = (cap, request)
        return cap

    async def claim(self, capability: BudgetCapability, request: BudgetRequest) -> bool:
        item = self._capabilities.pop(id(capability), None)
        return item is not None and item[0] is capability and item[1] == request
