"""Finds the repo's .wigwag file, reads it and checks that this machine's owner linked it.

The file says which workspaces the project's agents talk in and which channels they follow
in each. No channel is the default: an agent names the channel every time it posts. The file
can also say, in the repo's own words, what the project uses each channel for, including
which one is its main channel if it has one; those notes are shown to the agent and never
sent to the server. It grants nothing. A repo must be confirmed once per machine with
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
CHANNELS_MAX = 21
ABOUT_MAX = 300
USE_MAX = 500
USE_MAX_CHANNELS = 40


class ProjectFileError(Exception):
    """The .wigwag file cannot be used. The message is one line, fit to show an agent."""


@dataclass(frozen=True)
class WorkspaceRef:
    name: str
    channels: list[str] = field(default_factory=list)        # the channels this project's agents follow
    about: str = ""                                          # what this workspace is to the project
    use: dict[str, str] = field(default_factory=dict)        # channel name -> what the project uses it for

    def as_dict(self) -> dict:
        """What the server is told. The notes stay on this machine."""
        return {"name": self.name, "channels": list(self.channels)}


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


def _note(value, what: str, limit: int) -> str:
    """A note from the file as one line of plain words."""
    if not isinstance(value, str):
        raise _bad(f"{what} must be text in quotes.")
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    if len(flat) > limit:
        raise _bad(f"{what} can be at most {limit} characters.")
    return flat


def _channels(entry: dict, ws: str) -> list[str]:
    """The channels a workspace section lists. None of them is a default."""
    if "channel" in entry or "join" in entry:
        raise _bad(f'workspace "{ws}" uses channel = and join =, which are no longer read. List every '
                   'channel in one line like channels = ["herd", "general"]; none is a default.')
    listed = entry.get("channels")
    if not isinstance(listed, list) or not 1 <= len(listed) <= CHANNELS_MAX or \
            not all(isinstance(c, str) and CHANNEL.match(c) for c in listed):
        raise _bad(f'workspace "{ws}" needs a line like channels = ["herd", "general"]: one to '
                   f'{CHANNELS_MAX} channel names (lowercase, digits, hyphens).')
    return [c for i, c in enumerate(listed) if c not in listed[:i]]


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
            raise _bad("each [[workspace]] must be a section with name and channels.")
        ws = entry.get("name")
        if not isinstance(ws, str) or not WORKSPACE.match(ws):
            raise _bad('each [[workspace]] needs a name such as name = "research" (lowercase, digits, hyphens).')
        channels = _channels(entry, ws)
        about = _note(entry.get("about", ""), f'in workspace "{ws}", about', ABOUT_MAX)
        use = entry.get("use", {})
        if not isinstance(use, dict) or len(use) > USE_MAX_CHANNELS or not all(CHANNEL.match(k) for k in use):
            raise _bad(f'in workspace "{ws}", [workspace.use] must be lines like herd = "what this project '
                       f'uses #herd for", for up to {USE_MAX_CHANNELS} channels.')
        use = {k: _note(v, f'in workspace "{ws}", the note for #{k}', USE_MAX) for k, v in use.items()}
        refs.append(WorkspaceRef(ws, channels, about, use))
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


def linked_roots() -> list[Path]:
    """Every repo this machine's owner has linked."""
    return [Path(root) for root in sorted(_links())]


def unlink(project: Project) -> bool:
    links = _links()
    if str(project.root) not in links:
        return False
    del links[str(project.root)]
    config.write_json(config.paths().links_file, {"links": links})
    return True
