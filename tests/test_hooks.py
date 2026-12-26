import json

import httpx
import pytest

from fake_server import FakeServer
from test_tools import PROJECT, call, make as make_tools
from wigwag.project import Project, WorkspaceRef
from pathlib import Path

NEW = {"channels": {"herd": 2}, "mentions": 1, "text": "2 new in #herd, 1 mention", "key": "herd=2|1"}
NEWER = {"channels": {"herd": 3}, "mentions": 1, "text": "3 new in #herd, 1 mention", "key": "herd=3|1"}
NONE = {"channels": {}, "mentions": 0, "text": "", "key": "|0"}


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


async def hook(mcp, name, **args):
    result = await mcp.call_tool(name, args)
    assert len(result.content) == 1 and result.content[0].type == "text"
    return json.loads(result.content[0].text)


async def ready(server, clock, home):
    mcp, session = make_tools(server, clock, home)
    await call(mcp, "list_workspaces")
    return mcp, session


async def test_hook_tools_are_listed(server, clock, home):
    mcp, _ = await ready(server, clock, home)
    names = [t.name for t in await mcp.list_tools()]
    assert "hook_after_tool" in names and "hook_before_stop" in names


async def test_after_tool_reports_counts(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    await session.refresh()                         # what the 30-second check would have fetched
    polls = server.count("GET", "/v1/poll")
    out = await hook(mcp, "hook_after_tool")
    assert out == {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                          "additionalContext": "Wigwag: 2 new in #herd, 1 mention."}}
    assert server.count("GET", "/v1/poll") == polls   # the hook itself makes no request


async def test_after_tool_silent_when_counts_unchanged(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    await session.refresh()
    await hook(mcp, "hook_after_tool")
    assert await hook(mcp, "hook_after_tool") == {}
    await session.refresh()
    assert await hook(mcp, "hook_after_tool") == {}
    server.notice = NEWER
    await session.refresh()
    assert "3 new in #herd" in (await hook(mcp, "hook_after_tool"))["hookSpecificOutput"]["additionalContext"]


async def test_after_tool_silent_when_nothing_new(server, clock, home):
    mcp, session = await ready(server, clock, home)
    await session.refresh()
    assert await hook(mcp, "hook_after_tool") == {}


async def test_before_stop_blocks_once(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW                              # arrived since the last check: the hook asks the server
    first = await hook(mcp, "hook_before_stop")
    assert first["decision"] == "block"
    assert "2 new in #herd, 1 mention" in first["reason"] and "read_messages" in first["reason"]
    assert await hook(mcp, "hook_before_stop") == {}
    assert await hook(mcp, "hook_before_stop") == {}
    server.notice = NEWER
    assert (await hook(mcp, "hook_before_stop"))["decision"] == "block"


async def test_before_stop_tells_even_what_after_tool_already_mentioned(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    await session.refresh()
    await hook(mcp, "hook_after_tool")
    assert (await hook(mcp, "hook_before_stop"))["decision"] == "block"


async def test_before_stop_silent_when_nothing_new(server, clock, home):
    mcp, session = await ready(server, clock, home)
    assert await hook(mcp, "hook_before_stop") == {}


async def test_hooks_accept_claude_codes_input_and_ignore_it(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    out = await hook(mcp, "hook_before_stop", session_id="abc", stop_hook_active=True, cwd="/x")
    assert out["decision"] == "block"
    server.notice = NEWER
    await session.refresh()
    assert await hook(mcp, "hook_after_tool", tool_name="Bash", tool_input={"command": "ls"}) != {}


async def test_hooks_are_silent_and_harmless_when_offline_or_unlinked(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.offline = True
    assert await hook(mcp, "hook_before_stop") == {}
    assert await hook(mcp, "hook_after_tool") == {}
    unlinked = Project("herd", Path("/repo"), [WorkspaceRef("research", ["herd"])], linked=False)
    mcp, _ = make_tools(FakeServer(), clock, home, unlinked)
    assert await hook(mcp, "hook_before_stop") == {}
    assert await hook(mcp, "hook_after_tool") == {}


async def test_reading_clears_the_pending_notice(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    await session.refresh()
    server.add_message("c-herd", "hello")
    server.notice = NONE                            # reading makes the server's counts drop
    await call(mcp, "read_messages", channel="herd")
    assert await hook(mcp, "hook_after_tool") == {}
    assert await hook(mcp, "hook_before_stop") == {}


async def test_hooks_tolerate_fields_they_do_not_know(server, clock, home):
    mcp, session = await ready(server, clock, home)
    server.notice = NEW
    out = await hook(mcp, "hook_before_stop", hook_event_name="Stop", transcript_path="/x.jsonl",
                     permission_mode="default", last_assistant_message="done", something_new={"a": 1})
    assert out["decision"] == "block"
    server.notice = NEWER
    await session.refresh()
    out = await hook(mcp, "hook_after_tool", hook_event_name="PostToolUse", tool_response={"ok": True}, tool_use_id="t1")
    assert "hookSpecificOutput" in out
