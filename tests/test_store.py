"""What goes into the store has to come back out as the same calls. The Postgres
half runs when TEST_DATABASE_URL points at an empty database."""
import asyncio
import os
from datetime import timedelta

import pytest

from server import grid
from server.store import MemoryStore, PgStore
from test_rules import COLD, MILD, T0, engine


@pytest.mark.parametrize("kind", ["memory", "postgres"])
def test_stored_rows_bring_back_the_same_calls(kind):
    url = os.environ.get("TEST_DATABASE_URL")
    if kind == "postgres" and not url:
        pytest.skip("set TEST_DATABASE_URL to run this against Postgres")
    e = engine()
    e.device_event("m", "ok", T0 - timedelta(hours=6))
    e.device_event("m", "motion", T0 - timedelta(hours=5))
    e.request_checkin("m", T0 - timedelta(hours=1), "nurse", timedelta(minutes=2))
    e.tick(T0, COLD)
    e.device_event("m", "help", T0 + timedelta(minutes=1), MILD, age=timedelta(seconds=90))
    e.tick(T0 + timedelta(minutes=6), MILD)
    e.volunteer_action("sam", 1, "going", T0 + timedelta(minutes=7), 25)

    async def there_and_back():
        store = PgStore(url) if kind == "postgres" else MemoryStore()
        await store.init()
        for row in e.unsaved:
            store.add(row)
        await store.saved()
        rows = await store.since(T0 - timedelta(days=1))
        sent = await store.recent_events("m", 5)
        if kind == "postgres":
            await store.close()
        return [dict(r, time=r["time"].astimezone(grid.TZ)) for r in rows], sent

    rows, sent = asyncio.run(there_and_back())
    new = engine()
    new.replay(rows)
    for x in (e, new):
        x.tick(T0 + timedelta(minutes=8), MILD)
    # The weather at the time isn't stored, so the message after a restart leaves it out.
    before, after = (dict(vars(x.current_alert("m")), facts=None) for x in (e, new))
    assert after == before
    assert new.state["m"] == e.state["m"]
    assert [s["kind"] for s in sent] == ["help", "motion", "ok"]
    assert sent[0]["time"] == T0 - timedelta(seconds=30)      # when she pressed it, not when it got here


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to run this against Postgres")
def test_a_locked_table_does_not_keep_the_server_waiting(monkeypatch):
    import psycopg
    url = os.environ["TEST_DATABASE_URL"]
    monkeypatch.setattr("server.store.PATIENCE", 1)

    async def start():
        store = PgStore(url)
        await asyncio.wait_for(store.init(), 5)
        await store.close()

    asyncio.run(start())        # makes the tables
    with psycopg.connect(url) as other:
        other.execute("LOCK TABLE alert_log IN ACCESS EXCLUSIVE MODE")
        with pytest.raises(psycopg.errors.QueryCanceled):
            asyncio.run(start())
