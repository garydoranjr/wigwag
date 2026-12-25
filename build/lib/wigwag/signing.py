"""Signs requests in the server's format.

The signature covers seven lines joined by "\\n": WIGWAG1, the method, the path with its
query string, the timestamp, the nonce, the agent ID or an empty line, and the body's
SHA-256 in hex. tests/signing_vectors.json is shared with the server.
"""
from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qsl, quote, urlencode

PREFIX = "WIGWAG1"


def canonical(method: str, path_qs: str, timestamp, nonce: str, agent_id: str | None, body: bytes) -> bytes:
    return "\n".join([
        PREFIX,
        method.upper(),
        path_qs,
        str(timestamp),
        nonce,
        agent_id or "",
        hashlib.sha256(body or b"").hexdigest(),
    ]).encode()


def b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(key, method: str, path_qs: str, timestamp, nonce: str, agent_id: str | None, body: bytes) -> str:
    return b64encode(key.sign(canonical(method, path_qs, timestamp, nonce, agent_id, body)))


def normalize_path_qs(path: str, query_string: str = "") -> str:
    """The path and query as both sides sign them: parameters decoded, sorted, re-encoded one way."""
    if not query_string:
        return path
    pairs = sorted(parse_qsl(query_string, keep_blank_values=True))
    return path + "?" + urlencode(pairs, quote_via=quote, safe="")
