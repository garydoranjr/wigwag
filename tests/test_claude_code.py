import json

from wigwag import claude_code

OURS_AFTER = {"hooks": [{"type": "mcp_tool", "server": "wigwag", "tool": "hook_after_tool"}]}
OURS_STOP = {"hooks": [{"type": "mcp_tool", "server": "wigwag", "tool": "hook_before_stop"}]}


class Runner:
    def __init__(self, code=0, err=""):
        self.calls, self.code, self.err = [], code, err

    def __call__(self, argv):
        self.calls.append(argv)
        return self.code, self.err


def test_install_writes_both_hooks_and_adds_the_server(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    run = Runner()
    lines = claude_code.install(path, run=run, claude="/usr/bin/claude", wigwag="/home/u/.local/bin/wigwag")
    data = json.loads(path.read_text())
    assert data == {"hooks": {"PostToolUse": [OURS_AFTER], "Stop": [OURS_STOP]}}
    assert run.calls == [["/usr/bin/claude", "mcp", "add", "--scope", "user", "wigwag", "--",
                          "/home/u/.local/bin/wigwag", "mcp"]]
    assert any("Claude Code" in line for line in lines)


def test_install_keeps_existing_hooks(tmp_path):
    path = tmp_path / "settings.json"
    existing = {"model": "opus", "permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}],
                          "PreToolUse": [{"hooks": [{"type": "command", "command": "guard"}]}]}}
    path.write_text(json.dumps(existing))
    claude_code.install(path, run=Runner(), claude="claude", wigwag="wigwag")
    data = json.loads(path.read_text())
    assert data["model"] == "opus" and data["permissions"] == existing["permissions"]
    assert data["hooks"]["PreToolUse"] == existing["hooks"]["PreToolUse"]
    assert data["hooks"]["PostToolUse"] == existing["hooks"]["PostToolUse"] + [OURS_AFTER]
    assert data["hooks"]["Stop"] == [OURS_STOP]


def test_install_twice_adds_nothing(tmp_path):
    path = tmp_path / "settings.json"
    claude_code.install(path, run=Runner(), claude="claude", wigwag="wigwag")
    once = path.read_text()
    claude_code.install(path, run=Runner(code=1, err="MCP server wigwag already exists in user config"),
                        claude="claude", wigwag="wigwag")
    assert path.read_text() == once


def test_uninstall_removes_only_ours(tmp_path):
    path = tmp_path / "settings.json"
    other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}
    mixed = {"hooks": [{"type": "command", "command": "keep"},
                       {"type": "mcp_tool", "server": "wigwag", "tool": "hook_before_stop"}]}
    path.write_text(json.dumps({"model": "opus", "hooks": {"PostToolUse": [other, OURS_AFTER], "Stop": [mixed]}}))
    run = Runner()
    claude_code.uninstall(path, run=run, claude="claude")
    data = json.loads(path.read_text())
    assert data == {"model": "opus", "hooks": {"PostToolUse": [other],
                                                "Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}}
    assert run.calls == [["claude", "mcp", "remove", "--scope", "user", "wigwag"]]


def test_uninstall_leaves_no_empty_hooks_behind(tmp_path):
    path = tmp_path / "settings.json"
    claude_code.install(path, run=Runner(), claude="claude", wigwag="wigwag")
    claude_code.uninstall(path, run=Runner(), claude="claude")
    assert json.loads(path.read_text()) == {}


def test_broken_settings_file_is_left_alone(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ not json")
    lines = claude_code.install(path, run=Runner(), claude="claude", wigwag="wigwag")
    assert path.read_text() == "{ not json"
    assert any("not valid JSON" in line for line in lines)


def test_without_claude_code_it_says_what_to_run(tmp_path):
    path = tmp_path / "settings.json"
    run = Runner()
    lines = claude_code.install(path, run=run, claude=None, wigwag="wigwag")
    assert run.calls == [] and any("claude mcp add --scope user wigwag -- wigwag mcp" in line for line in lines)
    assert json.loads(path.read_text())["hooks"]["Stop"] == [OURS_STOP]


def test_failed_registration_is_reported(tmp_path):
    lines = claude_code.install(tmp_path / "s.json", run=Runner(code=1, err="permission denied"),
                                claude="claude", wigwag="wigwag")
    assert any("permission denied" in line for line in lines)
