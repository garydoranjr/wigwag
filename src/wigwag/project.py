"""Finds the repo's .wigwag file, reads it and checks that this machine's owner linked it.

The file only sets defaults: which workspace the project's agents talk in and which channel
they post to. It grants nothing. A repo must be confirmed once per machine with
"wigwag link", recorded outside the repo, before the helper acts on it; so a freshly
cloned repo cannot point an agent at a workspace by itself.
"""
from __future__ import annotations

import re
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import config

FILE = ".wigwag"
MAX_BYTES = 65536
PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
CHANNEL = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
WORKSPACE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class ProjectFileError(Exception):
    """The .wigwag file cannot be used. The message is one line, fit to show an agent."""


@dataclass(frozen=True)
class WorkspaceRef:
    name: str
    channel: str
    join: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"name": self.name, "channel": self.channel, "join": list(self.join)}


@dataclass(frozen=True)
class Project:
    name: str
    root: Path
    workspaces: list[WorkspaceRef]
    linked: bool


def find_root(cwd: Path) -> Path | None:
    here = Path(cwd).resolve()
    for folder in (here, *here.parents):
        if (folder / FILE).is_file():
            return folder
    return None


def _bad(message: str) -> ProjectFileError:
    return ProjectFileError(f"The {FILE} file cannot be used: {' '.join(str(message).split())[:200]}")


def _parse(path: Path) -> tuple[str, list[WorkspaceRef]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise _bad(f"it could not be read ({type(exc).__name__}).") from None
    if len(raw) > MAX_BYTES:
        raise _bad("it is larger than 64 KB.")
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise _bad("it is not UTF-8 text.") from None
    except tomllib.TOMLDecodeError as exc:
        raise _bad(f"it is not valid TOML ({exc}).") from None
    name = data.get("project")
    if not isinstance(name, str) or not PROJECT.match(name):
        raise _bad('it needs a line like project = "herd" (letters, digits, dots, hyphens, underscores).')
    entries = data.get("workspace")
    if not isinstance(entries, list) or not entries or len(entries) > 10:
        raise _bad("it needs one to ten [[workspace]] sections.")
    refs = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise _bad("each [[workspace]] must be a section with name and channel.")
        ws, channel, join = entry.get("name"), entry.get("channel"), entry.get("join", [])
        if not isinstance(ws, str) or not WORKSPACE.match(ws):
            raise _bad('each [[workspace]] needs a name such as name = "research" (lowercase, digits, hyphens).')
        if not isinstance(channel, str) or not CHANNEL.match(channel):
            raise _bad(f'workspace "{ws}" needs a channel such as channel = "herd" (lowercase, digits, hyphens).')
        if not isinstance(join, list) or len(join) > 20 or \
                not all(isinstance(j, str) and CHANNEL.match(j) for j in join):
            raise _bad(f'in workspace "{ws}", join must be a list of up to 20 channel names.')
        refs.append(WorkspaceRef(ws, channel, list(join)))
    return name, refs


def _links() -> dict:
    data = config.read_json(config.paths().links_file, {})
    links = data.get("links") if isinstance(data, dict) else None
    return links if isinstance(links, dict) else {}


def resolve(cwd) -> Project | None:
    """The project for this folder, or None when no .wigwag file is found above it."""
    root = find_root(Path(cwd))
    if root is None:
        return None
    name, refs = _parse(root / FILE)
    entry = _links().get(str(root))
    confirmed = set(entry.get("workspaces", [])) if isinstance(entry, dict) else set()
    linked = bool(entry) and all(ref.name in confirmed for ref in refs)
    return Project(name=name, root=root, workspaces=refs, linked=linked)


def link(project: Project) -> None:
    """Record, outside the repo, that this machine's owner confirmed the workspaces this repo names."""
    links = _links()
    links[str(project.root)] = {"project": project.name,
                                "workspaces": sorted({w.name for w in project.workspaces}),
                                "linked_at": int(time.time())}
    config.write_json(config.paths().links_file, {"links": links})


def unlink(project: Project) -> bool:
    links = _links()
    if str(project.root) not in links:
        return False
    del links[str(project.root)]
    config.write_json(config.paths().links_file, {"links": links})
    return True
