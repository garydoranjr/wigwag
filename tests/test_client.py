import hashlib
import json

import httpx
import pytest

from wigwag import __version__, keys, signing
from wigwag.client import (Client, ClockSkew, NotAllowed, NotFound, Offline, Refused, ServerTrouble,
                           TooMany, UpgradeRequired)


@pytest.fixture
def key(home):
    from wigwag import config
    return keys.create(config.paths().key_file)


def make(key, clock, handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    return Client("https://wigwag.test/", "m1", key, clock, transport=httpx.MockTransport(wrapped)), seen


def err(status, code, message, **extra):
    return httpx.Response(status, json={"error": {"code": code, "message": message, **extra}})


def test_client_sends_all_seven_headers(key, clock):
    client, seen = make(key, clock, lambda r: httpx.Response(200, json={"ok": True}))
    client.set_agent("a1")
    assert client.post("/v1/channels/c1/messages", {"body": "héllo"}) == {"ok": True}
    r = seen[0]
    body = r.content
    assert json.loads(body) == {"body": "héllo"}
    assert r.headers["wigwag-machine"] == "m1" and r.headers["wigwag-agent"] == "a1"
    assert r.headers["wigwag-timestamp"] == str(int(clock()))
    assert len(r.headers["wigwag-nonce"]) == 22
    assert r.headers["wigwag-version"] == __version__
    assert r.headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest()
    assert r.headers["content-type"] == "application/json"
    text = signing.canonical("POST", "/v1/channels/c1/messages", r.headers["wigwag-timestamp"],
                             r.headers["wigwag-nonce"], "a1", body)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pub = Ed25519PublicKey.from_public_bytes(signing.b64decode(keys.public_b64(key)))
    pub.verify(signing.b64decode(r.headers["wigwag-signature"]), text)       # raises if wrong
    assert str(r.url) == "https://wigwag.test/v1/channels/c1/messages"


def test_no_agent_header_before_an_agent_is_set(key, clock):
    client, seen = make(key, clock, lambda r: httpx.Response(200, json={}))
    client.get("/v1/workspaces")
    assert "wigwag-agent" not in seen[0].headers
    assert seen[0].headers["x-amz-content-sha256"] == hashlib.sha256(b"").hexdigest()


def test_query_is_normalized_signed_and_sent_the_same_way(key, clock):
    client, seen = make(key, clock, lambda r: httpx.Response(200, json={}))
    client.get("/v1/search", {"sort": "newest", "q": 'deploy "rolled back"', "skip": None})
    r = seen[0]
    expected = "/v1/search?q=deploy%20%22rolled%20back%22&sort=newest"
    assert r.url.raw_path.decode() == expected
    text = signing.canonical("GET", expected, r.headers["wigwag-timestamp"], r.headers["wigwag-nonce"], None, b"")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    Ed25519PublicKey.from_public_bytes(signing.b64decode(keys.public_b64(key))).verify(
        signing.b64decode(r.headers["wigwag-signature"]), text)


def test_each_call_uses_a_new_nonce(key, clock):
    client, seen = make(key, clock, lambda r: httpx.Response(200, json={}))
    client.get("/v1/poll")
    client.get("/v1/poll")
    assert seen[0].headers["wigwag-nonce"] != seen[1].headers["wigwag-nonce"]


def test_426_raises_upgrade_required(key, clock):
    client, _ = make(key, clock, lambda r: err(426, "upgrade_required", "Upgrade wigwag to 0.2.0 or later."))
    with pytest.raises(UpgradeRequired) as e:
        client.get("/v1/poll")
    assert str(e.value) == "Upgrade wigwag to 0.2.0 or later."


def test_401_clock_raises_clock_skew(key, clock):
    client, _ = make(key, clock, lambda r: err(401, "clock_skew", "clock is off", server_time=1_800_000_500))
    with pytest.raises(ClockSkew) as e:
        client.get("/v1/poll")
    assert e.value.server_time == 1_800_000_500


def test_network_error_raises_offline(key, clock):
    def boom(request):
        raise httpx.ConnectError("no route", request=request)
    client, _ = make(key, clock, boom)
    with pytest.raises(Offline):
        client.get("/v1/poll")


@pytest.mark.parametrize("status,code,kind", [
    (401, "unauthorized", NotAllowed), (403, "machine_revoked", NotAllowed), (404, "not_found", NotFound),
    (404, "unknown_agent", NotFound), (400, "bad_request", Refused), (409, "conflict", Refused),
    (413, "too_large", Refused), (429, "rate_limited", TooMany), (500, "server_error", ServerTrouble),
    (502, "", ServerTrouble),
])
def test_statuses_map_to_typed_errors(key, clock, status, code, kind):
    client, _ = make(key, clock, lambda r: err(status, code, "the server's words"))
    with pytest.raises(kind) as e:
        client.get("/v1/poll")
    assert e.value.code == code and e.value.status == status


def test_non_json_error_body_is_survivable(key, clock):
    client, _ = make(key, clock, lambda r: httpx.Response(503, text="<html>Bad gateway</html>"))
    with pytest.raises(ServerTrouble) as e:
        client.get("/v1/poll")
    assert "<html>" not in str(e.value)
