"""Commands: setup, link, unlink, status, install, uninstall, mcp."""
from __future__ import annotations

import argparse
import getpass
import os
import socket
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__, config, keys, project
from .client import Client, NotAllowed, NotFound, WigwagError

PAIR_WAIT_SECONDS = 600
PAIR_CHECK_SECONDS = 3


@dataclass
class Env:
    """Everything a command touches from outside, so tests can stand in for it."""
    transport: Any = None
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    out: Any = None
    stdin: Any = None
    cwd: Path | None = None
    interactive: bool | None = None
    claude: Any = None          # stands in for the claude_code module

    def say(self, text: str = "") -> None:
        print(text, file=self.out or sys.stdout, flush=True)

    def here(self) -> Path:
        return Path(self.cwd) if self.cwd else Path.cwd()

    def is_interactive(self) -> bool:
        if self.interactive is not None:
            return self.interactive
        return sys.stdin.isatty()

    def ask(self, prompt: str) -> str:
        print(prompt, end="", file=self.out or sys.stdout, flush=True)
        return (self.stdin or sys.stdin).readline().strip()


def _server_ok(url: str) -> bool:
    parts = urlparse(url)
    if not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")


def _default_name() -> str:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return f"{user}@{socket.gethostname()}"[:64]


def _client(env: Env, server: str, machine_id: str | None, key) -> Client:
    return Client(server, machine_id, key, env.clock, transport=env.transport)


def _load_or_create_key(env: Env):
    path = config.paths().key_file
    if path.exists():
        return keys.load(path)
    key = keys.create(path)
    env.say(f"Created this machine's key at {path} (readable only by this account).")
    return key


def cmd_setup(args, env: Env) -> int:
    saved = config.load()
    server = (args.server or saved.get("server") or config.DEFAULT_SERVER).rstrip("/")
    if not _server_ok(server):
        env.say(f"The server address must start with https:// (got {server!r}).")
        return 2
    try:
        key = _load_or_create_key(env)
    except keys.KeyFileError as exc:
        env.say(str(exc))
        return 1
    try:
        machine_id = saved.get("machine_id") if saved.get("server") == server else None
        if machine_id:
            try:
                state = _client(env, server, machine_id, key).get("/v1/machines/self")
            except (NotAllowed, NotFound):
                state = {"status": "gone"}
            if state.get("status") == "active":
                env.say(f"This machine is already set up with {server} (owner: {state.get('owner') or 'unknown'}).")
                return _finish(env, args)
            env.say("This machine's earlier enrollment is no longer usable. Enrolling it again with the same key.")
        name = args.name or saved.get("name") or _default_name()
        reply = _client(env, server, None, key).post("/v1/machines", {"public_key": keys.public_b64(key),
                                                                      "name": name})
        machine_id = reply["machine_id"]
        env.say("")
        env.say(f"    Pairing code:  {reply['pairing_code']}")
        env.say("")
        env.say(f"Sign in at {reply.get('approve_at') or server} and enter this code under My machines.")
        env.say(f"Waiting up to {PAIR_WAIT_SECONDS // 60} minutes for approval...")
        client = _client(env, server, machine_id, key)
        deadline = env.clock() + PAIR_WAIT_SECONDS
        while True:
            state = client.get("/v1/machines/self")
            if state.get("status") == "active":
                break
            if env.clock() >= deadline:
                env.say('The code was not approved in time. Run "wigwag setup" again for a new code.')
                return 1
            env.sleep(PAIR_CHECK_SECONDS)
        config.save({"server": server, "machine_id": machine_id, "name": name})
        env.say(f"Approved. This machine now acts for {state.get('owner') or 'its owner'}.")
        return _finish(env, args)
    except WigwagError as exc:
        env.say(exc.message)
        return 1


def _finish(env: Env, args) -> int:
    """Setup touches nothing in Claude Code: each repo opts in with "wigwag link"."""
    env.say('Next: in each repo that has a .wigwag file, run "wigwag link" once. '
            "That lets its agents use Wigwag and adds the helper to Claude Code for that repo only.")
    return 0


def _claude(env: Env):
    if env.claude is not None:
        return env.claude
    from . import claude_code
    return claude_code


def _skip_claude(args) -> bool:
    return bool(getattr(args, "no_claude_code", False) or os.environ.get("WIGWAG_NO_CLAUDE_CODE"))


def _say_all(env: Env, lines, indent: str = "") -> None:
    for line in lines:
        env.say(indent + line)


def _add_to_claude_code(env: Env, root: Path) -> None:
    """Give sessions in this repo the helper and its hooks. Linking itself already succeeded."""
    try:
        _say_all(env, _claude(env).install(root))
        _move_machine_wide(env, root)
    except Exception as exc:  # noqa: BLE001 - say what is left to do
        env.say(f"Could not register with Claude Code ({type(exc).__name__}: {exc}).")
        env.say('Run "wigwag install" in this repo later to try again.')


def _move_machine_wide(env: Env, done: Path | None) -> None:
    """Version 0.1.0 added the helper and hooks to every Claude Code session on the machine.
    If that is still there, take it out and add them to each linked repo instead."""
    removed = _claude(env).remove_machine_wide()
    if not removed:
        return
    _say_all(env, removed)
    for root in project.linked_roots():
        if done is not None and root == Path(done):
            continue
        if (root / project.FILE).is_file():
            env.say(f"Linked repo {root}:")
            _say_all(env, _claude(env).install(root), "  ")


