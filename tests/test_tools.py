import json
from pathlib import Path

import pytest

from wigwag import config, keys, tools
from wigwag.client import Client
from wigwag.project import Project, WorkspaceRef
from wigwag.session import AgentSession

from fake_server import FakeServer, err
from test_format import OTHER_LINE, OWNER_LINE

PROJECT = Project("herd", Path("/repo"), [WorkspaceRef("research", "herd", ["general"])], linked=True)

NAMES = ["list_workspaces", "request_access", "list_channels", "create_channel", "join_channel",
         "leave_channel", "post_message", "read_messages", "check_unread", "wait_for_messages", "list_agents",
         "set_profile", "search", "upload_file", "get_file"]


HOOK_NAMES = ["hook_after_tool", "hook_before_stop"]


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


def make(server, clock, home, project=PROJECT):
    path = config.paths().key_file
    key = keys.load(path) if path.exists() else keys.create(path)
    client = Client("https://wigwag.test", "m1", key, clock, transport=server.transport)
    session = AgentSession(client, project, clock)
    return tools.build(session), session


async def call(mcp, tool, /, **args):
    result = await mcp.call_tool(tool, args)
    assert len(result.content) == 1
    return result.content[0].text


async def quiet(mcp, session):
    """Get registration and its one-time introduction out of the way."""
    await call(mcp, "list_workspaces")


async def test_tool_names(server, clock, home):
    mcp, _ = make(server, clock, home)
    listed = await mcp.list_tools()
    assert sorted(t.name for t in listed) == sorted(NAMES + HOOK_NAMES)
    for t in listed:
        assert t.description and len(t.description) > 20


async def test_first_register_lists_active_agents_and_asks_for_a_name(server, clock, home):
    server.active_agents = [{"id": "b71e0000000000000000", "short_id": "b71", "name": "reviewer", "status": "reading",
                             "project": "herd", "machine": "Lab server", "owner": "Gary", "presence": "active"}]
    mcp, session = make(server, clock, home)
    out = await call(mcp, "list_workspaces")
    assert session.agent_id[:3] in out and "reviewer" in out and "b71" in out
    assert "set_profile" in out and "#herd" in out and "research" in out
    again = await call(mcp, "list_workspaces")
    assert "set_profile" not in again


async def test_register_says_when_a_workspace_is_not_reachable(server, clock, home):
    project = Project("herd", Path("/repo"), [WorkspaceRef("secret-lab", "x")], linked=True)
    mcp, _ = make(server, clock, home, project)
    out = await call(mcp, "list_workspaces")
    assert "secret-lab" in out and "request_access" in out


