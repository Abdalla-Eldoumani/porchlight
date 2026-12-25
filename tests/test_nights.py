"""A few hundred of the made-up nights on every test run. `python -m tests.nights` plays thousands."""
import asyncio
from datetime import timedelta

import nights


def test_no_call_for_help_gets_stuck():
    calls, stuck = asyncio.run(nights.play(range(250)))
    assert stuck == []
    assert calls > 250


def test_the_nights_notice_a_call_that_does_get_stuck(monkeypatch):
    monkeypatch.setattr("server.rules.LATE", timedelta(days=1))
    _, stuck = asyncio.run(nights.play(range(60)))
    assert any("late" in wrong for _, wrong in stuck)
