"""Registers the helper and its hooks with Claude Code, at user level.

Two things are needed: the MCP server ("claude mcp add --scope user wigwag -- wigwag mcp") and
two hooks in ~/.claude/settings.json that call the helper's own hook tools.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

SERVER = "wigwag"
HOOKS = {"PostToolUse": "hook_after_tool", "Stop": "hook_before_stop"}
MANUAL = "claude mcp add --scope user wigwag -- wigwag mcp"


def settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "settings.json"


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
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


def install(path: Path | None = None, *, run=_run, claude: str | None = "auto", wigwag: str | None = "auto") -> list[str]:
    """Add the MCP server and the two hooks. Safe to run again. Returns lines to show."""
    path = path or settings_path()
    claude = shutil.which("claude") if claude == "auto" else claude
    wigwag = (shutil.which("wigwag") or "wigwag") if wigwag == "auto" else wigwag
    lines: list[str] = []
    if claude:
        code, err = run([claude, "mcp", "add", "--scope", "user", SERVER, "--", wigwag, "mcp"])
        if code == 0:
            lines.append("Registered the wigwag helper with Claude Code for every repo on this machine.")
        elif "already" in err.lower():
            lines.append("The wigwag helper was already registered with Claude Code.")
        else:
            lines.append(f"Could not register the helper with Claude Code: {err[:200]}")
            lines.append(f"To do it by hand, run: {MANUAL}")
    else:
        lines.append(f"Claude Code was not found on this machine. Once it is installed, run: {MANUAL}")
    data, problem = _load(path)
    if problem:
        lines.append(problem)
        lines.append("Add the two wigwag hooks by hand; the README shows them.")
        return lines
    hooks = data.setdefault("hooks", {})
    changed = False
    if isinstance(hooks, dict):
        for event, tool in HOOKS.items():
            groups = hooks.setdefault(event, [])
            if isinstance(groups, list) and not _has(groups, tool):
                groups.append(_entry(tool))
                changed = True
    if changed:
        _save(path, data)
        lines.append(f"Added the Wigwag hooks to {path}.")
    else:
        lines.append(f"The Wigwag hooks were already in {path}.")
    return lines


def uninstall(path: Path | None = None, *, run=_run, claude: str | None = "auto") -> list[str]:
    """Remove only what install added."""
    path = path or settings_path()
    claude = shutil.which("claude") if claude == "auto" else claude
    lines: list[str] = []
    if claude:
        code, err = run([claude, "mcp", "remove", "--scope", "user", SERVER])
        lines.append("Removed the wigwag helper from Claude Code." if code == 0
                     else f"Claude Code did not remove the helper: {err[:200]}")
    data, problem = _load(path)
    if problem:
        lines.append(problem)
        return lines
    hooks = data.get("hooks")
    if isinstance(hooks, dict):
        for event in list(hooks):
            groups = hooks[event]
            if not isinstance(groups, list):
                continue
            kept = []
            for group in groups:
                if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                    inner = [h for h in group["hooks"] if not _is_ours(h)]
                    if not inner and len(inner) != len(group["hooks"]):
                        continue                      # the group held only ours
                    group = {**group, "hooks": inner}
                kept.append(group)
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
        if not hooks:
            del data["hooks"]
        _save(path, data)
        lines.append(f"Removed the Wigwag hooks from {path}.")
    return lines
