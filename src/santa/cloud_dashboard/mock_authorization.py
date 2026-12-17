"""Durable mock-only request authorization. No network transport is provided."""
from __future__ import annotations

import hmac
import json
import secrets
import sqlite3
from dataclasses import dataclass, field
from typing import Callable

from .budget import BudgetError, BudgetLedger, RequestCapability, capability_digest


@dataclass(frozen=True, slots=True)
class MockRequest:
    session: str
    generation: int
    turn: str
    draft: str
    classification: str
    provider: str
    model: str
    destination: str
    operation: str
    payload: bytes = field(repr=False)

    def binding(self, reservation_id: str) -> bytes:
        strings = (self.session, self.turn, self.draft, self.model, self.destination, self.operation)
        if (any(not isinstance(x, str) or not x or len(x) > 2048 for x in strings)
                or type(self.generation) is not int or self.generation < 0
                or self.classification not in ('speculative', 'final')
                or self.provider not in ('llm', 'tts')
                or not isinstance(self.payload, bytes) or not self.payload
                or len(self.payload) > 20 * 1024 * 1024):
            raise BudgetError('Invalid mock request binding')
        metadata = json.dumps([reservation_id, 'mock', self.session, self.generation,
            self.turn, self.draft, self.classification, self.provider, self.model,
            self.destination, self.operation], ensure_ascii=True, separators=(',', ':')).encode('ascii')
        return b'mock-request-v1\0' + len(metadata).to_bytes(4, 'big') + metadata + self.payload


def _digest(capability: RequestCapability, request: MockRequest) -> bytes:
    if (not isinstance(capability, RequestCapability) or not isinstance(capability.secret, bytes)
            or len(capability.secret) != 32):
        raise BudgetError('Invalid mock capability')
    return capability_digest(capability, request.provider, request.binding(capability.reservation_id))


class MockAuthorization:
    """Attach exactly one keyed binding to an existing committed mock reservation."""

    def __init__(self, ledger: BudgetLedger):
        self.ledger = ledger

    def bind(self, reservation_id: str, request: MockRequest) -> RequestCapability:
        capability = RequestCapability(reservation_id, secrets.token_bytes(32))
        digest = _digest(capability, request)
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT a.scope,a.provider FROM reservations r JOIN allowances a '
                    'ON a.id=r.allowance_id WHERE r.id=?', (reservation_id,)).fetchone()
                if row != ('mock', request.provider):
                    raise BudgetError('Committed mock reservation not found')
                con.execute('CREATE TABLE IF NOT EXISTS mock_request_bindings ('
                    'reservation_id TEXT PRIMARY KEY REFERENCES reservations(id), '
                    'digest BLOB NOT NULL, state TEXT NOT NULL)')
                con.execute('INSERT INTO mock_request_bindings VALUES (?,?,?)',
                            (reservation_id, digest, 'pending'))
                con.commit()
                return capability
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Unable to bind mock reservation') from None

    def claim(self, capability: RequestCapability, request: MockRequest) -> None:
        digest = _digest(capability, request)
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT b.digest,b.state,a.scope,a.provider FROM mock_request_bindings b '
                    'JOIN reservations r ON r.id=b.reservation_id JOIN allowances a ON a.id=r.allowance_id '
                    'WHERE b.reservation_id=?', (capability.reservation_id,)).fetchone()
                if (row is None or row[1:] != ('pending', 'mock', request.provider)
                        or not hmac.compare_digest(row[0], digest)):
                    raise BudgetError('Mock capability invalid, mismatched or used')
                con.execute('UPDATE mock_request_bindings SET state=? WHERE reservation_id=?',
                            ('claimed', capability.reservation_id))
                con.commit()
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except (sqlite3.Error, TypeError):
            raise BudgetError('Unable to claim mock capability') from None

    def invalidate(self, capability: RequestCapability, request: MockRequest) -> bool:
        """Invalidate if pending; a previously claimed attempt remains consumed."""
        digest = _digest(capability, request)
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT b.digest,b.state,a.scope,a.provider FROM mock_request_bindings b '
                    'JOIN reservations r ON r.id=b.reservation_id JOIN allowances a ON a.id=r.allowance_id '
                    'WHERE b.reservation_id=?', (capability.reservation_id,)).fetchone()
                if row is None or row[2:] != ('mock', request.provider) or not hmac.compare_digest(row[0], digest):
                    raise BudgetError('Mock capability invalid or mismatched')
                if row[1] == 'pending':
                    con.execute('UPDATE mock_request_bindings SET state=? WHERE reservation_id=?',
                                ('invalidated', capability.reservation_id))
                    con.commit()
                    return True
                con.commit()
                return False
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except (sqlite3.Error, TypeError):
            raise BudgetError('Unable to invalidate mock capability') from None


class MockTransport:
    """Claim before invoking an explicitly injected fake; never opens a socket.

    `is_current` is controlled by the session owner. It must be synchronized by
    that owner with its cancellation protocol. Trusted Python is not sandboxed.
    """
    def __init__(self, authorization: MockAuthorization, fake: Callable[[MockRequest], object],
                 is_current: Callable[[str, int, str, str], bool]):
        if not callable(fake) or not callable(is_current):
            raise TypeError('An explicit fake and session validator are required')
        self.authorization, self.fake, self.is_current = authorization, fake, is_current

    def submit(self, capability: RequestCapability, request: MockRequest) -> object:
        if not self.is_current(request.session, request.generation, request.turn, request.draft):
            raise BudgetError('Mock request is stale')
        self.authorization.claim(capability, request)
        return self.fake(request)
