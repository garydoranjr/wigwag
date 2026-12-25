import io

import pytest

from wigwag import cli, config, keys

from fake_server import FakeServer

GOOD = 'project = "herd"\n\n[[workspace]]\nname = "research"\nchannel = "herd"\n'


@pytest.fixture
def server():
    return FakeServer()


def run(argv, server, clock, *, cwd=None, answers=""):
    out = io.StringIO()
    env = cli.Env(transport=server.transport, clock=clock, sleep=lambda s: clock.advance(s), out=out,
                  stdin=io.StringIO(answers), cwd=cwd, interactive=bool(answers), register=lambda env: None)
    code = cli.main(argv, env=env)
    return code, out.getvalue()


def test_setup_enrolls_prints_code_and_waits(home, server, clock):
    server.polls_until_active = 3
    code, out = run(["setup", "--server", "https://wigwag.test", "--name", "Lab server"], server, clock)
    assert code == 0
    assert "ABCD-1234" in out and "https://wigwag.test/#machines" in out
    assert server.count("GET", "/v1/machines/self") == 4      # three "pending" answers, then "active"
    saved = config.load()
    assert saved["server"] == "https://wigwag.test" and saved["machine_id"] == "m1"
    enroll = [c for c in server.calls if c[1] == "/v1/machines"][0]
    assert enroll[2] == {"public_key": keys.public_b64(keys.load(config.paths().key_file)), "name": "Lab server"}
    assert "wigwag-machine" not in enroll[3]


def test_setup_defaults_to_wigwag_dev(home, server, clock):
    server.machine_status = "active"
    run(["setup"], server, clock)
    assert config.load()["server"] == "https://wigwag.dev"


def test_setup_gives_up_after_ten_minutes(home, server, clock):
    code, out = run(["setup", "--server", "https://wigwag.test"], server, clock)
    assert code == 1 and "wigwag setup" in out and config.load().get("machine_id") is None


def test_setup_twice_keeps_the_same_key(home, server, clock):
    server.machine_status = "active"
    run(["setup", "--server", "https://wigwag.test"], server, clock)
    first = config.paths().key_file.read_bytes()
    code, out = run(["setup", "--server", "https://wigwag.test"], server, clock)
    assert code == 0 and config.paths().key_file.read_bytes() == first
    assert len(server.enrolled) == 1 and "already" in out.lower()


def test_setup_after_revoke_enrolls_again_with_the_same_key(home, server, clock):
    server.machine_status = "active"
    run(["setup", "--server", "https://wigwag.test"], server, clock)
    server.machine_status = "revoked"
    from fake_server import err
    answers = iter([err(403, "machine_revoked", "This machine was revoked.")])
    real = server._route
    def route(method, path, body, request):
        if (method, path) == ("GET", "/v1/machines/self"):
            nxt = next(answers, None)
            if nxt is not None:
                return nxt
            server.machine_status = "active"
        return real(method, path, body, request)
    server._route = route
    code, out = run(["setup", "--server", "https://wigwag.test"], server, clock)
    assert code == 0 and len(server.enrolled) == 2 and server.enrolled[0] == server.enrolled[1]
    assert config.load()["machine_id"] == "m2"


@pytest.mark.parametrize("url", ["http://wigwag.dev", "ftp://x", "wigwag.dev", "https://"])
def test_setup_refuses_a_server_that_is_not_https(home, server, clock, url):
    code, out = run(["setup", "--server", url], server, clock)
    assert code == 2 and "https" in out and server.calls == []


def test_setup_allows_plain_http_on_this_computer_only(home, server, clock):
    server.machine_status = "active"
    assert run(["setup", "--server", "http://127.0.0.1:8765"], server, clock)[0] == 0


def test_setup_offline_says_so_in_one_line(home, server, clock):
    server.offline = True
    code, out = run(["setup", "--server", "https://wigwag.test"], server, clock)
    assert code == 1 and "Could not reach" in out and "Traceback" not in out


def test_link_asks_and_records(home, server, clock, tmp_path):
    (tmp_path / ".wigwag").write_text(GOOD)
    code, out = run(["link"], server, clock, cwd=tmp_path, answers="y\n")
    assert code == 0 and "research" in out and "#herd" in out
    from wigwag import project
    assert project.resolve(tmp_path).linked is True


def test_link_declined_or_not_a_terminal_changes_nothing(home, server, clock, tmp_path):
    from wigwag import project
    (tmp_path / ".wigwag").write_text(GOOD)
    assert run(["link"], server, clock, cwd=tmp_path, answers="n\n")[0] == 1
    code, out = run(["link"], server, clock, cwd=tmp_path)            # no terminal, no --yes
    assert code == 1 and "--yes" in out
    assert project.resolve(tmp_path).linked is False
    assert run(["link", "--yes"], server, clock, cwd=tmp_path)[0] == 0
    assert project.resolve(tmp_path).linked is True


def test_link_without_a_project_file_explains(home, server, clock, tmp_path):
    code, out = run(["link"], server, clock, cwd=tmp_path)
    assert code == 1 and ".wigwag" in out


def test_link_with_a_broken_file_gives_one_line(home, server, clock, tmp_path):
    (tmp_path / ".wigwag").write_text("project = ")
    code, out = run(["link"], server, clock, cwd=tmp_path)
    assert code == 1 and out.strip().count("\n") == 0 and "Traceback" not in out


def test_unlink_and_status(home, server, clock, tmp_path):
    server.machine_status = "active"
    run(["setup", "--server", "https://wigwag.test"], server, clock)
    (tmp_path / ".wigwag").write_text(GOOD)
    run(["link", "--yes"], server, clock, cwd=tmp_path)
    code, out = run(["status"], server, clock, cwd=tmp_path)
    assert code == 0 and "https://wigwag.test" in out and "active" in out and "herd" in out and "linked" in out
    assert run(["unlink"], server, clock, cwd=tmp_path)[0] == 0
    assert "not linked" in run(["status"], server, clock, cwd=tmp_path)[1]


def test_status_before_setup(home, server, clock, tmp_path):
    code, out = run(["status"], server, clock, cwd=tmp_path)
    assert code == 0 and "wigwag setup" in out and server.calls == []


def test_version_flag(home, server, clock):
    code, out = run(["--version"], server, clock)
    assert code == 0 and out.strip() == "wigwag 0.1.0"


def test_setup_can_skip_claude_code(home, server, clock):
    server.machine_status = "active"
    called = []
    out = io.StringIO()
    env = cli.Env(transport=server.transport, clock=clock, sleep=lambda s: clock.advance(s), out=out,
                  register=lambda env: called.append(1))
    assert cli.main(["setup", "--server", "https://wigwag.test", "--no-claude-code"], env=env) == 0
    assert called == []
    assert cli.main(["setup", "--server", "https://wigwag.test"], env=env) == 0
    assert called == [1]
