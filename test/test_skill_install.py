"""Install the packaged skill into one explicit destination (Fase 2, PLAN-MCP-NEUTRAL).

Every case runs on its own tmp_path with simulated package resources: empty
destination, repetition, personalization, symlinks, partial failure, incomplete
source and a concurrent writer.
"""
import os
import re
from pathlib import Path

import pytest

import novus_setup
import novus_skill

# Single manifest: the simulated package and every assertion come from the
# same list the manual publishes (novus_skill.SECTIONS).
REFERENCES = tuple(n for n in novus_skill.SECTIONS if n != "overview")
FILES = ("SKILL.md",) + tuple(f"references/{n}.md" for n in REFERENCES)

SKILL_MD = """---
name: novus-rag
description: "Preferred query and evidence guide"
metadata:
  version: '1.2.0'
---

Query the indexed map with NOVUS RAG.
"""


class _FakeTraversable:
    """Minimal importlib.resources-style Traversable over a directory."""

    def __init__(self, root):
        self._root = Path(root)

    def joinpath(self, *parts):
        return _FakeTraversable(self._root.joinpath(*parts))

    def is_file(self):
        return self._root.is_file()

    def read_bytes(self):
        return self._root.read_bytes()


def _source(root: Path, drop: str | None = None) -> Path:
    """The simulated package: the skill under root/pkg/skills/novus-rag."""
    src = root / "pkg" / "skills" / "novus-rag"
    (src / "references").mkdir(parents=True, exist_ok=True)
    if drop != "SKILL.md":
        (src / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    for name in REFERENCES:
        if drop != f"references/{name}.md":
            (src / "references" / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
    return src


def _files(directory: Path) -> dict:
    return {rel: (directory / rel).read_text(encoding="utf-8") for rel in FILES}


def _tree(directory: Path) -> dict:
    return {str(p.relative_to(directory)): p.read_bytes()
            for p in sorted(directory.rglob("*")) if p.is_file()}


def test_inspect_missing_destination_writes_nothing(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "skills" / "novus-rag"
    r = novus_setup.inspect_skill(dest, src)
    assert r["status"] == "missing"
    assert r["path"] == str(dest)
    assert r["version"] is None and r["reason"]
    assert not dest.exists() and not (tmp_path / "skills").exists()   # read-only


def test_install_creates_the_destination_and_only_the_skill(tmp_path):
    src = _source(tmp_path)
    for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules"):   # personal files beside it
        (tmp_path / name).write_text(name, encoding="utf-8")
    dest = tmp_path / "skills" / "novus-rag"
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "installed" and r["path"] == str(dest)
    assert r["version"] == "1.2.0" and r["reason"]
    assert sorted(p.name for p in dest.iterdir()) == ["SKILL.md", "references"]
    assert _files(dest) == _files(src)
    assert {p.name for p in tmp_path.iterdir()} == {
        # .novus-rag is the isolated NOVUS_HOME the conftest fixture creates
        "AGENTS.md", "CLAUDE.md", ".cursorrules", "pkg", "skills", ".novus-rag"}  # nothing else touched
    for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules"):
        assert (tmp_path / name).read_text(encoding="utf-8") == name


def test_install_into_an_existing_empty_directory(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    dest.mkdir()
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "installed" and r["version"] == "1.2.0"
    assert _files(dest) == _files(src)


def test_repetition_is_idempotent_and_never_rewrites(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    assert novus_setup.install_skill(dest, src)["status"] == "installed"
    stamps = {rel: (dest / rel).stat().st_mtime_ns for rel in FILES}
    first = novus_setup.inspect_skill(dest, src)
    second = novus_setup.install_skill(dest, src)
    third = novus_setup.inspect_skill(dest, src)
    assert first["status"] == second["status"] == third["status"] == "unchanged"
    assert first["version"] == second["version"] == third["version"] == "1.2.0"
    assert {rel: (dest / rel).stat().st_mtime_ns for rel in FILES} == stamps


def test_a_personalized_destination_stays_intact(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    assert novus_setup.install_skill(dest, src)["status"] == "installed"
    personal = "---\nname: novus-rag\nmetadata:\n  version: '2.5.0'\n---\nmi guía\n"
    (dest / "SKILL.md").write_text(personal, encoding="utf-8")
    (dest / "NOTES.md").write_text("nota personal", encoding="utf-8")
    before = _tree(dest)
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    assert r_inspect["status"] == r_install["status"] == "custom"
    assert r_install["version"] == "2.5.0"      # the installed version is the personal one
    assert _tree(dest) == before                # edited file and personal note untouched


def test_a_foreign_skill_destination_is_custom(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    dest.mkdir()
    foreign = "---\nname: otra-skill\nmetadata:\n  version: '9.9.9'\n---\notra\n"
    (dest / "SKILL.md").write_text(foreign, encoding="utf-8")
    before = _tree(dest)
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom" and r["version"] == "9.9.9"
    assert "missing files" in r["reason"]
    assert _tree(dest) == before


def test_a_symlinked_destination_is_never_followed(tmp_path):
    src = _source(tmp_path)
    target = tmp_path / "real"
    target.mkdir()
    (target / "keep.md").write_text("personal", encoding="utf-8")
    dest = tmp_path / "dest"
    dest.symlink_to(target, target_is_directory=True)
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom"
    assert novus_setup.inspect_skill(dest, src)["status"] == "custom"
    assert sorted(p.name for p in target.iterdir()) == ["keep.md"]   # nothing written through it


def test_a_symlinked_file_inside_the_destination_is_not_followed(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    (dest / "references").mkdir(parents=True)
    personal = tmp_path / "personal.md"
    personal.write_text("no tocar", encoding="utf-8")
    (dest / "SKILL.md").symlink_to(personal)
    before = {p.name: p.is_symlink() for p in dest.iterdir()}
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom" and "symlink" in r["reason"]
    assert r["version"] is None
    assert personal.read_text(encoding="utf-8") == "no tocar"
    assert {p.name: p.is_symlink() for p in dest.iterdir()} == before


def test_an_incomplete_source_is_unavailable(tmp_path):
    dest = tmp_path / "dest"
    for drop in ("references/gaps.md", "SKILL.md"):
        src = _source(tmp_path / drop.replace("/", "_"), drop=drop)
        r_inspect = novus_setup.inspect_skill(dest, src)
        r_install = novus_setup.install_skill(dest, src)
        for r in (r_inspect, r_install):
            assert r["status"] == "unavailable" and r["version"] is None
            assert drop in r["reason"]
        assert not dest.exists()               # never half-installed


def test_a_source_entry_that_is_not_a_file_is_unavailable(tmp_path):
    src = _source(tmp_path)
    (src / "references" / "gaps.md").unlink()
    (src / "references" / "gaps.md").mkdir()   # a directory where a file must be
    dest = tmp_path / "dest"
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "unavailable" and "gaps.md" in r["reason"]
    assert not dest.exists()


def test_a_partial_write_failure_cleans_only_its_own_creations(tmp_path, monkeypatch):
    src = _source(tmp_path)
    original = novus_setup.new_skill_write
    calls = {"n": 0}

    def failing(path, data):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError(13, "Permission denied")
        return original(path, data)

    monkeypatch.setattr(novus_setup, "new_skill_write", failing)
    # Destination created by this call: it and its parent are removed again.
    created = tmp_path / "skills" / "novus-rag"
    r = novus_setup.install_skill(created, src)
    assert r["status"] == "unavailable" and "Permission denied" in r["reason"]
    assert not created.exists() and not (tmp_path / "skills").exists()
    # Destination that already existed empty: left exactly as it was.
    calls["n"] = 0
    existed = tmp_path / "dest"
    existed.mkdir()
    r2 = novus_setup.install_skill(existed, src)
    assert r2["status"] == "unavailable"
    assert list(existed.iterdir()) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unwritable_destination_does_not_abort_the_configuration(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    dest.mkdir()
    dest.chmod(0o500)
    try:
        r = novus_setup.install_skill(dest, src)
    finally:
        dest.chmod(0o700)
    assert r["status"] == "unavailable" and r["reason"]
    assert list(dest.iterdir()) == []
    assert novus_setup.inspect_skill(dest, src)["status"] == "missing"


def test_a_concurrent_writer_is_never_overwritten(tmp_path, monkeypatch):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    original = novus_setup.new_skill_write

    def racing(path, data):
        if path.name == "SKILL.md":           # another writer wins the race
            path.write_text("otra persona", encoding="utf-8")
        return original(path, data)

    monkeypatch.setattr(novus_setup, "new_skill_write", racing)
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom"
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == "otra persona"
    assert not (dest / "references").exists()  # our partial work cleaned up


def test_a_traversable_source_installs_like_a_path(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    r = novus_setup.install_skill(dest, _FakeTraversable(src))
    assert r["status"] == "installed" and r["version"] == "1.2.0"
    assert _files(dest) == _files(src)
    assert novus_setup.inspect_skill(dest, _FakeTraversable(src))["status"] == "unchanged"


def test_a_symlinked_parent_is_never_followed(tmp_path):
    src = _source(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.md").write_text("personal", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(out, target_is_directory=True)
    dest = link / "guide"
    before = _tree(out)
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    for r in (r_inspect, r_install):
        assert r["status"] == "custom" and r["version"] is None
        assert "symlink" in r["reason"]
    assert not (out / "guide").exists()          # nothing written through the link
    assert _tree(out) == before                  # existing destination unchanged


def test_a_dotdot_destination_is_refused(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "a" / ".." / "b"
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom" and r["version"] is None
    assert ".." in r["reason"]
    assert not (tmp_path / "b").exists()
    assert novus_setup.inspect_skill(dest, src)["status"] == "custom"


def test_a_real_write_failure_after_creation_cleans_up(tmp_path, monkeypatch):
    """OSError raised by handle.write leaves no partial file and no open fd."""
    src = _source(tmp_path)
    real_fdopen = os.fdopen
    opened = []

    def failing_fdopen(fd, *args, **kwargs):
        handle = real_fdopen(fd, *args, **kwargs)
        opened.append(handle)

        class Failing:
            def write(self, b):
                raise OSError(5, "I/O error")

            def close(self):
                handle.close()

        return Failing()

    monkeypatch.setattr(novus_setup.os, "fdopen", failing_fdopen)
    dest = tmp_path / "dest"
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "unavailable" and "I/O error" in r["reason"]
    assert not dest.exists() and not (tmp_path / "dest").exists()   # no partial SKILL.md
    assert opened and all(h.closed for h in opened)                 # no descriptor left open


def test_the_installer_manifest_is_the_single_section_list():
    """One manifest: the installer delivers exactly what novus_skill.SECTIONS declares."""
    assert novus_setup._SKILL_REFERENCES == REFERENCES
    assert novus_setup._SKILL_FILES == FILES
    assert "client-brief" in novus_setup._SKILL_REFERENCES
    assert FILES == ("SKILL.md",) + tuple(
        f"references/{n}.md" for n in novus_skill.SECTIONS if n != "overview")


def test_the_real_skill_installs_into_a_temp_destination_and_every_link_resolves(tmp_path):
    """The packaged skill (real files) installs whole and every reference link is real."""
    src = novus_skill.skill_root()
    dest = tmp_path / "novus-rag"
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "installed", r["reason"]
    assert r["version"] == novus_skill.skill_version()
    assert _files(dest) == _files(src)                    # every manifest file delivered
    skill_md = (dest / "SKILL.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((references/[^)\s]+\.md)\)", skill_md)
    assert set(links) == set(FILES[1:])                   # every reference linked from SKILL.md
    for link in links:
        assert (dest / link).is_file(), link              # and every link is a real file
    assert novus_setup.inspect_skill(dest, src)["status"] == "unchanged"


OLD_SKILL_MD = SKILL_MD.replace("'1.2.0'", "'1.1.0'") + "\nOld official wording.\n"


def _old_copy(dest: Path) -> dict:
    """Write a complete simulated previous official copy; return its bytes."""
    (dest / "references").mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(OLD_SKILL_MD, encoding="utf-8")
    for name in REFERENCES:
        (dest / "references" / f"{name}.md").write_text(
            f"# {name}\n", encoding="utf-8")
    return {rel: (dest / rel).read_bytes() for rel in FILES}


def _mark_previous(monkeypatch, files: dict) -> None:
    known = set(novus_setup._SKILL_PREVIOUS_FINGERPRINTS)
    known.add(novus_setup._skill_fingerprint(files))
    monkeypatch.setattr(novus_setup, "_SKILL_PREVIOUS_FINGERPRINTS",
                        frozenset(known))


def test_an_official_previous_copy_is_outdated_and_never_overwritten(
        tmp_path, monkeypatch):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    old_files = _old_copy(dest)
    _mark_previous(monkeypatch, old_files)
    before = _tree(dest)
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    for r in (r_inspect, r_install):
        assert r["status"] == "outdated"
        assert r["version"] == "1.1.0"
        assert "actualización" in r["reason"]
        assert "respaldo" in r["reason"]
        assert "directorio nuevo" in r["reason"]
        assert "novus-rag skill install --to" in r["reason"]
        assert "novus_rag_contract()" in r["reason"]
    assert _tree(dest) == before


def test_an_edited_old_version_copy_is_custom_not_outdated(
        tmp_path, monkeypatch):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    old_files = _old_copy(dest)
    _mark_previous(monkeypatch, old_files)
    (dest / "references" / "gaps.md").write_text("# mine\n", encoding="utf-8")
    before = _tree(dest)
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    assert r_inspect["status"] == r_install["status"] == "custom"
    assert r_inspect["version"] == "1.1.0"
    assert _tree(dest) == before


def test_same_version_alone_does_not_make_a_copy_official(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    assert novus_setup.install_skill(dest, src)["status"] == "installed"
    (dest / "SKILL.md").write_text(
        SKILL_MD.replace("Preferred query and evidence guide", "my guide"),
        encoding="utf-8")
    before = _tree(dest)
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    assert r_inspect["status"] == r_install["status"] == "custom"
    assert r_inspect["version"] == "1.2.0"
    assert "differs from the packaged skill" in r_inspect["reason"]
    assert _tree(dest) == before


def test_a_symlinked_old_official_copy_is_custom_not_outdated(
        tmp_path, monkeypatch):
    src = _source(tmp_path)
    dest = tmp_path / "dest"
    old_files = _old_copy(dest)
    _mark_previous(monkeypatch, old_files)
    real = tmp_path / "real-skill.md"
    real.write_text(OLD_SKILL_MD, encoding="utf-8")
    (dest / "SKILL.md").unlink()
    (dest / "SKILL.md").symlink_to(real)
    before = {p.name: p.is_symlink() for p in dest.iterdir()}
    r_inspect = novus_setup.inspect_skill(dest, src)
    r_install = novus_setup.install_skill(dest, src)
    for r in (r_inspect, r_install):
        assert r["status"] == "custom"
        assert "symlink" in r["reason"]
    assert real.read_text(encoding="utf-8") == OLD_SKILL_MD
    assert {p.name: p.is_symlink() for p in dest.iterdir()} == before
