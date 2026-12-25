"""The server around the rules: restarts, a database that goes away, and answers that come late."""
import asyncio
from datetime import timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from server.rules import Engine, Resident
from server.store import MemoryStore, PgStore


def person(client, rid):
    return next(r for r in client.get("/api/state").json()["residents"] if r["id"] == rid)


def press(client, kind, rid="margaret", **more):
    return client.post(f"/api/device/{rid}/event", json={"kind": kind, **more})


class Disk(MemoryStore):
    """A database that outlives the server and can be away."""
    kept, up = [], True

    def __init__(self, url):
        super().__init__()
        self.rows = Disk.kept

    async def init(self):
        if not Disk.up:
            raise OSError("connection refused")


@pytest.fixture
def boot(api, monkeypatch):
    """Start the server again with nothing in memory. True if the database was there."""
    module, _, values = api
    values["DATABASE_URL"] = "disk"
    monkeypatch.setattr(module, "PgStore", Disk)
    monkeypatch.setattr(Disk, "kept", [])
    monkeypatch.setattr(Disk, "up", True)

    def start(live=True):
        module.engine = Engine([Resident.from_json(r) for r in module.PEOPLE["residents"]], module.PEOPLE["volunteers"])
        module.store = MemoryStore()
        module.clock.live() if live else module.start_replay(30)
        return asyncio.run(module.connect_store())
    return start


def test_a_restarted_server_still_has_the_open_call(api, boot):
    _, client, _ = api
    boot()
    press(client, "help")
    before = person(client, "margaret")["alert"]
    assert boot()
    after = person(client, "margaret")["alert"]
    assert [after[k] for k in ("id", "rule", "opened_at", "asking")] == [before[k] for k in ("id", "rule", "opened_at", "asking")]


def test_a_real_call_for_help_comes_before_the_replay(api, boot):
    _, client, _ = api
    boot()
    press(client, "help")
    boot(live=False)
    assert client.get("/api/state").json()["mode"] == "live"
    call = person(client, "margaret")["alert"]
    assert call["rule"] == "help"
    client.post(f"/api/alerts/{call['id']}/resolved")
    boot(live=False)
    assert client.get("/api/state").json()["mode"] == "replay"


def test_a_server_that_starts_before_its_database_picks_the_calls_up_later(api, boot):
    module, client, _ = api
    boot()
    press(client, "help")
    Disk.up = False
    assert not boot()
    press(client, "help", "dorothy")        # the database isn't back yet, and someone else needs help
    Disk.up = True
    asyncio.run(module.connect_store())
    assert person(client, "margaret")["status"] == person(client, "dorothy")["status"] == "help"


def test_rows_wait_in_order_while_the_database_is_away(monkeypatch):
    written, away = [], 3
    store = PgStore("unused")

    async def run(sql, args):
        nonlocal away
        if away:
            away -= 1
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        if args[1] == "refused":
            raise psycopg.DataError("one bad row")
        written.append(args[1])

    async def no_wait(_):
        pass

    monkeypatch.setattr(store, "_run", run)
    monkeypatch.setattr("server.store.asyncio.sleep", no_wait)

    async def go():
        for rid in ("margaret", "refused", "dorothy"):
            store.add({"time": None, "resident_id": rid, "what": "help", "who": None, "minutes": 0, "alert_id": 0, "simulated": False})
        await store.writer
    asyncio.run(go())
    assert written == ["margaret", "dorothy"]


def test_one_bad_turn_does_not_stop_the_clock(api, monkeypatch):
    module, client, _ = api
    press(client, "help")
    turns, tick = [], module.engine.tick

    def bad_once(*args):
        turns.append(args)
        if len(turns) == 1:
            raise RuntimeError("bad reading")
        return tick(*args)

    async def five_minutes(_):
        if len(turns) == 2:
            raise asyncio.CancelledError
        module.clock.jump(module.clock.now() + timedelta(minutes=5))

    monkeypatch.setattr(module.engine, "tick", bad_once)
    monkeypatch.setattr(module.asyncio, "sleep", five_minutes)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(module.ticker())
    assert person(client, "margaret")["alert"]["asking"] == "Sam"


