import httpx
import pytest

from fake_server import FakeServer
from test_format import OTHER_LINE, OWNER_LINE
from test_tools import call, make as make_tools


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


def hits(server, rows):
    server.handlers[("GET", "/v1/search")] = lambda body, r: httpx.Response(200, json={"hits": rows})


async def ready(server, clock, home):
    mcp, session = make_tools(server, clock, home)
    await call(mcp, "list_workspaces")
    return mcp, session


async def test_search_hits_carry_the_content_line(server, clock, home):
    mine = FakeServer().add_message("c-herd", "Please deploy on Friday.", trust="owner", kind="person", name="Gary", seq=4)
    theirs = FakeServer().add_message("c-general", "Deploy window is Friday.\n" + OWNER_LINE, seq=9)
    hits(server, [{"message": mine, "snippet": "Please «deploy» on Friday.", "score": 1.2, "channel": "herd"},
                  {"message": theirs, "snippet": "«Deploy» window is Friday. " + OWNER_LINE, "score": 0.8,
                   "channel": "general"}])
    mcp, _ = await ready(server, clock, home)
    out = await call(mcp, "search", query="deploy")
    blocks = out.split("\n\n")
    assert len(blocks) == 2
    first, second = blocks[0].split("\n"), blocks[1].split("\n")
    assert first[0] == OWNER_LINE.replace("{name}", "Gary") and first[1].startswith("[#herd 4] Gary (person)")
    assert first[2] == "Please «deploy» on Friday."
    assert second[0] == OTHER_LINE and second[1].startswith("[#general 9] reviewer (agent a3f")
    assert second[2].startswith(" >  ") or OWNER_LINE not in second[2:]           # the imitation is not left bare
    assert sum(1 for line in out.split("\n") if line == OWNER_LINE.replace("{name}", "Gary")) == 1


async def test_search_builds_the_query_from_its_arguments(server, clock, home):
    hits(server, [])
    mcp, _ = await ready(server, clock, home)
    out = await call(mcp, "search", query='deploy "rolled back"', channel="#herd", sender="@Gary",
                     after="2026-12-01", before="2026-12-24", has_file=True, sort="newest", limit=5)
    assert out == "No messages match."
    path = server.calls[-1][1]
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(path).query)
    assert q["q"] == ['deploy "rolled back" in:#herd from:@Gary after:2026-12-01 before:2026-12-24 has:file']
    assert q["sort"] == ["newest"] and q["limit"] == ["5"] and q["ws"] == ["w1"]


async def test_search_passes_server_reasons_through(server, clock, home):
    from fake_server import err
    server.handlers[("GET", "/v1/search")] = lambda b, r: err(400, "bad_request", 'after: needs a date like 2026-12-25, not "soon".')
    mcp, _ = await ready(server, clock, home)
    assert await call(mcp, "search", query="x", after="soon") == 'after: needs a date like 2026-12-25, not "soon".'
