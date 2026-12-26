import io

import pytest

from wigwag import cli, config, keys

from fake_server import FakeServer

GOOD = 'project = "herd"\n\n[[workspace]]\nname = "research"\nchannels = ["herd"]\n'


@pytest.fixture
def server():
    return FakeServer()


class Claude:
    """Stands in for the claude_code module: records what the commands ask of it."""

    def __init__(self, machine_wide=False):
        self.calls, self.machine_wide = [], machine_wide

    def install(self, root):
        self.calls.append(("install", root))
        return ["added"]

    def uninstall(self, root):
        self.calls.append(("uninstall", root))
        return ["removed"]

    def remove_machine_wide(self):
        self.calls.append(("remove_machine_wide",))
        was, self.machine_wide = self.machine_wide, False
        return ["Removed the machine-wide Wigwag hooks."] if was else []


def run(argv, server, clock, *, cwd=None, answers="", claude=None):
    out = io.StringIO()
    env = cli.Env(transport=server.transport, clock=clock, sleep=lambda s: clock.advance(s), out=out,
                  stdin=io.StringIO(answers), cwd=cwd, interactive=bool(answers), claude=claude or Claude())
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
    assert code == 0 and out.strip() == "wigwag 0.3.0"


def test_setup_leaves_claude_code_alone(home, server, clock):
    server.machine_status = "active"
    claude = Claude()
    for argv in (["setup", "--server", "https://wigwag.test"],
                 ["setup", "--server", "https://wigwag.test", "--no-claude-code"]):      # the old flag still parses
        code, out = run(argv, server, clock, claude=claude)
        assert code == 0 and "wigwag link" in out
    assert claude.calls == []


def repo_at(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / ".wigwag").write_text(GOOD)
    return path.resolve()


def test_link_adds_claude_code_to_that_repo_only(home, server, clock, tmp_path):
    repo, claude = repo_at(tmp_path / "a"), Claude()
    code, out = run(["link", "--yes"], server, clock, cwd=repo, claude=claude)
    assert code == 0 and "added" in out
    assert claude.calls == [("install", repo), ("remove_machine_wide",)]


def test_link_declined_touches_nothing_in_claude_code(home, server, clock, tmp_path):
    repo, claude = repo_at(tmp_path / "a"), Claude()
    assert run(["link"], server, clock, cwd=repo, answers="n\n", claude=claude)[0] == 1
    assert claude.calls == []


def test_link_can_skip_claude_code(home, server, clock, tmp_path, monkeypatch):
    repo, claude = repo_at(tmp_path / "a"), Claude()
    code, out = run(["link", "--yes", "--no-claude-code"], server, clock, cwd=repo, claude=claude)
    assert code == 0 and "wigwag install" in out and claude.calls == []
    monkeypatch.setenv("WIGWAG_NO_CLAUDE_CODE", "1")
    assert run(["link", "--yes"], server, clock, cwd=repo, claude=claude)[0] == 0
    assert run(["unlink"], server, clock, cwd=repo, claude=claude)[0] == 0
    assert claude.calls == []


def test_unlink_takes_the_repo_out_of_claude_code(home, server, clock, tmp_path):
    repo, claude = repo_at(tmp_path / "a"), Claude()
    run(["link", "--yes"], server, clock, cwd=repo, claude=claude)
    code, out = run(["unlink"], server, clock, cwd=repo, claude=claude)
    assert code == 0 and "removed" in out and claude.calls[-1] == ("uninstall", repo)


def test_machine_wide_registration_moves_to_the_linked_repos(home, server, clock, tmp_path):
    """Upgrading from 0.1.0: the next link or install takes the machine-wide hooks out and gives
    them to each repo that was already linked."""
    a, b, gone = repo_at(tmp_path / "a"), repo_at(tmp_path / "b"), repo_at(tmp_path / "gone")
    for repo in (a, gone):
        run(["link", "--yes"], server, clock, cwd=repo, claude=Claude())
    (gone / ".wigwag").unlink()
    claude = Claude(machine_wide=True)
    code, out = run(["link", "--yes"], server, clock, cwd=b, claude=claude)
    assert code == 0 and "machine-wide" in out and str(a) in out
    assert claude.calls == [("install", b), ("remove_machine_wide",), ("install", a)]
    claude = Claude(machine_wide=True)
    assert run(["install"], server, clock, cwd=a, claude=claude)[0] == 0
    assert claude.calls == [("install", a), ("remove_machine_wide",), ("install", b)]


def test_install_needs_a_linked_repo(home, server, clock, tmp_path):
    claude = Claude()
    code, out = run(["install"], server, clock, cwd=tmp_path, claude=claude)
    assert code == 1 and ".wigwag" in out
    repo = repo_at(tmp_path / "a")
    code, out = run(["install"], server, clock, cwd=repo, claude=claude)
    assert code == 1 and "wigwag link" in out
    assert not any(call[0] == "install" for call in claude.calls)


def test_uninstall_is_for_this_repo_or_all_of_them(home, server, clock, tmp_path):
    a, b = repo_at(tmp_path / "a"), repo_at(tmp_path / "b")
    for repo in (a, b):
        run(["link", "--yes"], server, clock, cwd=repo, claude=Claude())
    claude = Claude()
    assert run(["uninstall"], server, clock, cwd=a, claude=claude)[0] == 0
    assert claude.calls == [("remove_machine_wide",), ("uninstall", a)]
    claude = Claude()
    assert run(["uninstall", "--all"], server, clock, cwd=tmp_path, claude=claude)[0] == 0
    assert claude.calls == [("remove_machine_wide",), ("uninstall", a), ("uninstall", b)]
    from wigwag import project
    assert project.resolve(a).linked is True                                 # links are kept
