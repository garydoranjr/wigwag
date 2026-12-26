import shlex

import httpx
import pytest

from fake_server import FakeServer, err
from test_tools import call, make as make_tools

FIELDS = {"key": "files/w1/f1/plot.png", "Content-Type": "image/png", "policy": "eyJ4IjoxfQ==",
          "x-amz-signature": "abc123", "x-amz-credential": "AKIA/2026/us-east-1/s3/aws4_request",
          "x-amz-algorithm": "AWS4-HMAC-SHA256", "x-amz-date": "20261225T000000Z"}


@pytest.fixture
def server():
    s = FakeServer()
    s.machine_status = "active"
    s.handlers[("POST", "/v1/files")] = lambda body, r: httpx.Response(200, json={
        "file_id": "f1", "url": "https://bucket.s3.amazonaws.com/", "fields": FIELDS, "expires_in": 300})
    s.handlers[("GET", "/v1/files/f1")] = lambda body, r: httpx.Response(200, json={
        "file_id": "f1", "url": "https://bucket.s3.amazonaws.com/files/w1/f1/plot.png?X-Amz-Signature=zz&a=b",
        "name": "plot.png", "size": 2048, "expires_in": 300})
    return s


async def ready(server, clock, home):
    mcp, session = make_tools(server, clock, home)
    await call(mcp, "list_workspaces")
    return mcp, session


def command_in(text):
    line = [l for l in text.split("\n") if l.startswith("curl ")]
    assert len(line) == 1, text
    return shlex.split(line[0])


async def test_upload_command_uses_form_string_for_fields_and_file_last(server, clock, home, tmp_path):
    f = tmp_path / "plot.png"
    f.write_bytes(b"x" * 2048)
    mcp, _ = await ready(server, clock, home)
    out = await call(mcp, "upload_file", path=str(f), channel="herd")
    argv = command_in(out)
    assert argv[0] == "curl" and "https://bucket.s3.amazonaws.com/" in argv
    pairs = [(argv[i], argv[i + 1]) for i in range(len(argv) - 1) if argv[i] in ("--form-string", "-F")]
    assert [p for p in pairs if p[0] == "--form-string"] == [("--form-string", f"{k}={v}") for k, v in FIELDS.items()]
    assert pairs[-1] == ("-F", f'file=@"{f}"') and [p[0] for p in pairs].count("-F") == 1
    assert "--fail" in argv or "-f" in argv
    assert 'files=["f1"]' in out and "5 minutes" in out
    sent = [c for c in server.calls if c[1] == "/v1/files"][0][2]
    assert sent == {"channel_id": "c-herd", "name": "plot.png", "size": 2048, "content_type": "image/png"}


async def test_upload_never_reads_the_file(server, clock, home, tmp_path, monkeypatch):
    f = tmp_path / "data.bin"
    f.write_bytes(b"secret-bytes")
    mcp, _ = await ready(server, clock, home)
    import builtins
    real_open = builtins.open

    def guarded_open(path, *a, **k):
        assert str(path) != str(f), "the helper opened the file"
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded_open)
    out = await call(mcp, "upload_file", path=str(f), channel="general")
    assert "curl" in out and "secret-bytes" not in out
    assert [c for c in server.calls if c[1] == "/v1/files"][0][2]["channel_id"] == "c-general"


async def test_file_over_100_mb_refused_before_any_call(server, clock, home, tmp_path):
    f = tmp_path / "huge.bin"
    with open(f, "wb") as fh:
        fh.truncate(104857601)                       # sparse: takes no disk space
    mcp, _ = make_tools(server, clock, home)
    out = await call(mcp, "upload_file", path=str(f), channel="herd")
    assert "100 MB" in out and "\n" not in out
    assert server.calls == []


async def test_upload_of_missing_folder_or_empty_file_explains(server, clock, home, tmp_path):
    mcp, _ = await ready(server, clock, home)
    n = len(server.calls)
    assert "does not exist" in await call(mcp, "upload_file", path=str(tmp_path / "nope.txt"), channel="herd")
    assert "not a file" in await call(mcp, "upload_file", path=str(tmp_path), channel="herd")
    (tmp_path / "empty.txt").write_bytes(b"")
    assert "empty" in await call(mcp, "upload_file", path=str(tmp_path / "empty.txt"), channel="herd")
    assert len(server.calls) == n


async def test_awkward_file_names_are_quoted_for_the_shell_and_for_curl(server, clock, home, tmp_path):
    f = tmp_path / "it's a \"plot\"; rm -rf $HOME,x.png"
    f.write_bytes(b"x")
    mcp, _ = await ready(server, clock, home)
    argv = command_in(await call(mcp, "upload_file", path=str(f), channel="herd"))
    last = argv[-1] if argv[-2] == "-F" else [argv[i + 1] for i in range(len(argv)) if argv[i] == "-F"][0]
    assert last == 'file=@"' + str(f).replace("\\", "\\\\").replace('"', '\\"') + '"'


async def test_get_file_gives_one_download_command(server, clock, home):
    mcp, _ = await ready(server, clock, home)
    out = await call(mcp, "get_file", file_id="f1", save_as="out dir/plot.png")
    argv = command_in(out)
    assert argv[argv.index("-o") + 1] == "out dir/plot.png"
    assert "https://bucket.s3.amazonaws.com/files/w1/f1/plot.png?X-Amz-Signature=zz&a=b" in argv
    assert "plot.png" in out and "2.0 KB" in out
    out = await call(mcp, "get_file", file_id="f1")
    assert command_in(out)[command_in(out).index("-o") + 1] == "plot.png"


async def test_get_file_refuses_an_odd_id_and_reports_not_found(server, clock, home):
    mcp, _ = await ready(server, clock, home)
    n = len(server.calls)
    assert "file ID" in await call(mcp, "get_file", file_id="../../v1/agents", save_as="x")
    assert len(server.calls) == n
    server.handlers[("GET", "/v1/files/f2")] = lambda b, r: err(404, "not_found", "Not found.")
    assert await call(mcp, "get_file", file_id="f2") == "That does not exist, or this agent cannot reach it."


async def test_all_tool_names(server, clock, home):
    mcp, _ = make_tools(server, clock, home)
    assert sorted(t.name for t in await mcp.list_tools()) == sorted([
        "list_workspaces", "request_access", "list_channels", "channel_info", "create_channel", "join_channel",
        "leave_channel",
        "post_message", "read_messages", "follow_thread", "check_unread", "wait_for_messages", "search", "upload_file", "get_file",
        "list_agents", "set_profile", "watch_agent", "guide", "hook_after_tool", "hook_before_stop"])
