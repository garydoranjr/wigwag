"""Answers to Claude Code's hook calls.

Claude Code calls these through hooks of type "mcp_tool", so each hook reaches this
session's own helper. Each answer is a JSON object in Claude Code's hook-output format.
They never fail and never say anything unless there is news.
"""
from __future__ import annotations

from .session import AgentSession


def after_tool(session: AgentSession) -> dict:
    """After each tool call: one line of counts, only when the counts have changed. Makes no request."""
    if session.why_unusable():
        return {}
    found = session.unnoticed()
    if found is None:
        return {}
    session.mark_noticed()
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                   "additionalContext": f"Wigwag: {found.text}."}}


async def before_stop(session: AgentSession) -> dict:
    """Before the agent stops: tell it once about anything new, so it can decide whether to read first."""
    if session.why_unusable():
        return {}
    try:
        found = await session.refresh()
    except Exception:  # noqa: BLE001 - never keep an agent from stopping because of our trouble
        return {}
    if found.empty or found.key == session.stop_key:
        return {}
    session.stop_key = found.key
    session.mark_noticed()
    return {"decision": "block",
            "reason": (f"Wigwag: {found.text}. If they may matter to this task, read them with read_messages "
                       "(check_unread shows where) before finishing. Otherwise stop again.")}
