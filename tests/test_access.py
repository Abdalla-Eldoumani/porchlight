"""Who gets in: this computer, another one on the network, and a signed-in stranger."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from server import auth

PRIVATE = ["/api/state", "/api/volunteer-links", "/api/access-log", "/api/v/priya-demo", "/api/device/margaret", "/api/box-setup"]


@pytest.fixture
def elsewhere(api):
    """The same server, seen from another computer on the network."""
    module, _, values = api
    with_client = TestClient(module.app, client=("192.168.1.20", 50000))
    yield with_client, values
    with_client.close()


def test_nothing_is_open_to_the_network_by_default(elsewhere):
    client, _ = elsewhere
    assert {path: client.get(path).status_code for path in PRIVATE if client.get(path).status_code < 400} == {}
    assert client.post("/api/device/margaret/event", json={"kind": "ok"}).status_code == 401


def test_a_demo_can_be_opened_on_purpose(elsewhere):
    client, values = elsewhere
    values["PORCHLIGHT_OPEN"] = "1"
    assert [client.get(path).status_code for path in PRIVATE] == [200] * 5 + [403]     # never the keys


def test_a_box_with_the_key_gets_in_from_anywhere(elsewhere):
    client, values = elsewhere
    values["PORCHLIGHT_DEVICE_KEY"] = "k" * 32
    assert client.get("/api/device/margaret").status_code == 401
    assert client.get("/api/device/margaret", headers={"X-Device-Key": "k" * 32}).status_code == 200


def test_private_volunteer_links_work_from_anywhere(api, elsewhere):
    module, _, _ = api
    client, values = elsewhere
    values["PORCHLIGHT_LINK_SECRET"] = "s" * 32
    assert client.get(f"/api/v/{module.token_for('priya')}").json()["name"] == "Priya"
    assert client.get("/api/v/priya-demo").status_code == 404


def test_the_keys_page_shows_a_stranger_no_part_of_a_key(api, elsewhere):
    module, here, _ = api
    client, values = elsewhere
    values["GEMINI_API_KEY"] = "secret-key-ending-in-wxyz"
    assert "wxyz" in here.get("/api/setup").text
    assert "wxyz" not in client.get("/api/setup").text
    assert client.get("/api/setup").json()["fields"]["GEMINI_API_KEY"]["set"]
    assert "wxyz" in client.get("/api/setup", headers={"X-Setup-Code": module.SETUP_CODE}).text
    assert len(module.SETUP_CODE) == 16


def test_signing_in_is_not_enough_without_being_on_the_list(elsewhere, monkeypatch):
    client, values = elsewhere
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth, "_keys", {"tenant.example": {"k1": key.public_key()}})
    values.update(AUTH0_DOMAIN="tenant.example", AUTH0_AUDIENCE="porchlight")
    token = jwt.encode({"sub": "auth0|abc", "aud": "porchlight", "iss": "https://tenant.example/",
                        "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, key, algorithm="RS256", headers={"kid": "k1"})
    signed_in = {"Authorization": f"Bearer {token}"}
    refused = client.get("/api/state", headers=signed_in)
    assert refused.status_code == 403 and "auth0|abc" in refused.json()["detail"]
    values["PORCHLIGHT_COORDINATORS"] = "auth0|someone, auth0|abc"
    assert client.get("/api/state", headers=signed_in).status_code == 200
    assert client.get("/api/state", headers={"Authorization": f"Bearer {token[:-4]}AAAA"}).status_code == 401
