import pytest

from wigwag import project

GOOD = '''project = "herd"

[[workspace]]
name = "research"
channels = ["herd", "general"]
'''

OLD = '''project = "herd"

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
    assert [(w.name, w.channels) for w in p.workspaces] == [("research", ["herd", "general"])]


def test_a_file_in_the_0_1_0_form_is_refused_with_what_to_write(repo):
    (repo / ".wigwag").write_text(OLD)
    with pytest.raises(project.ProjectFileError) as e:
        project.resolve(repo)
    assert 'channels = ["herd", "general"]' in str(e.value) and "\n" not in str(e.value)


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
    (repo / ".wigwag").write_text(GOOD + '\n[[workspace]]\nname = "other-lab"\nchannels = ["x"]\n')
    assert project.resolve(repo).linked is False


def test_unlink(repo):
    project.link(project.resolve(repo))
    assert project.unlink(project.resolve(repo)) is True
    assert project.resolve(repo).linked is False
    assert project.unlink(project.resolve(repo)) is False


@pytest.mark.parametrize("text", [
    'project = "herd"\n[[workspace]\nname = "x"',                      # broken TOML
    'project = "herd"\n[[workspace]]\nname = "research"\n',            # no channels
    'project = "herd"\n[[workspace]]\nname = "research"\nchannels = []\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannels = "herd"\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannels = ["herd", "Bad!"]\n',
    'project = "herd"\n[[workspace]]\nchannels = ["herd"]\n',             # no name
    '[[workspace]]\nname = "research"\nchannels = ["herd"]\n',            # no project
    'project = "has space"\n[[workspace]]\nname = "research"\nchannels = ["herd"]\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannels = ["Herd!"]\n',
    'project = "herd"\n[[workspace]]\nname = "research"\nchannels = ["herd"]\njoin = "general"\n',
    'project = "herd"\nworkspace = "research"\n',
    'project = "herd"\n',                                              # names no workspace
    'project = 7\n[[workspace]]\nname = "research"\nchannels = ["herd"]\n',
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


NOTED = '''project = "herd"

[[workspace]]
name = "research"
about = "The lab's shared board."
channels = ["herd", "general", "herd"]

[workspace.use]
herd = "The project's main channel.\\nPost progress here."
general = "Lab-wide news. Read it; post only what everyone needs."
releases = "Not followed. Announce a release here."

[[workspace]]
name = "partners"
channels = ["herd-partners"]
'''


def test_file_names_several_workspaces_and_says_what_each_channel_is_for(repo):
    (repo / ".wigwag").write_text(NOTED)
    first, second = project.resolve(repo).workspaces
    assert (first.name, first.channels) == ("research", ["herd", "general"])       # listed twice, followed once
    assert first.about == "The lab's shared board."
    assert first.use == {"herd": "The project's main channel. Post progress here.",     # always one line
                         "general": "Lab-wide news. Read it; post only what everyone needs.",
                         "releases": "Not followed. Announce a release here."}
    assert (second.name, second.channels, second.about, second.use) == ("partners", ["herd-partners"], "", {})


def test_what_channels_are_for_stays_on_this_machine(repo):
    (repo / ".wigwag").write_text(NOTED)
    sent = [w.as_dict() for w in project.resolve(repo).workspaces]
    assert sent[0] == {"name": "research", "channels": ["herd", "general"]}
    assert "use" not in sent[0] and "about" not in sent[0]


@pytest.mark.parametrize("extra", [
    'about = 7\n',
    'about = "' + "x" * 301 + '"\n',
    'use = "herd is for work"\n',
    '[workspace.use]\nHerd = "bad channel name"\n',
    '[workspace.use]\nherd = 7\n',
    '[workspace.use]\nherd = "' + "x" * 501 + '"\n',
    '[workspace.use]\n' + "".join(f'c{i} = "x"\n' for i in range(41)),
])
def test_malformed_notes_give_one_line_error(repo, extra):
    (repo / ".wigwag").write_text('project = "herd"\n[[workspace]]\nname = "research"\nchannels = ["herd"]\n' + extra)
    with pytest.raises(project.ProjectFileError) as e:
        project.resolve(repo)
    assert "\n" not in str(e.value) and len(str(e.value)) < 300
