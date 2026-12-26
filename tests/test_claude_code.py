import json

from wigwag import claude_code

OURS_AFTER = {"hooks": [{"type": "mcp_tool", "server": "wigwag", "tool": "hook_after_tool"}]}
OURS_STOP = {"hooks": [{"type": "mcp_tool", "server": "wigwag", "tool": "hook_before_stop"}]}


class Runner:
    def __init__(self, code=0, err=""):
        self.calls, self.code, self.err = [], code, err

    def __call__(self, argv, cwd=None):
        self.calls.append((argv, cwd))
        return self.code, self.err


def local(repo):
    return repo / ".claude" / "settings.local.json"


def test_install_is_for_one_repo_only(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = Runner()
    lines = claude_code.install(repo, run=run, claude="/usr/bin/claude", wigwag="/home/u/.local/bin/wigwag")
    assert json.loads(local(repo).read_text()) == {"hooks": {"PostToolUse": [OURS_AFTER], "Stop": [OURS_STOP]}}
    # the server is added at local scope, from inside the repo, so no other session gets it
    assert run.calls == [(["/usr/bin/claude", "mcp", "add", "--scope", "local", "wigwag", "--",
                           "/home/u/.local/bin/wigwag", "mcp"], repo)]
    assert any("this repo only" in line for line in lines)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["repo"]            # nothing written outside it


def test_install_keeps_existing_settings(tmp_path):
    existing = {"permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}],
                          "PreToolUse": [{"hooks": [{"type": "command", "command": "guard"}]}]}}
    local(tmp_path).parent.mkdir()
    local(tmp_path).write_text(json.dumps(existing))
    claude_code.install(tmp_path, run=Runner(), claude="claude", wigwag="wigwag")
    data = json.loads(local(tmp_path).read_text())
    assert data["permissions"] == existing["permissions"]
    assert data["hooks"]["PreToolUse"] == existing["hooks"]["PreToolUse"]
    assert data["hooks"]["PostToolUse"] == existing["hooks"]["PostToolUse"] + [OURS_AFTER]
    assert data["hooks"]["Stop"] == [OURS_STOP]


def test_install_twice_adds_nothing(tmp_path):
    claude_code.install(tmp_path, run=Runner(), claude="claude", wigwag="wigwag")
    once = local(tmp_path).read_text()
    lines = claude_code.install(tmp_path, run=Runner(code=1, err="MCP server wigwag already exists in local config"),
                                claude="claude", wigwag="wigwag")
    assert local(tmp_path).read_text() == once and not any("Could not" in line for line in lines)


def test_uninstall_removes_only_ours(tmp_path):
    other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}
    mixed = {"hooks": [{"type": "command", "command": "keep"},
                       {"type": "mcp_tool", "server": "wigwag", "tool": "hook_before_stop"}]}
    local(tmp_path).parent.mkdir()
    local(tmp_path).write_text(json.dumps({"model": "opus", "hooks": {"PostToolUse": [other, OURS_AFTER], "Stop": [mixed]}}))
    run = Runner()
    claude_code.uninstall(tmp_path, run=run, claude="claude")
    assert json.loads(local(tmp_path).read_text()) == {
        "model": "opus", "hooks": {"PostToolUse": [other], "Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}}
    assert run.calls == [(["claude", "mcp", "remove", "--scope", "local", "wigwag"], tmp_path)]


def test_uninstall_leaves_no_empty_file_behind(tmp_path):
    claude_code.install(tmp_path, run=Runner(), claude="claude", wigwag="wigwag")
    claude_code.uninstall(tmp_path, run=Runner(), claude="claude")
    assert not local(tmp_path).exists()
    assert claude_code.uninstall(tmp_path, run=Runner(code=1, err="No MCP server found"), claude="claude") == []


def test_broken_settings_file_is_left_alone(tmp_path):
    local(tmp_path).parent.mkdir()
    local(tmp_path).write_text("{ not json")
    lines = claude_code.install(tmp_path, run=Runner(), claude="claude", wigwag="wigwag")
    assert local(tmp_path).read_text() == "{ not json"
    assert any("not valid JSON" in line for line in lines)
    claude_code.uninstall(tmp_path, run=Runner(), claude="claude")
    assert local(tmp_path).read_text() == "{ not json"


def test_without_claude_code_it_says_what_to_run(tmp_path):
    run = Runner()
    lines = claude_code.install(tmp_path, run=run, claude=None, wigwag="wigwag")
    assert run.calls == [] and any("claude mcp add --scope local wigwag -- wigwag mcp" in line for line in lines)
    assert json.loads(local(tmp_path).read_text())["hooks"]["Stop"] == [OURS_STOP]


def test_failed_registration_is_reported(tmp_path):
    lines = claude_code.install(tmp_path, run=Runner(code=1, err="permission denied"), claude="claude", wigwag="wigwag")
    assert any("permission denied" in line for line in lines)


def test_machine_wide_registration_from_0_1_0_is_removed(tmp_path):
    path = tmp_path / "settings.json"
    other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}
    path.write_text(json.dumps({"model": "opus", "hooks": {"PostToolUse": [other, OURS_AFTER], "Stop": [OURS_STOP]}}))
    run = Runner()
    lines = claude_code.remove_machine_wide(path, run=run, claude="claude")
    assert json.loads(path.read_text()) == {"model": "opus", "hooks": {"PostToolUse": [other]}}
    assert run.calls == [(["claude", "mcp", "remove", "--scope", "user", "wigwag"], None)]
    assert len(lines) == 2 and all("machine-wide" in line for line in lines)


def test_nothing_machine_wide_means_nothing_said_or_written(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"model": "opus"}')
    assert claude_code.remove_machine_wide(path, run=Runner(code=1, err="No MCP server found"), claude="claude") == []
    assert path.read_text() == '{"model": "opus"}'
    assert claude_code.remove_machine_wide(tmp_path / "none.json", run=Runner(code=1), claude=None) == []
    assert not (tmp_path / "none.json").exists()