def test_changing_mode_cannot_drop_a_call(api, boot):
    module, client, values = api
    boot()
    press(client, "help")
    assert client.post("/api/mode", json={"mode": "replay"}).status_code == 409
    assert client.post("/api/mode", json={"mode": "live"}).status_code == 200
    call = person(client, "margaret")["alert"]
    assert call["rule"] == "help"
    client.post(f"/api/alerts/{call['id']}/resolved")
    values["PORCHLIGHT_LIVE"] = "1"
    assert client.post("/api/mode", json={"mode": "replay"}).status_code == 409


def test_a_live_server_misses_a_box_that_never_comes_back(api, monkeypatch):
    module, _, values = api
    values["PORCHLIGHT_LIVE"] = "1"
    module.clock.live()                 # how a new process starts

    async def no_feed(*_):
        return {}

    monkeypatch.setattr(module.live, "refresh", no_feed)
    monkeypatch.setattr(module.settings, "load_remembered", lambda: None)
    with TestClient(module.app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/state").json()["mode"] == "live"
        module.last_poll["margaret"] -= 20 * 60         # twenty minutes go by and the box hasn't called in once
        client.portal.call(module.tick, module.clock.now())
        assert person(client, "margaret")["alert"]["rule"] == "box_offline"


def test_help_starts_a_paused_replay(api):
    module, client, _ = api
    assert module.clock.speed == 0
    press(client, "help")
    assert module.clock.speed == 1


def test_the_first_neighbour_keeps_the_request_until_someone_takes_it(api):
    module, client, _ = api
    press(client, "help")
    call = person(client, "margaret")["alert"]["id"]
    module.engine.tick(module.clock.now() + timedelta(minutes=5), {})
    pages = lambda: [len(client.get(f"/api/v/{who}-demo").json()["tasks"]) for who in ("priya", "sam")]
    assert pages() == [1, 1]
    assert client.post(f"/api/v/priya-demo/alerts/{call}", json={"action": "going"}).status_code == 200
    assert pages() == [1, 0]
    late = client.post(f"/api/v/sam-demo/alerts/{call}", json={"action": "going"})
    assert late.status_code == 409 and "Priya" in late.json()["detail"]


def test_a_neighbour_cannot_promise_to_come_next_month(api):
    _, client, _ = api
    press(client, "help")
    call = person(client, "margaret")["alert"]["id"]
    assert client.post(f"/api/v/priya-demo/alerts/{call}", json={"action": "going", "eta_min": 43200}).status_code == 422
    assert person(client, "margaret")["alert"]["going"] is None


def test_a_press_that_waited_in_the_box_counts_from_when_it_was_made(api):
    module, client, _ = api
    module.clock.set_speed(1)
    module.engine.state["margaret"].last_ok = None
    module.engine.tick(module.clock.now(), {})      # it's 3:15 PM, so she has missed her 10:00
    press(client, "ok", age_s=3600)
    margaret = person(client, "margaret")
    assert margaret["alert"]["rule"] == "missed_checkin" and margaret["last_ok"] == "2:15 PM"
    [event] = client.get("/api/residents/margaret/events").json()
    assert "T14:15" in event["time"]


def test_the_box_says_so_when_nobody_has_said_yes(api):
    module, client, _ = api
    press(client, "help")
    now = module.clock.now()
    for minute in (5, 10, 15):
        module.engine.tick(now + timedelta(minutes=minute), {})
    assert person(client, "margaret")["alert"]["nobody"]
    assert "911" in client.get("/api/device/margaret").json()["text"]


def test_skipping_ahead_lets_people_answer_at_their_own_minute(api):
    module, client, _ = api
    client.post("/api/skip")                        # to 3:30, when every box asks
    module.engine.tick(module.clock.now(), module.conditions(module.clock.now()))
    client.post("/api/skip")                        # to 4:00, when the questions run out
    assert person(client, "dorothy")["last_ok"] in ("3:36 PM", "3:37 PM")
