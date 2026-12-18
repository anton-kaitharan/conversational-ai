"""Durable, one-use authorization for bounded Flux WebSocket sessions."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger

_PERMIT_SEAL = object()


@dataclass(frozen=True)
class StreamCapability:
    reservation_id: str
    secret: bytes = field(repr=False)
    scope: str = 'mock'


@dataclass
class StreamPermit:
    """Unforgeable-by-accident proof returned only after the atomic claim."""
    reservation_id: str
    scope: str
    session: str
    generation: int
    destination: str
    model: str
    max_audio_ms: int
    max_bytes: int
    max_lifetime_ms: int
    _seal: object = field(repr=False, compare=False)
    _used: bool = field(default=False, init=False, repr=False, compare=False)

    def consume(self, url: str) -> bool:
        if self._seal is not _PERMIT_SEAL or self._used or self.destination != url:
            return False
        self._used = True
        return True


class StreamBudget:
    """Mock-scope stream accounting; its capabilities can connect only to loopback."""
    scope = 'mock'

    def __init__(self, ledger: BudgetLedger):
        self.ledger = ledger

    def reserve(self, allowance: str, *, session: str, generation: int,
                max_audio_ms: int, max_bytes: int, max_lifetime_ms: int,
                destination: str, model: str) -> StreamCapability:
        return self._reserve_for(allowance, self.scope, session=session, generation=generation,
            max_audio_ms=max_audio_ms, max_bytes=max_bytes, max_lifetime_ms=max_lifetime_ms,
            destination=destination, model=model)

    def _reserve_for(self, allowance: str, scope: str, *, session: str, generation: int,
                     max_audio_ms: int, max_bytes: int, max_lifetime_ms: int,
                     destination: str, model: str) -> StreamCapability:
        destination = _canonical_destination(destination, model)
        if (scope not in ('mock', 'live') or not isinstance(session, str) or not session or len(session) > 128 or
                type(generation) is not int or generation < 0 or
                any(type(x) is not int or not 0 < x <= 10**9 for x in
                    (max_audio_ms, max_bytes, max_lifetime_ms)) or max_bytes % 2 or
                model != 'flux-general-en'):
            raise BudgetError('Invalid streaming reservation')
        secret = secrets.token_bytes(32)
        digest = _binding_digest(secret, scope, session, generation, destination, model,
                                 max_audio_ms, max_bytes, max_lifetime_ms)
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                result = con.execute('UPDATE allowances SET used_requests=used_requests+1, '
                    'used_input=used_input+?,used_output=used_output+? WHERE id=? AND scope=? AND provider=? '
                    'AND used_requests+1<=max_requests AND used_input+?<=max_input AND used_output+?<=max_output',
                    (max_audio_ms, max_lifetime_ms, allowance, scope, 'stt', max_audio_ms, max_lifetime_ms))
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
                return StreamCapability(reservation, secret, scope)
            except Exception:
                con.rollback(); raise
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Streaming reservation unavailable') from None

    def claim(self, capability: StreamCapability, *, session: str, generation: int,
              destination: str, model: str) -> tuple[int, int, int]:
        return self.claim_transport(capability, session=session, generation=generation,
                                    destination=destination, model=model)[:3]

    def claim_transport(self, capability: StreamCapability, *, session: str, generation: int,
                        destination: str, model: str) -> tuple[int, int, int, StreamPermit]:
        destination = _canonical_destination(destination, model)
        if (not isinstance(capability, StreamCapability) or len(capability.secret) != 32
                or capability.scope != self.scope):
            raise BudgetError('Invalid streaming capability')
        try:
            con = self.ledger._open()
            try:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT s.digest,s.status,s.max_audio_ms,s.max_bytes,s.max_lifetime_ms '
                    'FROM streaming_sessions s JOIN reservations r ON r.id=s.reservation_id '
                    'JOIN allowances a ON a.id=r.allowance_id WHERE s.reservation_id=? AND s.session_id=? '
                    'AND s.generation=? AND s.destination=? AND s.model=? AND a.scope=? AND a.provider=?',
                    (capability.reservation_id, session, generation, destination, model,
                     self.scope, 'stt')).fetchone()
                digest = (_binding_digest(capability.secret, self.scope, session, generation,
                            destination, model, row[2], row[3], row[4]) if row is not None else b'')
                if row is None or row[1] != 'reserved' or not hmac.compare_digest(row[0], digest):
                    raise BudgetError('Streaming capability invalid, mismatched or used')
                con.execute('UPDATE streaming_sessions SET status=? WHERE reservation_id=?',
                            ('connecting', capability.reservation_id))
                con.commit()
                permit = StreamPermit(capability.reservation_id, self.scope, session, generation,
                    destination, model, row[2], row[3], row[4], _PERMIT_SEAL)
                return row[2], row[3], row[4], permit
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
                               'read_timeout', 'write_timeout',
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

    def status(self, reservation: str) -> dict[str, int | str]:
        """Return bounded numeric stream accounting, never payload or identity."""
        if not isinstance(reservation, str) or not reservation:
            raise BudgetError('Invalid streaming reservation')
        try:
            con = self.ledger._open()
            try:
                row = con.execute('SELECT status,accepted_bytes,handed_bytes,max_bytes,elapsed_ms '
                                  'FROM streaming_sessions WHERE reservation_id=?',
                                  (reservation,)).fetchone()
                if row is None:
                    raise BudgetError('Streaming reservation missing')
                return dict(zip(('status', 'accepted_bytes', 'handed_bytes',
                                 'max_bytes', 'elapsed_ms'), row))
            finally:
                con.close()
        except sqlite3.Error:
            raise BudgetError('Streaming accounting unavailable') from None


class LiveStreamBudget(StreamBudget):
    """Live-scope stream adapter requiring the existing explicit LiveLimits permit."""
    scope = 'live'

    def __init__(self, limits):
        from santa.cloud_dashboard.live_budget import LiveLimits
        if not isinstance(limits, LiveLimits) or limits.remote_enabled is not True:
            raise BudgetError('Live Flux requires explicitly enabled durable live limits')
        allowance = limits.allowances.get('stt')
        status = limits.ledger.status(allowance) if isinstance(allowance, str) else None
        if status is None or status['scope'] != 'live' or status['provider'] != 'stt':
            raise BudgetError('Live Flux requires an existing live-scope STT allowance')
        super().__init__(limits.ledger)
        self._limits = limits
        self.allowance = allowance

    def reserve(self, allowance: str, *, session: str, generation: int,
                max_audio_ms: int, max_bytes: int, max_lifetime_ms: int,
                destination: str, model: str) -> StreamCapability:
        if allowance != self.allowance:
            raise BudgetError('Live Flux can use only its explicitly bound STT allowance')
        return self.reserve_live(session=session, generation=generation,
            max_audio_ms=max_audio_ms, max_bytes=max_bytes, max_lifetime_ms=max_lifetime_ms,
            destination=destination, model=model)

    @property
    def remote_enabled(self) -> bool:
        return self._limits.remote_enabled is True

    def claim_transport(self, capability: StreamCapability, *, session: str, generation: int,
                        destination: str, model: str) -> tuple[int, int, int, StreamPermit]:
        if not self.remote_enabled:
            raise BudgetError('Live Flux is disabled')
        return super().claim_transport(capability, session=session, generation=generation,
                                       destination=destination, model=model)

    def reserve_live(self, *, session: str, generation: int, max_audio_ms: int,
                     max_bytes: int, max_lifetime_ms: int, destination: str,
                     model: str) -> StreamCapability:
        if self.remote_enabled is not True:
            raise BudgetError('Live Flux is disabled')
        parsed = urlsplit(_canonical_destination(destination, model))
        if parsed.scheme != 'wss' or parsed.hostname != 'api.deepgram.com' or parsed.port is not None:
            raise BudgetError('Live Flux destination is not approved')
        return self._reserve_for(self.allowance, 'live', session=session, generation=generation,
            max_audio_ms=max_audio_ms, max_bytes=max_bytes, max_lifetime_ms=max_lifetime_ms,
            destination=destination, model=model)


def _canonical_destination(destination: str, model: str) -> str:
    from .deepgram_flux import FLUX_ENDPOINT, FluxConfig
    if not isinstance(destination, str) or model != 'flux-general-en':
        raise BudgetError('Invalid streaming destination')
    if destination == FLUX_ENDPOINT:
        return FluxConfig().websocket_url()
    parsed = urlsplit(destination)
    query = parse_qs(parsed.query, keep_blank_values=True)
    allowed = {'model', 'encoding', 'sample_rate', 'keyterm', 'eot_threshold',
               'eager_eot_threshold', 'eot_timeout_ms', 'mip_opt_out'}
    if (parsed.path != '/v2/listen' or parsed.fragment or parsed.username or parsed.password
            or set(query) - allowed or query.get('model') != [model]
            or query.get('encoding') != ['linear16'] or query.get('sample_rate') != ['16000']
            or ('mip_opt_out' in query and query['mip_opt_out'] != ['true'])
            or any(len(query.get(name, [])) > 1 for name in allowed - {'keyterm'})):
        raise BudgetError('Invalid streaming destination')
    if parsed.scheme == 'wss' and parsed.hostname == 'api.deepgram.com' and parsed.port is None:
        endpoint_ok = True
    else:
        try:
            endpoint_ok = (parsed.scheme in ('ws', 'wss') and parsed.port is not None
                           and ipaddress.ip_address(parsed.hostname).is_loopback)
        except (ValueError, TypeError):
            endpoint_ok = False
    if endpoint_ok:
        try:
            from .deepgram_flux import FluxConfig
            config = FluxConfig(model=model, sample_rate=16000, encoding='linear16',
                keyterms=tuple(query.get('keyterm', ())),
                eot_threshold=float(query['eot_threshold'][0]) if 'eot_threshold' in query else None,
                eager_eot_threshold=float(query['eager_eot_threshold'][0]) if 'eager_eot_threshold' in query else None,
                eot_timeout_ms=int(query['eot_timeout_ms'][0]) if 'eot_timeout_ms' in query else None,
                mip_opt_out='mip_opt_out' in query,
                endpoint=f'{parsed.scheme}://{parsed.netloc}{parsed.path}')
            if config.websocket_url() == destination:
                return destination
        except (ValueError, TypeError):
            pass
    raise BudgetError('Streaming destination must be Deepgram or literal loopback')


def _binding_digest(secret: bytes, scope: str, session: str, generation: int,
                    destination: str, model: str, max_audio_ms: int | None,
                    max_bytes: int | None, max_lifetime_ms: int | None) -> bytes:
    fields = [scope, session, str(generation), destination, model]
    fields.extend((str(max_audio_ms), str(max_bytes), str(max_lifetime_ms)))
    return hmac.new(secret, '\0'.join(fields).encode('utf-8'), hashlib.sha256).digest()
