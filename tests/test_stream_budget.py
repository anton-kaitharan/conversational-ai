"""Disposable database and fake socket tests for streaming limits."""
import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.contracts import CancellationToken
from santa.speculation.deepgram_flux import FLUX_ENDPOINT
from santa.speculation.stream_budget import StreamBudget


class Socket:
    def __init__(self):
        self.sent = []
        self.closed = False
        self.fail = False
    async def connect(self, url, headers): pass
    async def send_binary(self, data):
        if self.fail: raise OSError('synthetic')
        self.sent.append(data)
    async def send_text(self, data): pass
    async def receive(self): return None
    async def close(self): self.closed = True


def make(tmp_path, requests=1):
    ledger = BudgetLedger(tmp_path / 'stream.sqlite', timeout_seconds=.1)
    allowance = ledger.authorize(scope='mock', provider='stt', requests=requests,
        input_units=10000 * requests, output_units=20000 * requests, confirmed=True)
    return ledger, allowance, StreamBudget(ledger)


def reserve(budget, allowance, session='turn', generation=1, ms=1000, size=32000, lifetime=5000):
    return budget.reserve(allowance, session=session, generation=generation, max_audio_ms=ms,
        max_bytes=size, max_lifetime_ms=lifetime, destination=FLUX_ENDPOINT, model='flux-general-en')


def record(ledger, cap):
    con = ledger._open()
    try:
        return con.execute('SELECT status,accepted_bytes,handed_bytes,elapsed_ms,reason '
                           'FROM streaming_sessions WHERE reservation_id=?', (cap.reservation_id,)).fetchone()
    finally: con.close()


def test_bounded_session_and_replay(tmp_path):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance, ms=80, size=2560)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: 1, api_key='fake')
        await adapter.open(CancellationToken())
        await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
        with pytest.raises(BudgetError):
            await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
        assert len(sock.sent) == 1 and sock.closed
        assert record(ledger, cap)[:3] == ('failed', 2560, 2560)
        with pytest.raises(BudgetError):
            budget.claim(cap, session='turn', generation=1, destination=FLUX_ENDPOINT, model='flux-general-en')
        assert BudgetLedger(ledger.path).status(allowance)['used_requests'] == 1
    asyncio.run(scenario())


def test_cross_session_and_allowance_exhaustion(tmp_path):
    _, allowance, budget = make(tmp_path)
    cap = reserve(budget, allowance)
    with pytest.raises(BudgetError):
        budget.claim(cap, session='other', generation=1, destination=FLUX_ENDPOINT, model='flux-general-en')
    budget.claim(cap, session='turn', generation=1, destination=FLUX_ENDPOINT, model='flux-general-en')
    with pytest.raises(BudgetError): reserve(budget, allowance, session='next')


def test_concurrent_reservations_are_atomic(tmp_path):
    _, allowance, budget = make(tmp_path)
    def attempt(i):
        try: return reserve(budget, allowance, session=str(i))
        except BudgetError: return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(x is not None for x in pool.map(attempt, range(4))) == 1


@pytest.mark.parametrize('failure', ['write', 'deadline', 'generation'])
def test_failures_close_and_never_send_more(tmp_path, failure):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance)
        sock = Socket()
        now = [0.0]
        gen = [1]
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: gen[0], api_key='fake', clock=lambda: now[0])
        await adapter.open(CancellationToken())
        if failure == 'write': sock.fail = True
        if failure == 'deadline': now[0] = 6.0
        if failure == 'generation': gen[0] = 2
        with pytest.raises((BudgetError, OSError)):
            await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
        assert not sock.sent and sock.closed
        row = record(ledger, cap)
        assert row[0] == 'failed'
        assert row[1] == (2560 if failure == 'write' else 0)
        assert row[2] == 0
    asyncio.run(scenario())


def test_scope_isolation(tmp_path):
    ledger, allowance, budget = make(tmp_path)
    con = ledger._open()
    try: con.execute("UPDATE allowances SET scope='live' WHERE id=?", (allowance,))
    finally: con.close()
    with pytest.raises(BudgetError): reserve(budget, allowance)


def test_database_lock_fails_closed(tmp_path):
    ledger, allowance, budget = make(tmp_path)
    connection = sqlite3.connect(ledger.path, isolation_level=None)
    try:
        connection.execute('BEGIN IMMEDIATE')
        with pytest.raises(BudgetError): reserve(budget, allowance)
    finally:
        connection.rollback()
        connection.close()
    assert ledger.status(allowance)['used_requests'] == 0


def test_invalid_alignment_cleanup(tmp_path):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: 1, api_key='fake')
        await adapter.open(CancellationToken())
        with pytest.raises(ValueError):
            await adapter.send_audio(b'\0', CancellationToken())
        assert not sock.sent and sock.closed
        assert record(ledger, cap)[-1] == 'invalid_audio'
    asyncio.run(scenario())


def test_unexpected_disconnect(tmp_path):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: 1, api_key='fake')
        await adapter.open(CancellationToken())
        result = [e async for e in adapter.events()]
        assert result[0].kind.value == 'closed'
        assert record(ledger, cap)[-1] == 'disconnect' and sock.closed
    asyncio.run(scenario())


def test_audio_duration_limit_independent_of_byte_cap(tmp_path):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance, ms=50, size=32000)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: 1, api_key='fake')
        await adapter.open(CancellationToken())
        with pytest.raises(BudgetError):
            await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
        assert not sock.sent and sock.closed
        assert record(ledger, cap)[-1] == 'audio_limit'
    asyncio.run(scenario())


def test_idle_connection_deadline_closes_transport(tmp_path):
    async def scenario():
        ledger, allowance, budget = make(tmp_path)
        cap = reserve(budget, allowance, lifetime=20)
        sock = Socket()
        adapter = make_accounted_flux(transport=sock, budget=budget, capability=cap,
            session='turn', generation=1, current_generation=lambda: 1, api_key='fake')
        await adapter.open(CancellationToken())
        await asyncio.sleep(.05)
        assert sock.closed and record(ledger, cap)[-1] == 'deadline'
        with pytest.raises(BudgetError):
            await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
    asyncio.run(scenario())
