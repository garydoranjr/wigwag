"""Registers the helper and its hooks with Claude Code, one repo at a time.

Only repos that opt in with "wigwag link" get them, so sessions anywhere else never see Wigwag:
the MCP server is added at Claude Code's local scope for that repo
("claude mcp add --scope local wigwag -- wigwag mcp", run in the repo), and two hooks that call
the helper's own hook tools go in the repo's .claude/settings.local.json, which is this
machine's and is not committed.

Version 0.1.0 registered both for every session on the machine. `remove_machine_wide` takes
that out.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

SERVER = "wigwag"
HOOKS = {"PostToolUse": "hook_after_tool", "Stop": "hook_before_stop"}
MANUAL = "claude mcp add --scope local wigwag -- wigwag mcp"


def user_settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "settings.json"


def repo_settings_path(root: Path) -> Path:
    return Path(root) / ".claude" / "settings.local.json"


def _run(argv: list[str], cwd: Path | None = None) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return done.returncode, (done.stderr or done.stdout or "").strip()


def _entry(tool: str) -> dict:
    return {"hooks": [{"type": "mcp_tool", "server": SERVER, "tool": tool}]}


def _is_ours(hook) -> bool:
    return isinstance(hook, dict) and hook.get("type") == "mcp_tool" and hook.get("server") == SERVER \
        and hook.get("tool") in HOOKS.values()


def _load(path: Path):
    """(settings dict, None) or (None, why it cannot be used)."""
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"{path} is not valid JSON, so it was left alone."
    if not isinstance(data, dict):
        return None, f"{path} is not valid JSON settings, so it was left alone."
    return data, None


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.wigwag-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _has(groups, tool: str) -> bool:
    return any(_is_ours(h) and h.get("tool") == tool
               for g in groups if isinstance(g, dict) for h in (g.get("hooks") or []))


def _add_hooks(path: Path) -> list[str]:
    data, problem = _load(path)
    if problem:
        return [problem, "Add the two wigwag hooks by hand; the README shows them."]
    hooks = data.setdefault("hooks", {})
    changed = False
    if isinstance(hooks, dict):
        for event, tool in HOOKS.items():
            groups = hooks.setdefault(event, [])
            if isinstance(groups, list) and not _has(groups, tool):
                groups.append(_entry(tool))
                changed = True
    if not changed:
        return [f"The Wigwag hooks were already in {path}."]
    _save(path, data)
    return [f"Added the Wigwag hooks to {path}."]


def _drop_hooks(path: Path, *, delete_if_empty: bool = False) -> bool:
    """Take our hooks out of one settings file, leaving everything else. True if any were there."""
    data, problem = _load(path)
    if problem or not isinstance(data.get("hooks"), dict):
        return False
    hooks, found = data["hooks"], False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                inner = [h for h in group["hooks"] if not _is_ours(h)]
                if len(inner) != len(group["hooks"]):
                    found = True
                    if not inner:
                        continue                      # the group held only ours
                    group = {**group, "hooks": inner}
            kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not found:
        return False
    if not hooks:
        del data["hooks"]
    if not data and delete_if_empty:
        path.unlink()
    else:
        _save(path, data)
    return True


def install(root: Path, *, run=_run, claude: str | None = "auto", wigwag: str | None = "auto") -> list[str]:
    """Give sessions started in this repo the helper and the two hooks. Safe to run again.
    Returns lines to show."""
    root = Path(root)
    claude = shutil.which("claude") if claude == "auto" else claude
    wigwag = (shutil.which("wigwag") or "wigwag") if wigwag == "auto" else wigwag
    lines: list[str] = []
    if claude:
        code, err = run([claude, "mcp", "add", "--scope", "local", SERVER, "--", wigwag, "mcp"], root)
        if code == 0:
            lines.append("Registered the wigwag helper with Claude Code for this repo only.")
        elif "already" in err.lower():
            lines.append("The wigwag helper was already registered with Claude Code for this repo.")
        else:
            lines.append(f"Could not register the helper with Claude Code: {err[:200]}")
            lines.append(f"To do it by hand, run this in the repo: {MANUAL}")
    else:
        lines.append(f"Claude Code was not found on this machine. Once it is installed, run this in the repo: {MANUAL}")
    return lines + _add_hooks(repo_settings_path(root))


def uninstall(root: Path, *, run=_run, claude: str | None = "auto") -> list[str]:
    """Remove from this repo only what install added."""
    root = Path(root)
    claude = shutil.which("claude") if claude == "auto" else claude
    lines: list[str] = []
    if claude and run([claude, "mcp", "remove", "--scope", "local", SERVER], root)[0] == 0:
        lines.append("Removed the wigwag helper from Claude Code for this repo.")
    path = repo_settings_path(root)
    if _drop_hooks(path, delete_if_empty=True):
        lines.append(f"Removed the Wigwag hooks from {path}.")
    return lines


def remove_machine_wide(path: Path | None = None, *, run=_run, claude: str | None = "auto") -> list[str]:
    """Take out what version 0.1.0 added for every session on the machine. Says nothing when
    there was nothing to remove."""
    path = path or user_settings_path()
    claude = shutil.which("claude") if claude == "auto" else claude
    lines: list[str] = []
    if claude and run([claude, "mcp", "remove", "--scope", "user", SERVER], None)[0] == 0:
        lines.append("Removed the machine-wide wigwag helper from Claude Code; it is now added per repo.")
    if _drop_hooks(path):
        lines.append(f"Removed the machine-wide Wigwag hooks from {path}; they are now added per repo.")
    return lines
