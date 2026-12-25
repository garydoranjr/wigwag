import asyncio
from pathlib import Path

import httpx
import pytest

from wigwag import keys, config
from wigwag.client import Client, NotAllowed, Offline
from wigwag.project import Project, WorkspaceRef
from wigwag.session import AgentSession, NotLinked

from fake_server import FakeServer, err


class Sleeper:
    """Stands in for asyncio.sleep: records each wait, moves the clock, and ends the loop after `limit` waits."""

    def __init__(self, clock, limit):
        self.clock, self.limit, self.waits, self.at = clock, limit, [], []

    async def __call__(self, seconds):
        if len(self.waits) >= self.limit:
            raise asyncio.CancelledError
        self.waits.append(seconds)
        self.clock.advance(seconds)
        self.at.append(self.clock() - 1_800_000_000)
        await asyncio.sleep(0)


PROJECT = Project("herd", Path("/repo"), [WorkspaceRef("research", "herd", ["general"])], linked=True)


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


def make(server, clock, home, *, project=PROJECT, limit=0):
    key = keys.create(config.paths().key_file) if not config.paths().key_file.exists() else keys.load(config.paths().key_file)
    client = Client("https://wigwag.test", "m1", key, clock, transport=server.transport)
    sleeper = Sleeper(clock, limit)
    return AgentSession(client, project, clock, sleep=sleeper), sleeper


async def run_loop(session):
    await session.start()
    try:
        await session._task
    except asyncio.CancelledError:
        pass


async def test_registers_once_on_first_call(server, clock, home):
    session, _ = make(server, clock, home)
    assert session.agent_id is None
    await session.call("GET", "/v1/workspaces")
    await session.call("GET", "/v1/workspaces")
    assert server.count("POST", "/v1/agents") == 1
    assert session.agent_id == server.agents[0]
    body = [c[2] for c in server.calls if c[1] == "/v1/agents"][0]
    assert body == {"project": "herd", "workspaces": [{"name": "research", "channel": "herd", "join": ["general"]}]}
    last = server.calls[-1]
    assert last[3]["wigwag-agent"] == session.agent_id


async def test_concurrent_first_calls_register_once(server, clock, home):
    session, _ = make(server, clock, home)
    await asyncio.gather(*(session.call("GET", "/v1/workspaces") for _ in range(5)))
    assert server.count("POST", "/v1/agents") == 1


async def test_start_registers_in_the_background_and_checks_every_30_seconds(server, clock, home):
    session, sleeper = make(server, clock, home, limit=3)
    await run_loop(session)
    assert server.count("POST", "/v1/agents") == 1
    assert sleeper.waits == [30, 30, 30] and sleeper.at == [30, 60, 90]
    assert server.count("GET", "/v1/poll") == 3


async def test_poll_result_becomes_the_notice(server, clock, home):
    server.notice = {"channels": {"herd": 2}, "mentions": 1, "text": "2 new in #herd, 1 mention", "key": "herd=2|1"}
    session, _ = make(server, clock, home, limit=1)
    await run_loop(session)
    n = session.notice()
    assert (n.channels, n.mentions, n.text) == ({"herd": 2}, 1, "2 new in #herd, 1 mention")
    assert session.unnoticed() is n
    session.mark_noticed()
    assert session.unnoticed() is None
    server.notice = {"channels": {"herd": 3}, "mentions": 1, "text": "3 new in #herd, 1 mention", "key": "herd=3|1"}
    await session.refresh()
    assert session.unnoticed().channels == {"herd": 3}


async def test_offline_backs_off_and_recovers(server, clock, home):
    session, sleeper = make(server, clock, home, limit=8)
    await session.call("GET", "/v1/workspaces")           # registered while online
    polls = {"n": 0}

    def flaky(body, request):
        polls["n"] += 1
        if polls["n"] <= 5:
            raise httpx.ConnectError("laptop asleep", request=request)
        return httpx.Response(200, json={**server.notice, "server_time": 0})

    server.handlers[("GET", "/v1/poll")] = flaky
    await run_loop(session)                                # no exception escapes
    # waits: 30 (then fail), 60, 120, 240, 300 (capped), 300 (then success), 30, 30
    assert sleeper.waits == [30, 60, 120, 240, 300, 300, 30, 30]
    assert isinstance(session.problem, type(None))
    assert server.count("POST", "/v1/agents") == 1


