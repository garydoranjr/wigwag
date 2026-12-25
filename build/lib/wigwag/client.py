"""Signed HTTP client with typed errors."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from urllib.parse import quote, urlencode

import httpx

from . import __version__, signing


class WigwagError(Exception):
    """Something the server said no to, or could not do. `message` is fit to show an agent."""

    def __init__(self, message: str, *, status: int = 0, code: str = "", extra: dict | None = None):
        super().__init__(message)
        self.message, self.status, self.code, self.extra = message, status, code, extra or {}


class UpgradeRequired(WigwagError):
    pass


class ClockSkew(WigwagError):
    @property
    def server_time(self) -> int | None:
        return self.extra.get("server_time")


class NotAllowed(WigwagError):
    """401 or 403: the machine is unknown, pending, revoked or not permitted."""


class NotFound(WigwagError):
    """404: it does not exist, or this agent cannot reach it."""


class Refused(WigwagError):
    """400, 409, 413 and the like: the request itself was not acceptable."""


class TooMany(WigwagError):
    pass


class ServerTrouble(WigwagError):
    pass


class Offline(WigwagError):
    """The server could not be reached at all."""


def _error(resp: httpx.Response) -> WigwagError:
    code = message = ""
    extra: dict = {}
    try:
        err = resp.json().get("error", {})
        if isinstance(err, dict):
            code = str(err.get("code", ""))
            message = str(err.get("message", ""))
            extra = {k: v for k, v in err.items() if k not in ("code", "message")}
    except (ValueError, AttributeError):
        pass
    status = resp.status_code
    kw = {"status": status, "code": code, "extra": extra}
    if status == 426:
        return UpgradeRequired(message or "This wigwag helper is too old for the server. Upgrade wigwag.", **kw)
    if status == 401 and code == "clock_skew":
        return ClockSkew(message or "This machine's clock is off.", **kw)
    if status in (401, 403):
        return NotAllowed(message or "The server refused this machine.", **kw)
    if status == 404:
        return NotFound(message or "Not found.", **kw)
    if status == 429:
        return TooMany(message or "Too many requests. Wait a little and try again.", **kw)
    if status >= 500:
        return ServerTrouble(f"The Wigwag server had a problem (status {status}). Try again shortly.", **kw)
    return Refused(message or f"The server refused the request (status {status}).", **kw)


class Client:
    def __init__(self, server: str, machine_id: str | None, key, clock=time.time, *, transport=None,
                 timeout: float = 20.0):
        self.server = server.rstrip("/")
        self.machine_id = machine_id
        self.key = key
        self.clock = clock
        self.agent_id: str | None = None
        self._http = httpx.Client(transport=transport, timeout=timeout, follow_redirects=False)

    def set_agent(self, agent_id: str | None) -> None:
        self.agent_id = agent_id

    def close(self) -> None:
        self._http.close()

    def get(self, path: str, params: dict | None = None) -> dict:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: dict | None = None) -> dict:
        return self.request("POST", path, body=body if body is not None else {})

    def request(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> dict:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None}, quote_via=quote)
        path_qs = signing.normalize_path_qs(path, query)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode() if body is not None else b""
        timestamp = str(int(self.clock()))
        nonce = signing.b64encode(secrets.token_bytes(16))
        headers = {
            "Wigwag-Timestamp": timestamp,
            "Wigwag-Nonce": nonce,
            "Wigwag-Version": __version__,
            "Wigwag-Signature": signing.sign(self.key, method, path_qs, timestamp, nonce, self.agent_id, raw),
            "x-amz-content-sha256": hashlib.sha256(raw).hexdigest(),
            "Accept": "application/json",
        }
        if self.machine_id:
            headers["Wigwag-Machine"] = self.machine_id
        if self.agent_id:
            headers["Wigwag-Agent"] = self.agent_id
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            resp = self._http.request(method, self.server + path_qs, content=raw, headers=headers)
        except httpx.HTTPError as exc:
            raise Offline(f"Could not reach the Wigwag server at {self.server} ({type(exc).__name__}).") from None
        if resp.status_code >= 300:
            raise _error(resp)
        try:
            data = resp.json()
        except ValueError:
            raise ServerTrouble("The Wigwag server sent an answer that could not be read.",
                                status=resp.status_code) from None
        return data if isinstance(data, dict) else {"result": data}