def _project(env: Env):
    """(project, None) or (None, message)."""
    try:
        found = project.resolve(env.here())
    except project.ProjectFileError as exc:
        return None, str(exc)
    if found is None:
        return None, "There is no .wigwag file in this folder or above it."
    return found, None


def cmd_link(args, env: Env) -> int:
    found, problem = _project(env)
    if problem:
        env.say(problem)
        return 1
    env.say(f"Project \"{found.name}\" at {found.root} names:")
    for ws in found.workspaces:
        env.say(f"  workspace \"{ws.name}\", following {', '.join('#' + c for c in ws.channels)}")
        for channel, text in ws.use.items():
            env.say(f"    #{channel}: {text}")
    if not args.yes:
        if not env.is_interactive():
            env.say("Not linked: this needs a yes. Run it in a terminal, or add --yes.")
            return 1
        answer = env.ask("Let agents in this repo use these workspaces from this machine? [y/N] ")
        if answer.lower() not in ("y", "yes"):
            env.say("Not linked.")
            return 1
    project.link(found)
    env.say("Linked. Agents started in this repo can now use Wigwag.")
    if _skip_claude(args):
        env.say('Skipped Claude Code. Run "wigwag install" in this repo when you want its sessions to use this.')
    else:
        _add_to_claude_code(env, found.root)
    return 0


def cmd_unlink(args, env: Env) -> int:
    found, problem = _project(env)
    if problem:
        env.say(problem)
        return 1
    env.say("Unlinked." if project.unlink(found) else "This repo was not linked.")
    if not _skip_claude(args):
        _say_all(env, _claude(env).uninstall(found.root))
    return 0


def cmd_status(args, env: Env) -> int:
    saved = config.load()
    env.say(f"wigwag {__version__}")
    if not saved.get("machine_id"):
        env.say('This machine is not set up. Run "wigwag setup".')
    else:
        env.say(f"Server:  {saved['server']}")
        env.say(f"Machine: {saved.get('name', '')} ({saved['machine_id']})")
        try:
            key = keys.load(config.paths().key_file)
            state = _client(env, saved["server"], saved["machine_id"], key).get("/v1/machines/self")
            env.say(f"Status:  {state.get('status')}" + (f", owner {state['owner']}" if state.get("owner") else ""))
        except (WigwagError, keys.KeyFileError) as exc:
            env.say(f"Status:  {getattr(exc, 'message', str(exc))}")
    found, problem = _project(env)
    if problem:
        env.say(f"Project: {problem}")
    else:
        names = ", ".join(w.name for w in found.workspaces)
        state = "linked" if found.linked else 'not linked (run "wigwag link")'
        env.say(f"Project: {found.name} -> {names}; {state}")
    return 0


def cmd_mcp(args, env: Env) -> int:
    from . import tools
    return tools.serve(env)


def cmd_install(args, env: Env) -> int:
    """Add the helper and its hooks to Claude Code for this repo, which must be linked."""
    found, problem = _project(env)
    if problem or not found.linked:
        _move_machine_wide(env, None)
        env.say(problem or 'This repo is not linked. Run "wigwag link" in it; that also adds it to Claude Code.')
        return 1
    _add_to_claude_code(env, found.root)
    return 0


def cmd_uninstall(args, env: Env) -> int:
    """Remove the helper and its hooks from Claude Code: for this repo, or with --all for every
    linked repo. Anything machine-wide left by version 0.1.0 goes too. Links are kept."""
    found, _ = _project(env)
    roots = project.linked_roots() if args.all else ([found.root] if found else [])
    lines = list(_claude(env).remove_machine_wide())
    for root in roots:
        lines += _claude(env).uninstall(root)
    _say_all(env, lines or ["Nothing of Wigwag's was registered with Claude Code here."])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wigwag", description="Connects coding agents to a Wigwag message board.")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    sub = parser.add_subparsers(dest="command")
    setup = sub.add_parser("setup", help="enroll this machine (once per login account)")
    setup.add_argument("--server", help=f"the server's address (default {config.DEFAULT_SERVER})")
    setup.add_argument("--name", help="what to call this machine")
    setup.add_argument("--no-claude-code", action="store_true", help=argparse.SUPPRESS)   # setup no longer registers
    setup.set_defaults(fn=cmd_setup)
    link = sub.add_parser("link", help="let agents in this repo use the workspaces its .wigwag file names")
    link.add_argument("--yes", action="store_true", help="do not ask")
    link.add_argument("--no-claude-code", action="store_true",
                      help="do not add the helper and its hooks to Claude Code for this repo")
    link.set_defaults(fn=cmd_link)
    sub.add_parser("unlink", help="undo link for this repo, and take it out of Claude Code").set_defaults(fn=cmd_unlink)
    sub.add_parser("status", help="show this machine's and this repo's state").set_defaults(fn=cmd_status)
    sub.add_parser("mcp", help="run as an MCP server over stdio (Claude Code starts this)").set_defaults(fn=cmd_mcp)
    sub.add_parser("install", help="add the helper and its hooks to Claude Code for this linked repo"
                   ).set_defaults(fn=cmd_install)
    uninstall = sub.add_parser("uninstall", help="remove the helper and its hooks from Claude Code for this repo")
    uninstall.add_argument("--all", action="store_true", help="for every linked repo on this machine")
    uninstall.set_defaults(fn=cmd_uninstall)
    return parser


def main(argv=None, *, env: Env | None = None) -> int:
    env = env or Env()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.version:
        env.say(f"wigwag {__version__}")
        return 0
    if not getattr(args, "fn", None):
        parser.print_help(env.out or sys.stdout)
        return 2
    return args.fn(args, env)


if __name__ == "__main__":
    sys.exit(main())