async def test_problem_is_kept_for_the_agent_while_offline(server, clock, home):
    session, sleeper = make(server, clock, home, limit=2)
    await session.call("GET", "/v1/workspaces")
    server.offline = True
    await run_loop(session)
    assert isinstance(session.problem, Offline)
    with pytest.raises(Offline):
        await session.call("GET", "/v1/workspaces")


async def test_start_while_offline_registers_later(server, clock, home):
    server.offline = True
    session, sleeper = make(server, clock, home, limit=2)

    real = sleeper.__call__
    async def sleep_then_reconnect(seconds):
        if len(sleeper.waits) == 1:
            server.offline = False
        await real(seconds)
    session._sleep = sleep_then_reconnect
    await run_loop(session)
    assert session.agent_id is not None and session.problem is None


async def test_unknown_agent_reregisters(server, clock, home):
    session, _ = make(server, clock, home)
    await session.call("GET", "/v1/workspaces")
    first = session.agent_id
    server.known_agents.clear()                            # the server forgets the agent
    got = await session.call("GET", "/v1/workspaces")
    assert "reachable" in got
    assert server.count("POST", "/v1/agents") == 2 and session.agent_id != first


async def test_unknown_agent_during_a_check_reregisters(server, clock, home):
    session, _ = make(server, clock, home, limit=2)
    await session.call("GET", "/v1/workspaces")
    server.known_agents.clear()
    await run_loop(session)
    assert server.count("POST", "/v1/agents") == 2


async def test_refused_machine_does_not_hammer_the_server(server, clock, home):
    server.handlers[("POST", "/v1/agents")] = lambda b, r: err(403, "machine_revoked", "This machine was revoked.")
    session, sleeper = make(server, clock, home, limit=4)
    await run_loop(session)
    assert isinstance(session.problem, NotAllowed)
    assert sleeper.waits == [30, 60, 120, 240]
    with pytest.raises(NotAllowed):
        await session.call("GET", "/v1/workspaces")


async def test_stop_signs_off(server, clock, home):
    session, _ = make(server, clock, home)
    await session.call("GET", "/v1/workspaces")
    await session.stop()
    assert server.calls[-1][:2] == ("POST", "/v1/agents/self/signoff")
    await session.stop()                                   # twice is harmless
    assert server.count("POST", "/v1/agents/self/signoff") == 1


async def test_stop_before_registering_or_while_offline_is_quiet(server, clock, home):
    session, _ = make(server, clock, home)
    await session.stop()
    assert server.calls == []
    session, _ = make(server, clock, home)
    await session.call("GET", "/v1/workspaces")
    server.offline = True
    await session.stop()                                   # no exception


@pytest.mark.parametrize("project", [None, Project("herd", Path("/repo"), [WorkspaceRef("research", "herd")], linked=False)])
async def test_unlinked_project_never_calls_the_server(server, clock, home, project):
    session, sleeper = make(server, clock, home, project=project, limit=3)
    await session.start()
    assert session._task is None
    with pytest.raises(NotLinked) as e:
        await session.call("GET", "/v1/workspaces")
    assert "\n" not in str(e.value)
    assert session.notice().empty and session.unnoticed() is None
    await session.stop()
    assert server.calls == []


async def test_session_remembers_default_channels(server, clock, home):
    session, _ = make(server, clock, home)
    await session.call("GET", "/v1/workspaces")
    w = session.default_workspace()
    assert (w["name"], w["channel"], w["channel_id"], w["id"]) == ("research", "herd", "c-herd", "w1")
