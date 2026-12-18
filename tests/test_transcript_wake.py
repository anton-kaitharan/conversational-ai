"""Offline fixtures for the proposed authoritative wake decision."""
import pytest

from santa.cloud_dashboard.transcript_wake import AuthoritativeWakeGate
from santa.speculation.contracts import TranscriptEvent, TranscriptEventKind


def event(text, *, turn='one', generation=0, kind=TranscriptEventKind.END_OF_TURN):
    return TranscriptEvent(turn, generation, 1, kind, text=text)


@pytest.mark.parametrize('text', ['Hi Olaf', 'hey, Olaf!', 'HI OLAF.'])
def test_authoritative_wake(text):
    assert AuthoritativeWakeGate().accept(event(text)).accepted


def test_question_preserved_and_interim_cannot_authorize():
    gate = AuthoritativeWakeGate()
    assert not gate.accept(event('Hi Olaf', kind=TranscriptEventKind.EAGER_END_OF_TURN)).accepted
    result = gate.accept(event('Hi Olaf, can you tell me a story?'))
    assert result.accepted and result.question == 'can you tell me a story?'
    assert not gate.accept(event('Hi Olaf', turn='two')).accepted


@pytest.mark.parametrize('text', ['hello Olaf', 'high Olaf', 'hey a laugh', 'Hi Olafson', 'I said hi Olaf'])
def test_background_and_similar_sounds_do_not_authorize(text):
    attempts = []
    gate = AuthoritativeWakeGate()
    if gate.accept(event(text)).accepted:
        attempts.append('provider')
    assert attempts == []
    assert not gate.accept(event(text)).accepted


def test_stop_reset_rearm_and_stale_generation():
    gate = AuthoritativeWakeGate()
    gate.stop()
    assert not gate.accept(event('Hi Olaf')).accepted
    gate.reset(1)
    assert not gate.accept(event('Hi Olaf')).accepted
    assert gate.accept(event('Hey Olaf', generation=1)).accepted
    gate.reset(2)
    assert gate.accept(event('Hi Olaf', generation=2)).accepted
    with pytest.raises(ValueError):
        gate.reset(2)
