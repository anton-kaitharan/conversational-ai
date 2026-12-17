"""Durable mock capabilities: disposable databases and fake calls only."""
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch

import pytest

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger, RequestCapability
from santa.cloud_dashboard.mock_authorization import MockAuthorization, MockRequest, MockTransport


@pytest.fixture
def env(tmp_path):
    ledger = BudgetLedger(tmp_path / 'test.sqlite', timeout_seconds=.1)
    allowance = ledger.authorize(scope='mock', provider='llm', requests=4,
                                 input_units=10000, output_units=4000, confirmed=True)
    reservation = ledger.reserve(allowance, scope='mock', provider='llm', input_units=100, output_units=100)
    request = MockRequest('session', 2, 'turn', 'draft', 'speculative', 'llm',
                          'model', 'https://example.invalid', 'POST', b'{"message":"synthetic"}')
    auth = MockAuthorization(ledger)
    return ledger, allowance, reservation, request, auth


def test_success_restart_and_replay(env):
    ledger, _, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    fake_calls = []
    boundary = MockTransport(MockAuthorization(BudgetLedger(ledger.path)),
                             lambda item: fake_calls.append(item.payload), lambda *_: True)
    boundary.submit(cap, request)
    with pytest.raises(BudgetError): boundary.submit(cap, request)
    assert fake_calls == [request.payload]
    with ledger._open() as con:
        row = con.execute('SELECT digest,state FROM mock_request_bindings').fetchone()
    assert request.payload not in row[0] and row[1] == 'claimed'


@pytest.mark.parametrize('changes', [
    {'payload': b'mutated'}, {'provider': 'tts'}, {'model': 'other'},
    {'destination': 'https://other.invalid'}, {'operation': 'GET'},
    {'session': 'other'}, {'turn': 'other'}, {'draft': 'other'},
    {'generation': 3}, {'classification': 'final'},
])
def test_every_binding_field_is_enforced(env, changes):
    _, _, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    calls = []
    boundary = MockTransport(auth, lambda item: calls.append(item), lambda *_: True)
    with pytest.raises(BudgetError): boundary.submit(cap, replace(request, **changes))
    assert not calls
    boundary.submit(cap, request)
    assert len(calls) == 1


def test_missing_reservation_scope_and_duplicate_binding(env):
    ledger, _, reservation, request, auth = env
    with pytest.raises(BudgetError): auth.bind('0' * 32, request)
    auth.bind(reservation, request)
    with pytest.raises(BudgetError): auth.bind(reservation, request)
    with pytest.raises(BudgetError): auth.bind(reservation, replace(request, provider='tts'))


def test_cancellation_and_stale_validation(env):
    _, allowance, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    calls = []
    boundary = MockTransport(auth, lambda item: calls.append(item), lambda *_: False)
    with pytest.raises(BudgetError, match='stale'): boundary.submit(cap, request)
    assert auth.invalidate(cap, request)
    assert not auth.invalidate(cap, request)
    with pytest.raises(BudgetError): auth.claim(cap, request)
    assert not calls and auth.ledger.status(allowance)['used_requests'] == 1


def test_claim_winning_cancellation_remains_consumed_even_on_failure(env):
    ledger, allowance, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    def fail(_): raise RuntimeError('synthetic failure')
    with pytest.raises(RuntimeError): MockTransport(auth, fail, lambda *_: True).submit(cap, request)
    assert not auth.invalidate(cap, request)
    assert ledger.status(allowance)['used_requests'] == 1
    with pytest.raises(BudgetError): auth.claim(cap, request)


def test_concurrent_claim_and_cancel_have_one_winner(env):
    _, _, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    def claim():
        try: auth.claim(cap, request); return 'claimed'
        except BudgetError: return 'denied'
    def cancel(): return 'invalidated' if auth.invalidate(cap, request) else 'already_claimed'
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(claim), pool.submit(cancel)
        assert (a.result(), b.result()) in [('claimed', 'already_claimed'), ('denied', 'invalidated')]


def test_concurrent_claim_only_one_succeeds(env):
    _, _, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    def claim(_):
        try: auth.claim(cap, request); return True
        except BudgetError: return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(claim, range(4))) == 1


def test_database_lock_fails_closed(env):
    ledger, _, reservation, request, auth = env
    con = sqlite3.connect(ledger.path, isolation_level=None)
    try:
        con.execute('BEGIN IMMEDIATE')
        with pytest.raises(BudgetError): auth.bind(reservation, request)
    finally:
        con.rollback(); con.close()
    assert auth.bind(reservation, request)


def test_mock_capability_rejected_by_live_claim_and_reverse(env):
    ledger, allowance, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    with pytest.raises(BudgetError): ledger.claim_bound(cap, provider='llm', payload=request.payload)
    # Simulate a live-scope row only in the disposable test database; no live
    # allowance is created or used outside this isolated fixture.
    with ledger._open() as con:
        con.execute("UPDATE allowances SET scope='live' WHERE id=?", (allowance,))
    live_cap = ledger.reserve_bound(allowance, provider='llm', input_units=10,
                                    output_units=10, payload=b'synthetic')
    with pytest.raises(BudgetError): auth.bind(live_cap.reservation_id, request)
    with pytest.raises(BudgetError): auth.claim(live_cap, request)


def test_live_opener_rejects_mock_capability_before_network(env):
    from santa.cloud_dashboard.bound_transport import BoundOpener
    ledger, _, reservation, request, auth = env
    cap = auth.bind(reservation, request)
    endpoint = 'http://127.0.0.1:1/test'
    outgoing = urllib.request.Request(endpoint, data=b'synthetic', method='POST')
    opener = BoundOpener((str(ledger.path), cap, .1), 'llm', endpoint)
    with patch('santa.cloud_dashboard.bound_transport._request_binding', return_value=b'synthetic'), \
         patch('urllib.request.build_opener') as network:
        with pytest.raises(BudgetError): opener(outgoing, 1)
        network.assert_not_called()
