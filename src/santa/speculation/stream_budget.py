"""Mock-only durable streaming accounting using the existing allowance ledger."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass, field

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger


@dataclass(frozen=True)
class StreamCapability:
    reservation_id: str
    secret: bytes = field(repr=False)


class StreamBudget:
    """Durably reserve and claim synthetic Flux connections in mock scope only."""
    def __init__(self, ledger: BudgetLedger):
        self.ledger = ledger

    def reserve(self, allowance: str, *, session: str, generation: int,
                max_audio_ms: int, max_bytes: int, max_lifetime_ms: int,
                destination: str, model: str) -> StreamCapability:
        if (not isinstance(session, str) or not session or len(session) > 128 or
                type(generation) is not int or generation < 0 or
                any(type(x) is not int or not 0 < x <= 10**9 for x in
                    (max_audio_ms, max_bytes, max_lifetime_ms)) or max_bytes % 2 or
                destination != 'wss://api.deepgram.com/v2/listen' or model != 'flux-general-en'):
            raise BudgetError('Invalid streaming reservation')
        secret = secrets.token_bytes(32)
        binding = f'{session}\0{generation}\0{destination}\0{model}'.encode()
        digest = hmac.new(secret, binding, hashlib.sha256).digest()
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                result = con.execute('UPDATE allowances SET used_requests=used_requests+1, '
                    'used_input=used_input+?,used_output=used_output+? WHERE id=? AND scope=? AND provider=? '
                    'AND used_requests+1<=max_requests AND used_input+?<=max_input AND used_output+?<=max_output',
                    (max_audio_ms, max_lifetime_ms, allowance, 'mock', 'stt', max_audio_ms, max_lifetime_ms))
                if result.rowcount != 1:
                    raise BudgetError('Streaming allowance missing or exhausted')
                reservation = uuid.uuid4().hex
                con.execute('INSERT INTO reservations VALUES (?,?,?,?,?)',
                            (reservation, allowance, max_audio_ms, max_lifetime_ms, int(time.time())))
                con.execute('CREATE TABLE IF NOT EXISTS streaming_sessions ('
                    'reservation_id TEXT PRIMARY KEY REFERENCES reservations(id), session_id TEXT NOT NULL, '
                    'generation INTEGER NOT NULL, destination TEXT NOT NULL, model TEXT NOT NULL, '
                    'digest BLOB NOT NULL, max_audio_ms INTEGER NOT NULL, max_bytes INTEGER NOT NULL, '
                    'max_lifetime_ms INTEGER NOT NULL, status TEXT NOT NULL, accepted_bytes INTEGER NOT NULL DEFAULT 0, '
                    'handed_bytes INTEGER NOT NULL DEFAULT 0, elapsed_ms INTEGER NOT NULL DEFAULT 0, '
                    'reason TEXT NOT NULL DEFAULT \'\')')
                con.execute('INSERT INTO streaming_sessions (reservation_id,session_id,generation,destination,model,'
                    'digest,max_audio_ms,max_bytes,max_lifetime_ms,status) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (reservation, session, generation, destination, model, digest, max_audio_ms, max_bytes,
                     max_lifetime_ms, 'reserved'))
                con.commit()
                return StreamCapability(reservation, secret)
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Streaming reservation unavailable') from None

    def claim(self, capability: StreamCapability, *, session: str, generation: int,
              destination: str, model: str) -> tuple[int, int, int]:
        if not isinstance(capability, StreamCapability) or len(capability.secret) != 32:
            raise BudgetError('Invalid streaming capability')
        binding = f'{session}\0{generation}\0{destination}\0{model}'.encode()
        digest = hmac.new(capability.secret, binding, hashlib.sha256).digest()
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT s.digest,s.status,s.max_audio_ms,s.max_bytes,s.max_lifetime_ms '
                    'FROM streaming_sessions s JOIN reservations r ON r.id=s.reservation_id '
                    'JOIN allowances a ON a.id=r.allowance_id WHERE s.reservation_id=? AND s.session_id=? '
                    'AND s.generation=? AND s.destination=? AND s.model=? AND a.scope=? AND a.provider=?',
                    (capability.reservation_id, session, generation, destination, model, 'mock', 'stt')).fetchone()
                if row is None or row[1] != 'reserved' or not hmac.compare_digest(row[0], digest):
                    raise BudgetError('Streaming capability invalid, mismatched or used')
                con.execute('UPDATE streaming_sessions SET status=? WHERE reservation_id=?',
                            ('connecting', capability.reservation_id))
                con.commit()
                return row[2], row[3], row[4]
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except (sqlite3.Error, TypeError):
            raise BudgetError('Streaming claim unavailable') from None

    def update(self, reservation: str, *, status: str | None = None,
               accepted: int = 0, handed: int = 0, elapsed_ms: int = 0,
               reason: str = '') -> None:
        if (status not in (None, 'open', 'closed', 'failed', 'cancelled') or
                any(type(x) is not int or x < 0 for x in (accepted, handed, elapsed_ms)) or
                reason not in ('', 'normal', 'cancelled', 'deadline', 'audio_limit', 'write_error',
                               'connect_error', 'disconnect', 'invalid_audio', 'stale_generation')):
            raise BudgetError('Invalid streaming telemetry')
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT status,accepted_bytes,handed_bytes,max_bytes,max_audio_ms '
                                  'FROM streaming_sessions WHERE reservation_id=?', (reservation,)).fetchone()
                if row is None or row[0] not in ('connecting', 'open'):
                    raise BudgetError('Streaming session is not active')
                new_accepted = row[1] + accepted
                if new_accepted > row[3] or new_accepted * 1000 > row[4] * 32000 or row[2] + handed > new_accepted:
                    raise BudgetError('Streaming audio limit exceeded')
                con.execute('UPDATE streaming_sessions SET status=?,accepted_bytes=?,handed_bytes=?,elapsed_ms=?,reason=? '
                    'WHERE reservation_id=?', (status or row[0], new_accepted, row[2] + handed,
                                                elapsed_ms, reason, reservation))
                con.commit()
            except Exception:
                con.rollback(); raise
            finally: con.close()
        except sqlite3.Error:
            raise BudgetError('Streaming accounting unavailable') from None
