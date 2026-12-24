"""Tests for the skill preference file (skill-preferences.json).

Every test runs against an isolated NOVUS_HOME with novus_config.USER_DIR patched, so
nothing here touches the real ~/.novus-rag or any TOML file of the account.
"""
from __future__ import annotations

import json
import os

import pytest

import novus_config

GLOBAL = "__global__"


@pytest.fixture()
def user_dir(tmp_path, monkeypatch):
    """An isolated home: NOVUS_HOME set and USER_DIR patched to it."""
    home = tmp_path / "novus-home"
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "USER_DIR", str(home))
    return home


def prefs_file(user_dir):
    return user_dir / "skill-preferences.json"


# ── Absence and defaults ─────────────────────────────────────────────────────
def test_absent_file_is_enabled_and_reads_create_nothing(user_dir):
    assert novus_config.skill_preference() is True
    assert novus_config.skill_preference("opencode") is True
    assert novus_config.skill_preference("claude-code") is True
    assert not user_dir.exists()          # a read never creates dir nor file


def test_save_rejects_invalid_arguments_without_creating_anything(user_dir):
    with pytest.raises(ValueError):
        novus_config.save_skill_preference("yes")           # type: ignore[arg-type]
    with pytest.raises(ValueError):
        novus_config.save_skill_preference(True, "")        # empty client id
    assert not user_dir.exists()


# ── Global preference ────────────────────────────────────────────────────────
def test_global_disable_persists_idempotent_and_mode_0600(user_dir):
    novus_config.save_skill_preference(False)
    first = prefs_file(user_dir).read_text()
    assert novus_config.skill_preference() is False
    assert novus_config.skill_preference("opencode") is False
    novus_config.save_skill_preference(False)               # idempotent
    assert prefs_file(user_dir).read_text() == first
    assert novus_config.skill_preference() is False         # re-read
    assert prefs_file(user_dir).stat().st_mode & 0o777 == 0o600
    # only the final file: the atomic temp was renamed, nothing else left behind
    assert sorted(p.name for p in user_dir.iterdir()) == ["skill-preferences.json"]


def test_global_disable_prevails_over_client_enable(user_dir):
    novus_config.save_skill_preference(False)
    novus_config.save_skill_preference(True, "opencode")
    data = json.loads(prefs_file(user_dir).read_text())
    assert data[GLOBAL] is False                            # global kept
    assert data["opencode"] is True
    assert novus_config.skill_preference("opencode") is False
    assert novus_config.skill_preference() is False


def test_saved_file_is_flat_global_and_client_keys(user_dir):
    novus_config.save_skill_preference(False)
    novus_config.save_skill_preference(False, "opencode")
    data = json.loads(prefs_file(user_dir).read_text())
    assert data == {GLOBAL: False, "opencode": False}


# ── Per-client preference ────────────────────────────────────────────────────
def test_client_disable_affects_only_that_client(user_dir):
    novus_config.save_skill_preference(False, "opencode")
    assert novus_config.skill_preference("opencode") is False
    assert novus_config.skill_preference("claude-code") is True
    assert novus_config.skill_preference() is True
    novus_config.save_skill_preference(True, "opencode")     # re-enable one client
    assert novus_config.skill_preference("opencode") is True
    assert novus_config.skill_preference("claude-code") is True


# ── config.toml is never touched ─────────────────────────────────────────────
def test_save_leaves_config_toml_untouched(user_dir):
    user_dir.mkdir(parents=True)
    config = user_dir / "config.toml"
    config.write_text('[mcp]\ntransport = "stdio"\n')
    before = config.read_bytes()
    novus_config.save_skill_preference(False, "opencode")
    novus_config.save_skill_preference(True)
    assert config.read_bytes() == before
    assert prefs_file(user_dir).exists()


# ── Unreadable content: read False, save refuses, no overwrite ───────────────
def test_corrupt_file_reads_false_and_save_refuses_without_overwriting(user_dir):
    user_dir.mkdir(parents=True)
    prefs_file(user_dir).write_text("{not json")
    assert novus_config.skill_preference() is False
    assert novus_config.skill_preference("opencode") is False
    with pytest.raises(ValueError):
        novus_config.save_skill_preference(False)
    assert prefs_file(user_dir).read_text() == "{not json"   # previous content intact


def test_non_object_and_non_bool_values_read_false_and_save_refuses(user_dir):
    user_dir.mkdir(parents=True)
    prefs_file(user_dir).write_text("[false]")
    assert novus_config.skill_preference() is False
    prefs_file(user_dir).write_text('{"opencode": "no"}')
    assert novus_config.skill_preference("opencode") is False
    with pytest.raises(ValueError):
        novus_config.save_skill_preference(True, "claude-code")
    assert prefs_file(user_dir).read_text() == '{"opencode": "no"}'


# ── Symlink: never followed, never written through ───────────────────────────
def test_symlink_reads_false_and_save_raises_leaving_target_intact(user_dir, tmp_path):
    user_dir.mkdir(parents=True)
    target = tmp_path / "elsewhere.json"
    target.write_text('{"opencode": false}')
    prefs_file(user_dir).symlink_to(target)
    assert novus_config.skill_preference("opencode") is False # must not follow it
    with pytest.raises(OSError):
        novus_config.save_skill_preference(True, "opencode")
    assert target.read_text() == '{"opencode": false}'


# ── Failed write: controllable error, previous content kept ──────────────────
def test_write_error_raises_and_keeps_previous_content(user_dir, monkeypatch):
    novus_config.save_skill_preference(False, "opencode")
    before = prefs_file(user_dir).read_text()
    seen = {}

    def boom(src, dst):
        seen["src"] = src
        raise OSError(28, "no space left on device")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            novus_config.save_skill_preference(True, "claude-code")
    # temp lived in the same directory (atomic rename) and was cleaned up
    assert os.path.dirname(seen["src"]) == str(user_dir)
    assert sorted(p.name for p in user_dir.iterdir()) == ["skill-preferences.json"]
    assert prefs_file(user_dir).read_text() == before        # no content lost
    assert novus_config.skill_preference("opencode") is False
    assert novus_config.skill_preference("claude-code") is True
