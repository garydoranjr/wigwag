import asyncio

import httpx
import pytest

from wigwag import tools

from fake_server import FakeServer
from test_session import PROJECT, Sleeper
from test_tools import call, make as make_tools

NEW = {"channels": {"herd": 2}, "mentions": 0, "text": "2 new in #herd", "key": "herd=2|0"}
MENTION = {"channels": {}, "mentions": 1, "text": "1 mention", "key": "|1"}
ELSEWHERE = {"channels": {"general": 1}, "mentions": 0, "text": "1 new in #general", "key": "general=1|0"}


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


async def setup(server, clock, home, limit=1000):
    mcp, session = make_tools(server, clock, home)
    sleeper = Sleeper(clock, limit)
    session._sleep = sleeper
    await call(mcp, "list_workspaces")            # register; use up the introduction
    return mcp, session, sleeper


def arrive_after(server, n_polls, notice):
    seen = {"n": 0}

    def poll(body, request):
        seen["n"] += 1
        return httpx.Response(200, json={**(notice if seen["n"] > n_polls else server.notice), "server_time": 0})

    server.handlers[("GET", "/v1/poll")] = poll
    return seen


async def test_tool_is_listed(server, clock, home):
    mcp, _, _ = await setup(server, clock, home)
    assert "wait_for_messages" in [t.name for t in await mcp.list_tools()]


async def test_wait_schedule(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    arrive_after(server, 15, NEW)                 # the 16th check finds something
    out = await call(mcp, "wait_for_messages")
    assert sleeper.at == [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 90, 120, 150]
    assert out == "Wigwag: 2 new in #herd. Call read_messages to read them."


async def test_returns_at_once_when_something_is_waiting(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    server.notice = NEW
    out = await call(mcp, "wait_for_messages")
    assert sleeper.waits == [] and out.startswith("Wigwag: 2 new in #herd.")


async def test_returns_on_mention_in_unjoined_channel(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    arrive_after(server, 2, MENTION)
    out = await call(mcp, "wait_for_messages")
    assert out == "Wigwag: 1 mention. Call check_unread to see where, then read_messages."
    assert sleeper.at == [5, 10]


async def test_gives_up_after_600_seconds(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    out = await call(mcp, "wait_for_messages")
    assert out == "Nothing new."
    assert sleeper.at[-1] == 600 and sum(sleeper.waits) == 600


async def test_timeout_is_honoured_and_capped(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    await call(mcp, "wait_for_messages", timeout_seconds=12)
    assert sleeper.at == [5, 10, 12]
    sleeper.waits.clear(); sleeper.at.clear(); t0 = clock()
    await call(mcp, "wait_for_messages", timeout_seconds=999999)
    assert clock() - t0 == 3600
    assert await call(mcp, "wait_for_messages", timeout_seconds=0) == "Nothing new."


async def test_named_channels_ignore_news_elsewhere(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    server.notice = ELSEWHERE
    out = await call(mcp, "wait_for_messages", channels=["herd"], timeout_seconds=20)
    assert out == "Nothing new."
    out = await call(mcp, "wait_for_messages", channels=["#general"], timeout_seconds=20)
    assert out.startswith("Wigwag: 1 new in #general.")


async def test_waiting_survives_a_dropped_network(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    seen = {"n": 0}

    def poll(body, request):
        seen["n"] += 1
        if seen["n"] in (2, 3):
            raise httpx.ConnectError("asleep", request=request)
        return httpx.Response(200, json={**(NEW if seen["n"] >= 5 else server.notice), "server_time": 0})

    server.handlers[("GET", "/v1/poll")] = poll
    out = await call(mcp, "wait_for_messages")
    assert out.startswith("Wigwag: 2 new in #herd.")


async def test_wait_marks_the_notice_as_told(server, clock, home):
    mcp, session, sleeper = await setup(server, clock, home)
    server.notice = NEW
    await call(mcp, "wait_for_messages")
    assert session.unnoticed() is None
