"""Disposable-ledger tests for atomic final-response capacity."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from santa.cloud_dashboard.budget import BudgetError, BudgetLedger


@pytest.fixture
def setup(tmp_path):
    ledger = BudgetLedger(tmp_path / 'budget.sqlite', timeout_seconds=.1)
    llm = ledger.authorize(scope='mock', provider='llm', requests=2, input_units=200, output_units=100, confirmed=True)
    tts = ledger.authorize(scope='mock', provider='tts', requests=2, input_units=200, output_units=200, confirmed=True)
    return ledger, llm, tts


def hold(ledger, llm, tts, turn='turn', generation=1):
    return ledger.protect_final(scope='mock', generation=generation, turn_id=turn,
                                llm=(llm, 100, 50), tts=(tts, 100, 100))


def test_protection_blocks_speculation_and_converts_once(setup):
    ledger, llm, tts = setup
    protection = hold(ledger, llm, tts)
    ledger.reserve(llm, scope='mock', provider='llm', input_units=100, output_units=50)
    with pytest.raises(BudgetError):
        ledger.reserve(llm, scope='mock', provider='llm', input_units=0, output_units=0)
    reservation = ledger.convert_final(protection, generation=1, turn_id='turn', provider='llm',
                                       input_units=80, output_units=40, payload=b'synthetic')
    assert isinstance(reservation, str)
    with pytest.raises(BudgetError):
        ledger.convert_final(protection, generation=1, turn_id='turn', provider='llm',
                             input_units=1, output_units=1, payload=b'synthetic')
    assert ledger.release_final(protection, generation=1, turn_id='turn') == 1
    assert ledger.status(llm)['used_requests'] == 2
    assert ledger.status(tts)['used_requests'] == 0


def test_insufficient_protection_is_atomic(setup):
    ledger, llm, tts = setup
    with pytest.raises(BudgetError):
        ledger.protect_final(scope='mock', generation=1, turn_id='turn', llm=(llm, 10, 10),
                             tts=(tts, 201, 0))
    assert ledger.status(llm)['used_requests'] == 0
    hold(ledger, llm, tts)


def test_concurrent_holds_cannot_overspend(setup):
    ledger, llm, tts = setup
    def attempt(i):
        try:
            return hold(ledger, llm, tts, str(i))
        except BudgetError:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(4)))
    assert sum(value is not None for value in results) == 2


def test_stale_identity_restart_and_release_preserve_consumption(setup):
    ledger, llm, tts = setup
    protection = hold(ledger, llm, tts)
    restarted = BudgetLedger(ledger.path)
    for generation, turn in [(2, 'turn'), (1, 'other')]:
        with pytest.raises(BudgetError):
            restarted.convert_final(protection, generation=generation, turn_id=turn, provider='tts',
                                    input_units=1, output_units=1, payload=b'x')
    restarted.reserve(tts, scope='mock', provider='tts', input_units=10, output_units=10)
    assert restarted.release_final(protection, generation=1, turn_id='turn') == 2
    assert restarted.release_final(protection, generation=1, turn_id='turn') == 0
    assert restarted.status(tts)['used_requests'] == 1


def test_lock_failure_does_not_consume_capacity(setup):
    ledger, llm, tts = setup
    lock = sqlite3.connect(ledger.path, isolation_level=None)
    try:
        lock.execute('BEGIN IMMEDIATE')
        with pytest.raises(BudgetError):
            hold(ledger, llm, tts)
    finally:
        lock.rollback()
        lock.close()
    hold(ledger, llm, tts)


def test_scope_mismatch_fails_closed(setup):
    ledger, llm, tts = setup
    with pytest.raises(BudgetError):
        ledger.protect_final(scope='live', generation=1, turn_id='turn', llm=(llm, 1, 1), tts=(tts, 1, 1))