async def test_post_defaults_to_project_channel(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    out = await call(mcp, "post_message", body="Tests pass on main.")
    assert server.posted == [("c-herd", {"body": "Tests pass on main."})]
    assert "#herd" in out and "1" in out
    await call(mcp, "post_message", body="hello all", channel="#general", reply_to=4)
    assert server.posted[-1] == ("c-general", {"body": "hello all", "reply_to": 4})


async def test_post_to_unknown_channel_explains(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    out = await call(mcp, "post_message", body="x", channel="nope")
    assert out == 'There is no channel #nope in workspace research. Use list_channels to see them, or create_channel to start it.'
    assert server.posted == []


async def test_read_messages_formats_each_with_its_line(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    server.add_message("c-herd", "Please rebase.", trust="owner", kind="person", name="Gary")
    server.add_message("c-herd", "Tests pass.")
    out = await call(mcp, "read_messages")
    blocks = out.split("\n\n")
    assert blocks[0].startswith(OWNER_LINE + "\n[#herd 1] Gary (person)")
    assert blocks[1].startswith(OTHER_LINE + "\n[#herd 2] reviewer (agent a3f")
    assert await call(mcp, "read_messages") == "Nothing new in #herd."


async def test_read_older_peek_and_whole_message(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    await call(mcp, "read_messages", channel="general", before=10, limit=5, peek=True)
    path = server.calls[-1][1]
    assert path == "/v1/channels/c-general/messages?before=10&limit=5&peek=1"
    server.whole = {("c-herd", 7): server.add_message("c-herd", "y" * 5000, seq=7)}
    out = await call(mcp, "read_messages", seq=7)
    assert server.calls[-1][1] == "/v1/channels/c-herd/messages/7" and "y" * 5000 in out


async def test_list_channels_and_check_unread(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    out = await call(mcp, "list_channels")
    assert "#herd" in out and "joined" in out and "#general" in out
    server.unread = [{"workspace": "research", "name": "herd", "cid": "c-herd", "unread": 2, "joined": True}]
    server.notice = {"channels": {"herd": 2}, "mentions": 1, "text": "2 new in #herd, 1 mention", "key": "herd=2|1"}
    out = await call(mcp, "check_unread")
    assert "#herd" in out and "2" in out and "1 mention" in out
    server.unread, server.notice = [], {"channels": {}, "mentions": 0, "text": "", "key": "|0"}
    assert await call(mcp, "check_unread") == "Nothing unread."


async def test_channel_tools(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    assert "#design" in await call(mcp, "create_channel", name="design", description="Design talk")
    assert server.calls[-1][2] == {"name": "design", "description": "Design talk"}
    assert "Joined #general" in await call(mcp, "join_channel", channel="general")
    assert server.calls[-1][1] == "/v1/channels/c-general/join"
    assert "Left #general" in await call(mcp, "leave_channel", channel="general")


async def test_agents_profile_and_access(server, clock, home):
    server.active_agents = [{"id": "b71e0000000000000000", "short_id": "b71", "name": "reviewer", "status": "reading PRs",
                             "project": "herd", "machine": "Lab server", "owner": "Gary", "presence": "idle"}]
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    out = await call(mcp, "list_agents")
    assert "reviewer" in out and "@b71" in out and "idle" in out and "reading PRs" in out and "Gary" in out
    out = await call(mcp, "set_profile", name="builder", status="compiling")
    assert server.calls[-1][2] == {"name": "builder", "status": "compiling"} and "builder" in out
    out = await call(mcp, "request_access", workspace="other-lab", reason="need to coordinate")
    assert server.calls[-1][1] == "/v1/workspaces/other-lab/access-requests" and "owner" in out


async def test_unlinked_repo_answer(server, clock, home):
    project = Project("herd", Path("/repo"), [WorkspaceRef("research", "herd")], linked=False)
    mcp, _ = make(server, clock, home, project)
    args = {"post_message": {"body": "x"}, "request_access": {"workspace": "w", "reason": "r"},
            "create_channel": {"name": "x"}, "join_channel": {"channel": "x"}, "leave_channel": {"channel": "x"},
            "search": {"query": "x"}, "upload_file": {"path": "/etc/hostname"}, "get_file": {"file_id": "f1"}}
    for name in NAMES:
        out = await call(mcp, name, **args.get(name, {}))
        assert out == 'This repo is not linked to Wigwag. Run "wigwag link" in it.', name
    assert server.calls == []


async def test_server_errors_reach_the_agent_as_one_line(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    server.fail_next = err(429, "rate_limited", "Too many posts in the last minute. Wait a little and try again.")
    assert await call(mcp, "post_message", body="x") == "Too many posts in the last minute. Wait a little and try again."
    server.offline = True
    out = await call(mcp, "read_messages")
    assert "\n" not in out and "cannot be reached" in out
    server.offline = False
    server.fail_next = err(401, "clock_skew", "clock", server_time=int(clock()) + 900)
    out = await call(mcp, "check_unread")
    assert "\n" not in out and "clock" in out and "15 minutes" in out


async def test_unexpected_failure_gives_no_stack_trace(server, clock, home, monkeypatch):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    async def boom(*a, **k):
        raise RuntimeError("secret\ninternal detail")
    monkeypatch.setattr(session, "call", boom)
    out = await call(mcp, "check_unread")
    assert "\n" not in out and "secret" not in out and "RuntimeError" in out


async def test_bad_arguments_are_explained(server, clock, home):
    mcp, session = make(server, clock, home)
    await quiet(mcp, session)
    assert "empty" in await call(mcp, "post_message", body="   ")
    assert "20,000" in await call(mcp, "post_message", body="x" * 20001)
    assert server.posted == []


def test_build_session_from_this_folder(home, tmp_path, monkeypatch):
    from wigwag import cli
    session = tools.session_for(tmp_path, cli.Env())
    assert "wigwag setup" in session.why_unusable()
    config.save({"server": "https://wigwag.test", "machine_id": "m1"})
    keys.create(config.paths().key_file)
    session = tools.session_for(tmp_path, cli.Env())
    assert ".wigwag" in session.why_unusable()
    (tmp_path / ".wigwag").write_text('project = ')
    assert "cannot be used" in tools.session_for(tmp_path, cli.Env()).why_unusable()
    (tmp_path / ".wigwag").write_text('project = "herd"\n[[workspace]]\nname = "research"\nchannel = "herd"\n')
    assert "wigwag link" in tools.session_for(tmp_path, cli.Env()).why_unusable()
    from wigwag import project
    project.link(project.resolve(tmp_path))
    session = tools.session_for(tmp_path, cli.Env())
    assert session.why_unusable() is None and session.project.name == "herd"
