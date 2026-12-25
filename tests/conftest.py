import importlib

import pytest
from fastapi.testclient import TestClient

from server.rules import Engine, Resident
from server.store import MemoryStore


@pytest.fixture
def api(monkeypatch):
    """The server in a paused replay with nothing stored, a client on the same computer, and its settings."""
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "engine", Engine([Resident.from_json(r) for r in module.PEOPLE["residents"]], module.PEOPLE["volunteers"]))
    monkeypatch.setattr(module, "clock", module.Clock())
    monkeypatch.setattr(module, "last_poll", {})
    monkeypatch.setattr(module, "store", MemoryStore())
    monkeypatch.setattr(module, "store_error", None)
    values = {}
    monkeypatch.setattr(module.settings, "get", lambda name, default=None: values.get(name, default))
    module.start_replay(0)
    # No lifespan: isolated tests use the replay/memory store, without keyring or live feeds.
    client = TestClient(module.app, client=("127.0.0.1", 50000))
    yield module, client, values
    client.close()
