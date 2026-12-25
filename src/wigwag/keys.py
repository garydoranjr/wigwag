"""Creates and loads the machine key: an Ed25519 key in a file only this account can read."""
from __future__ import annotations

import base64
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .config import ensure_folder

PrivateKey = Ed25519PrivateKey


class KeyFileError(Exception):
    pass


def create(path: Path) -> PrivateKey:
    """Make a new key. Refuses to replace an existing one."""
    ensure_folder(path.parent)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key


def load(path: Path) -> PrivateKey:
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        raise KeyFileError('This machine has no Wigwag key yet. Run "wigwag setup".') from None
    if os.name == "posix" and mode & 0o077:
        raise KeyFileError(f"The key file {path} can be read by other accounts. Run: chmod 600 {path}")
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except (OSError, ValueError) as exc:
        raise KeyFileError(f"The key file {path} could not be read ({type(exc).__name__}).") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise KeyFileError(f"The key file {path} does not hold an Ed25519 key.")
    return key


def public_b64(key: PrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")
