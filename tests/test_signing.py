import base64
import json
import pathlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from wigwag import signing

VECTORS = json.loads((pathlib.Path(__file__).parent / "signing_vectors.json").read_text())


def _key():
    seed = VECTORS["private_seed"]
    return Ed25519PrivateKey.from_private_bytes(base64.urlsafe_b64decode(seed + "=" * (-len(seed) % 4)))


def test_vectors():
    key = _key()
    assert len(VECTORS["cases"]) >= 4
    for case in VECTORS["cases"]:
        body = case["body"].encode()
        text = signing.canonical(case["method"], case["path_qs"], case["timestamp"], case["nonce"],
                                 case["agent_id"], body)
        assert text.decode() == case["canonical"], case["name"]
        got = signing.sign(key, case["method"], case["path_qs"], case["timestamp"], case["nonce"],
                           case["agent_id"], body)
        assert got == case["signature"], case["name"]


def test_normalize_matches_shared_examples():
    for case in VECTORS["normalize"]:
        assert signing.normalize_path_qs(case["path"], case["query"]) == case["expected"], case
