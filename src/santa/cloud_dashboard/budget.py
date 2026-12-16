"""Durable, atomic numeric provider allowances; no conversation content is stored."""
from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path


class BudgetError(RuntimeError):
    """Budget unavailable, invalid, or exhausted; provider calls must not proceed."""


class BudgetLedger:
    """Explicit allowance IDs, immutable limits, and append-only reservations."""
    def __init__(self, path: Path):
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        if not self.path.is_file():
            raise BudgetError('No authorized allowance ledger exists')
        try:
            connection = sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw', uri=True, timeout=5,
                                         isolation_level=None)
            connection.execute('PRAGMA foreign_keys=ON')
            return connection
        except sqlite3.Error:
            raise BudgetError('Allowance ledger unavailable') from None

    def authorize(self, *, scope: str, provider: str, requests: int, input_units: int,
                  output_units: int, confirmed: bool = False) -> str:
        if confirmed is not True:
            raise BudgetError('Explicit operator authorization is required')
        if scope not in ('mock', 'live') or provider not in ('stt', 'llm', 'tts'):
            raise BudgetError('Invalid allowance type')
        if any(type(v) is not int or v < 0 or v > 10**12 for v in (requests, input_units, output_units)) or requests < 1:
            raise BudgetError('Invalid allowance limits')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            con = sqlite3.connect(self.path, timeout=5, isolation_level=None)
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
                result = con.execute('UPDATE allowances SET used_requests=used_requests+1, '
                    'used_input=used_input+?, used_output=used_output+? WHERE id=? AND scope=? AND provider=? '
                    'AND used_requests+1<=max_requests AND used_input+?<=max_input AND used_output+?<=max_output',
                    (input_units, output_units, ident, scope, provider, input_units, output_units))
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

    def status(self, ident: str) -> dict[str, int | str]:
        try:
            con = self._open()
            try:
                row = con.execute('SELECT scope,provider,max_requests,max_input,max_output,used_requests,used_input,used_output '
                                  'FROM allowances WHERE id=?', (ident,)).fetchone()
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Allowance ledger unavailable') from None
        if row is None: raise BudgetError('Allowance not found')
        keys = ('scope', 'provider', 'max_requests', 'max_input', 'max_output', 'used_requests', 'used_input', 'used_output')
        status = dict(zip(keys, row))
        for unit in ('requests', 'input', 'output'):
            status['remaining_' + unit] = int(status['max_' + unit]) - int(status['used_' + unit])
        return status
