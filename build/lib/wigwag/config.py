"""Paths and saved settings. Everything lives under ~/.config/wigwag."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SERVER = "https://wigwag.dev"


@dataclass(frozen=True)
class Paths:
    config_file: Path
    key_file: Path
    links_file: Path

    @property
    def folder(self) -> Path:
        return self.config_file.parent


def paths() -> Paths:
    home = os.environ.get("WIGWAG_HOME")
    if home:
        folder = Path(home)
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        folder = Path(base) / "wigwag"
    return Paths(folder / "config.json", folder / "machine.key", folder / "links.json")


def ensure_folder(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    """Write a settings file that only this account can read, replacing it in one step."""
    ensure_folder(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def load() -> dict:
    """Saved settings: server, machine_id, name."""
    data = read_json(paths().config_file, {})
    return data if isinstance(data, dict) else {}


def save(settings: dict) -> None:
    write_json(paths().config_file, settings)
