"""Durable, atomic numeric provider allowances; no conversation content is stored."""
from __future__ import annotations

import sqlite3
import math
import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

_LIVE_CONSENT = object()


class BudgetError(RuntimeError):
    """Budget unavailable, invalid, or exhausted; provider calls must not proceed."""


@dataclass(frozen=True)
class RequestCapability:
    """One-use, payload-bound capability; key material is never persisted."""
    reservation_id: str
    secret: bytes = field(repr=False)


def capability_digest(capability: RequestCapability, provider: str, payload: bytes) -> bytes:
    """Shared keyed request binding; the caller enforces its own scope."""
    if (not isinstance(capability, RequestCapability) or not isinstance(capability.secret, bytes)
            or len(capability.secret) != 32 or provider not in ('stt', 'llm', 'tts')
            or not isinstance(payload, bytes) or not payload or len(payload) > 20 * 1024 * 1024):
        raise BudgetError('Invalid request capability binding')
    return hmac.new(capability.secret, provider.encode('ascii') + b'\0' + payload, hashlib.sha256).digest()


class BudgetLedger:
    """Explicit allowance IDs, immutable limits, and append-only reservations."""
    def __init__(self, path: Path, *, timeout_seconds: float = 5.0):
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or not .01 <= timeout_seconds <= 30:
            raise ValueError('Ledger timeout must be between 0.01 and 30 seconds')
        self.path = Path(path)
        self.timeout_seconds = float(timeout_seconds)

    def _open(self) -> sqlite3.Connection:
        if not self.path.is_file():
            raise BudgetError('No authorized allowance ledger exists')
        try:
            connection = sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw', uri=True, timeout=self.timeout_seconds,
                                         isolation_level=None)
            connection.execute('PRAGMA foreign_keys=ON')
            return connection
        except sqlite3.Error:
            raise BudgetError('Allowance ledger unavailable') from None

    def authorize(self, *, scope: str, provider: str, requests: int, input_units: int,
                  output_units: int, confirmed: bool = False, _consent=None) -> str:
        if scope == 'live' and _consent is not _LIVE_CONSENT:
            raise BudgetError('Live allowances require interactive operator consent')
        if confirmed is not True:
            raise BudgetError('Explicit operator authorization is required')
        if scope not in ('mock', 'live') or provider not in ('stt', 'llm', 'tts'):
            raise BudgetError('Invalid allowance type')
        if any(type(v) is not int or v < 0 or v > 10**12 for v in (requests, input_units, output_units)) or requests < 1:
            raise BudgetError('Invalid allowance limits')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            con = sqlite3.connect(self.path, timeout=self.timeout_seconds, isolation_level=None)
            try:
                con.execute('PRAGMA foreign_keys=ON')
                con.execute('BEGIN IMMEDIATE')
                con.execute('CREATE TABLE IF NOT EXISTS allowances (id TEXT PRIMARY KEY, scope TEXT NOT NULL, '
                            'provider TEXT NOT NULL, max_requests INTEGER NOT NULL, max_input INTEGER NOT NULL, '
                            'max_output INTEGER NOT NULL, used_requests INTEGER NOT NULL DEFAULT 0, '
                            'used_input INTEGER NOT NULL DEFAULT 0, used_output INTEGER NOT NULL DEFAULT 0, '
                            'created_unix INTEGER NOT NULL)')
                con.execute('CREATE TABLE IF NOT EXISTS reservations (id TEXT PRIMARY KEY, allowance_id TEXT NOT NULL '
                            'REFERENCES allowances(id), input_units INTEGER NOT NULL, output_units INTEGER NOT NULL, '
                            'created_unix INTEGER NOT NULL)')
                ident = uuid.uuid4().hex
                con.execute('INSERT INTO allowances (id,scope,provider,max_requests,max_input,max_output,created_unix) '
                            'VALUES (?,?,?,?,?,?,?)', (ident, scope, provider, requests, input_units, output_units, int(time.time())))
                con.commit()
                return ident
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Could not create allowance') from None

    def authorize_live_interactive(self, *, provider: str, requests: int,
                                   input_units: int, output_units: int) -> str:
        """Display exact limits and require a deliberate interactive confirmation."""
        import sys
        if provider not in ('stt', 'llm', 'tts') or any(
            type(v) is not int or v < 0 or v > 10**12 for v in (requests, input_units, output_units)
        ) or requests < 1:
            raise BudgetError('Invalid allowance limits')
        if not sys.stdin.isatty():
            raise BudgetError('Live consent requires an interactive terminal')
        print(f'LIVE allowance: {provider}; requests={requests}; input={input_units}; output={output_units}')
        print('Application limits are not provider billing limits. Live execution remains disabled.')
        try:
            answer = input('Type AUTHORIZE LIVE to approve these exact limits: ')
        except (EOFError, KeyboardInterrupt):
            raise BudgetError('Live allowance not authorized') from None
        if answer != 'AUTHORIZE LIVE':
            raise BudgetError('Live allowance not authorized')
        return self.authorize(scope='live', provider=provider, requests=requests,
                              input_units=input_units, output_units=output_units,
                              confirmed=True, _consent=_LIVE_CONSENT)

    def reserve(self, ident: str, *, scope: str, provider: str, input_units: int, output_units: int) -> str:
        if not isinstance(ident, str) or len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
            raise BudgetError('Invalid allowance')
        if scope not in ('mock', 'live') or provider not in ('stt', 'llm', 'tts'):
            raise BudgetError('Invalid allowance type')
        if any(type(v) is not int or v < 0 or v > 10**12 for v in (input_units, output_units)):
            raise BudgetError('Invalid reservation amount')
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                protected = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='final_capacity'").fetchone()
                if protected:
                    totals = con.execute('SELECT COALESCE(SUM(input_units),0),COALESCE(SUM(output_units),0),COUNT(*) '
                        'FROM final_capacity WHERE allowance_id=? AND state=?', (ident, 'held')).fetchone()
                else:
                    totals = (0, 0, 0)
                result = con.execute('UPDATE allowances SET used_requests=used_requests+1, '
                    'used_input=used_input+?, used_output=used_output+? WHERE id=? AND scope=? AND provider=? '
                    'AND used_requests+1+?<=max_requests AND used_input+?+?<=max_input AND used_output+?+?<=max_output',
                    (input_units, output_units, ident, scope, provider, totals[2], input_units, totals[0], output_units, totals[1]))
                if result.rowcount != 1:
                    raise BudgetError('Allowance missing, mismatched or exhausted')
                reservation = uuid.uuid4().hex
                con.execute('INSERT INTO reservations VALUES (?,?,?,?,?)',
                            (reservation, ident, input_units, output_units, int(time.time())))
                con.commit()
                return reservation
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Could not reserve allowance') from None

    def protect_final(self, *, scope: str, generation: int, turn_id: str,
                      llm: tuple[str, int, int], tts: tuple[str, int, int]) -> str:
        """Atomically hold one LLM and one TTS request without consuming them."""
        if scope not in ('mock', 'live') or type(generation) is not int or generation < 0:
            raise BudgetError('Invalid protection identity')
        if not isinstance(turn_id, str) or not turn_id or len(turn_id) > 128:
            raise BudgetError('Invalid protection identity')
        if any(not isinstance(item, tuple) or len(item) != 3 for item in (llm, tts)):
            raise BudgetError('Invalid protection amounts')
        if any(not isinstance(item[0], str) or len(item[0]) != 32 or
               any(type(v) is not int or v < 0 or v > 10**12 for v in item[1:])
               for item in (llm, tts)):
            raise BudgetError('Invalid protection amounts')
        protection = uuid.uuid4().hex
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                con.execute('CREATE TABLE IF NOT EXISTS final_capacity ('
                    'protection_id TEXT NOT NULL, generation INTEGER NOT NULL, turn_id TEXT NOT NULL, '
                    'allowance_id TEXT NOT NULL REFERENCES allowances(id), provider TEXT NOT NULL, '
                    'input_units INTEGER NOT NULL, output_units INTEGER NOT NULL, state TEXT NOT NULL, '
                    'PRIMARY KEY(protection_id,provider), UNIQUE(generation,turn_id,provider))')
                for provider, (ident, inputs, outputs) in (('llm', llm), ('tts', tts)):
                    row = con.execute('SELECT max_requests-used_requests,max_input-used_input,max_output-used_output '
                        'FROM allowances WHERE id=? AND scope=? AND provider=?', (ident, scope, provider)).fetchone()
                    held = con.execute('SELECT COUNT(*),COALESCE(SUM(input_units),0),COALESCE(SUM(output_units),0) '
                        'FROM final_capacity WHERE allowance_id=? AND state=?', (ident, 'held')).fetchone()
                    if row is None or any(need > available for need, available in zip(
                            (1 + held[0], inputs + held[1], outputs + held[2]), row)):
                        raise BudgetError('Final capacity unavailable')
                    con.execute('INSERT INTO final_capacity VALUES (?,?,?,?,?,?,?,?)',
                        (protection, generation, turn_id, ident, provider, inputs, outputs, 'held'))
                con.commit()
                return protection
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Could not protect final capacity') from None

    def convert_final(self, protection: str, *, generation: int, turn_id: str,
                      provider: str, input_units: int, output_units: int,
                      payload: bytes) -> RequestCapability | str:
        """Consume one held provider slot, atomically binding live payloads."""
        if provider not in ('llm', 'tts') or type(generation) is not int or generation < 0:
            raise BudgetError('Invalid final conversion')
        if any(type(v) is not int or v < 0 or v > 10**12 for v in (input_units, output_units)):
            raise BudgetError('Invalid final conversion')
        if not isinstance(payload, bytes) or not payload or len(payload) > 20 * 1024 * 1024:
            raise BudgetError('Invalid request payload')
        secret = secrets.token_bytes(32)
        digest = capability_digest(RequestCapability('', secret), provider, payload)
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT f.allowance_id,f.input_units,f.output_units,a.scope '
                    'FROM final_capacity f JOIN allowances a ON a.id=f.allowance_id '
                    'WHERE f.protection_id=? AND f.generation=? AND f.turn_id=? AND f.provider=? AND f.state=?',
                    (protection, generation, turn_id, provider, 'held')).fetchone()
                if row is None or input_units > row[1] or output_units > row[2]:
                    raise BudgetError('Final protection missing, mismatched or insufficient')
                con.execute('UPDATE allowances SET used_requests=used_requests+1,used_input=used_input+?,'
                            'used_output=used_output+? WHERE id=?', (input_units, output_units, row[0]))
                reservation = uuid.uuid4().hex
                con.execute('INSERT INTO reservations VALUES (?,?,?,?,?)',
                            (reservation, row[0], input_units, output_units, int(time.time())))
                if row[3] == 'live':
                    con.execute('CREATE TABLE IF NOT EXISTS request_bindings (reservation_id TEXT PRIMARY KEY '
                                'REFERENCES reservations(id), digest BLOB NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)')
                    con.execute('INSERT INTO request_bindings (reservation_id,digest) VALUES (?,?)', (reservation, digest))
                con.execute('UPDATE final_capacity SET state=? WHERE protection_id=? AND provider=?',
                            ('converted', protection, provider))
                con.commit()
                return RequestCapability(reservation, secret) if row[3] == 'live' else reservation
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Could not convert final capacity') from None

    def release_final(self, protection: str, *, generation: int, turn_id: str) -> int:
        """Release only unused holds; converted reservations remain consumed."""
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                exists = con.execute('SELECT 1 FROM final_capacity WHERE protection_id=? AND generation=? AND turn_id=?',
                                     (protection, generation, turn_id)).fetchone()
                if not exists: raise BudgetError('Final protection not found')
                result = con.execute('UPDATE final_capacity SET state=? WHERE protection_id=? AND generation=? '
                                     'AND turn_id=? AND state=?', ('released', protection, generation, turn_id, 'held'))
                con.commit()
                return result.rowcount
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Could not release final capacity') from None

    def reserve_bound(self, ident: str, *, provider: str, input_units: int,
                      output_units: int, payload: bytes) -> RequestCapability:
        if not isinstance(payload, bytes) or not payload or len(payload) > 20 * 1024 * 1024:
            raise BudgetError('Invalid request payload')
        # A failure after this commit remains conservatively accounted for.
        reservation = self.reserve(ident, scope='live', provider=provider,
                                   input_units=input_units, output_units=output_units)
        secret = secrets.token_bytes(32)
        digest = capability_digest(RequestCapability(reservation, secret), provider, payload)
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                con.execute('CREATE TABLE IF NOT EXISTS request_bindings (reservation_id TEXT PRIMARY KEY '
                            'REFERENCES reservations(id), digest BLOB NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)')
                con.execute('INSERT INTO request_bindings (reservation_id,digest) VALUES (?,?)', (reservation, digest))
                con.commit()
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Could not bind reservation') from None
        return RequestCapability(reservation, secret)

    def claim_bound(self, capability: RequestCapability, *, provider: str, payload: bytes) -> None:
        if not isinstance(capability, RequestCapability) or not isinstance(capability.secret, bytes) or len(capability.secret) != 32:
            raise BudgetError('Invalid request capability')
        if provider not in ('stt', 'llm', 'tts') or not isinstance(payload, bytes) or not payload or len(payload) > 20 * 1024 * 1024:
            raise BudgetError('Invalid request binding')
        digest = capability_digest(capability, provider, payload)
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT b.digest,b.claimed,a.scope,a.provider FROM request_bindings b '
                    'JOIN reservations r ON r.id=b.reservation_id JOIN allowances a ON a.id=r.allowance_id '
                    'WHERE b.reservation_id=?', (capability.reservation_id,)).fetchone()
                if row is None or row[1] or row[2] != 'live' or row[3] != provider or not hmac.compare_digest(row[0], digest):
                    raise BudgetError('Request capability invalid, mismatched or already used')
                con.execute('UPDATE request_bindings SET claimed=1 WHERE reservation_id=?', (capability.reservation_id,))
                con.commit()
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except (sqlite3.Error, TypeError):
            raise BudgetError('Could not claim request capability') from None

    def status(self, ident: str) -> dict[str, int | str | None]:
        try:
            con = self._open()
            try:
                row = con.execute('SELECT scope,provider,max_requests,max_input,max_output,used_requests,used_input,used_output '
                                  'FROM allowances WHERE id=?', (ident,)).fetchone()
                usage_exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'").fetchone()
                usage = (con.execute('SELECT SUM(u.input_tokens),SUM(u.output_tokens),SUM(u.reasoning_tokens),COUNT(*) '
                                     'FROM usage u JOIN reservations r ON r.id=u.reservation_id WHERE r.allowance_id=?',
                                     (ident,)).fetchone() if usage_exists else None)
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Allowance ledger unavailable') from None
        if row is None: raise BudgetError('Allowance not found')
        keys = ('scope', 'provider', 'max_requests', 'max_input', 'max_output', 'used_requests', 'used_input', 'used_output')
        status = dict(zip(keys, row))
        for unit in ('requests', 'input', 'output'):
            status['remaining_' + unit] = int(status['max_' + unit]) - int(status['used_' + unit])
        if row[1] == 'llm':
            status.update({'reported_input_tokens': usage[0] if usage else None,
                           'reported_output_tokens': usage[1] if usage else None,
                           'reported_reasoning_tokens': usage[2] if usage else None,
                           'usage_records': usage[3] if usage else 0})
        return status

    def record_usage(self, reservation_id: str, *, input_tokens: int | None,
                     output_tokens: int | None, reasoning_tokens: int | None) -> None:
        values = (input_tokens, output_tokens, reasoning_tokens)
        if not isinstance(reservation_id, str) or len(reservation_id) != 32 or any(c not in '0123456789abcdef' for c in reservation_id):
            raise BudgetError('Invalid reservation')
        if any(v is not None and (type(v) is not int or not 0 <= v <= 10**12) for v in values):
            raise BudgetError('Invalid usage')
        try:
            con = self._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                con.execute('CREATE TABLE IF NOT EXISTS usage (reservation_id TEXT PRIMARY KEY REFERENCES '
                            'reservations(id), input_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER)')
                row = con.execute('SELECT a.provider FROM reservations r JOIN allowances a '
                                  'ON a.id=r.allowance_id WHERE r.id=?', (reservation_id,)).fetchone()
                if row is None or row[0] != 'llm': raise BudgetError('LLM reservation not found')
                con.execute('INSERT INTO usage VALUES (?,?,?,?)', (reservation_id, *values))
                con.commit()
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Unable to record token usage') from None
