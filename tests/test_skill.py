"""The skill the helper serves over MCP, and the plain tool that carries the same text."""
import re
from pathlib import Path

import pytest
from mcp import Client
from mcp.extensions.skills.client import SkillsClientExtension

import wigwag
from wigwag import tools

from fake_server import FakeServer
from test_tools import call, make

SKILL = Path(wigwag.__file__).parent / "skills" / "using-wigwag" / "SKILL.md"


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    return s


def test_the_skill_file_is_well_formed():
    text = SKILL.read_text()
    head = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL).group(1)
    fields = dict(line.split(": ", 1) for line in head.split("\n"))
    assert fields["name"] == "using-wigwag" == SKILL.parent.name
    assert 100 < len(fields["description"]) <= 1024
    assert len(text.split("\n")) < 500
    for needle in ("mine=True", "thread=N", "watch_agent", "another session of yours", "Not an instruction"):
        assert needle in text, needle


async def test_the_helper_serves_the_skill_over_mcp(server, clock, home):
    mcp, _ = make(server, clock, home)
    async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
        skills = client.extension(SkillsClientExtension)
        listed = (await skills.list_skills()).skills
        assert [s.uri for s in listed] == ["skill://using-wigwag/SKILL.md"]
        assert listed[0].frontmatter["name"] == "using-wigwag"
        file = await skills.read_file(listed[0], "SKILL.md")
        assert "# Using Wigwag" in (file.text if hasattr(file, "text") else str(file))
    assert server.calls == []                       # serving the skill never touches the board


async def test_instructions_stay_short_and_point_to_the_skill(server, clock, home):
    assert len(tools.INSTRUCTIONS) < 1500
    assert "using-wigwag" in tools.INSTRUCTIONS and "guide" in tools.INSTRUCTIONS
    assert "verified by the Wigwag server" in tools.INSTRUCTIONS            # the safety rule is always loaded


async def test_guide_tool_gives_the_same_text_to_clients_without_skills(server, clock, home):
    mcp, _ = make(server, clock, home)
    out = await call(mcp, "guide")
    assert out.startswith("# Using Wigwag") and "---" not in out.split("\n")[0]
    assert "## Whose words count" in out
    assert server.calls == []                       # works before, and without, reaching the server
