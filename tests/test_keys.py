import os
import stat

import pytest

from wigwag import config, keys


def test_paths_live_under_the_settings_folder(home):
    p = config.paths()
    assert p.config_file == home / "config.json" and p.key_file == home / "machine.key"
    assert p.links_file == home / "links.json"


def test_default_settings_folder_is_dot_config(monkeypatch, tmp_path):
    monkeypatch.delenv("WIGWAG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert config.paths().key_file == tmp_path / ".config" / "wigwag" / "machine.key"


def test_key_file_is_owner_only(home):
    path = config.paths().key_file
    keys.create(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


def test_load_returns_the_same_key(home):
    path = config.paths().key_file
    made = keys.create(path)
    assert keys.public_b64(keys.load(path)) == keys.public_b64(made)
    assert len(keys.public_b64(made)) == 43


def test_create_never_overwrites(home):
    path = config.paths().key_file
    keys.create(path)
    with pytest.raises(FileExistsError):
        keys.create(path)


def test_load_refuses_a_key_others_can_read(home):
    path = config.paths().key_file
    keys.create(path)
    os.chmod(path, 0o644)
    with pytest.raises(keys.KeyFileError) as e:
        keys.load(path)
    assert "chmod 600" in str(e.value)


def test_settings_round_trip(home):
    assert config.load() == {}
    config.save({"server": "https://wigwag.dev", "machine_id": "m1"})
    assert config.load() == {"server": "https://wigwag.dev", "machine_id": "m1"}
    assert stat.S_IMODE(os.stat(config.paths().config_file).st_mode) == 0o600
