import pytest

from wigwag import project

GOOD = '''project = "herd"

[[workspace]]
name = "research"
channel = "herd"
join = ["general"]
'''


@pytest.fixture
def repo(tmp_path, home):
    root = tmp_path / "repo"
    (root / "src" / "deep").mkdir(parents=True)
    (root / ".wigwag").write_text(GOOD)
    return root


def test_resolve_finds_file_from_a_subfolder(repo):
    p = project.resolve(repo / "src" / "deep")
    assert p.name == "herd" and p.root == repo.resolve()
    assert [(w.name, w.channel, w.join) for w in p.workspaces] == [("research", "herd", ["general"])]


def test_no_project_file_means_none(tmp_path, home):
    assert project.resolve(tmp_path) is None


def test_unlinked_repo_reports_linked_false(repo):
    assert project.resolve(repo).linked is False


def test_link_records_repo_root_outside_the_repo(repo, home):
    from wigwag import config
    project.link(project.resolve(repo))
    assert project.resolve(repo / "src").linked is True
    links = config.read_json(config.paths().links_file, {})
    assert str(repo.resolve()) in links["links"] and links["links"][str(repo.resolve())]["workspaces"] == ["research"]
    assert sorted(p.name for p in repo.iterdir()) == [".wigwag", "src"]       # nothing written into the repo


def test_copied_repo_at_another_path_is_not_linked(repo, tmp_path):
    import shutil
    project.link(project.resolve(repo))
    copy = tmp_path / "elsewhere"
    shutil.copytree(repo, copy)
    assert project.resolve(copy).linked is False


def test_file_that_later_names_another_workspace_needs_linking_again(repo):
    project.link(project.resolve(repo))
    (repo / ".wigwag").write_text(GOOD + '\n[[workspace]]\nname = "other-lab"\nchannel = "x"\n')
    assert project.resolve(repo).linked is False


def test_unlink(repo):
    project.link(project.resolve(repo))
    assert project.unlink(project.resolve(repo)) is True
    assert project.resolve(repo).linked is False
    assert project.unlink(project.resolve(repo)) is False


@pytest.mark.parametrize("text", [
    'project = "herd"\n[[workspace]\nname = "x"',                      # broken TOML
    'project = "herd"\n[[workspace]]\nname = "research"\n',            # no channel
    'project = "herd"\n[[workspace]]\nchannel = "herd"\n',             # no name
    '[[workspace]]\nname = "research"\nchannel = "herd"\n',            # no project
    'project = "has space"\n[[workspace]]\nname = "research"\nchannel = "herd"\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannel = "Herd!"\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannel = "herd"\njoin = "general"\n',
    'project = "herd"\nworkspace = "research"\n',
    'project = "herd"\n',                                              # names no workspace
    'project = 7\n[[workspace]]\nname = "research"\nchannel = "herd"\n',
])
def test_malformed_file_gives_one_line_error(repo, text):
    (repo / ".wigwag").write_text(text)
    with pytest.raises(project.ProjectFileError) as e:
        project.resolve(repo)
    message = str(e.value)
    assert "\n" not in message and "Traceback" not in message and ".wigwag" in message and len(message) < 300


def test_missing_channel_or_name_is_an_error(repo):
    (repo / ".wigwag").write_text('project = "herd"\n[[workspace]]\nname = "research"\n')
    with pytest.raises(project.ProjectFileError) as e:
        project.resolve(repo)
    assert "channel" in str(e.value)


def test_unreadable_or_huge_file_is_an_error(repo):
    (repo / ".wigwag").write_bytes(b"\xff\xfe" + b"x" * 10)
    with pytest.raises(project.ProjectFileError):
        project.resolve(repo)
    (repo / ".wigwag").write_text("#" * 70000)
    with pytest.raises(project.ProjectFileError):
        project.resolve(repo)
