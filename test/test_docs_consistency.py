"""Non-blocking documentation/consistency checks of review_change (P3-A)."""
import pytest

import qa_review as qa


@pytest.fixture(autouse=True)
def _sin_config(tmp_path, monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "USER_CONFIG", str(tmp_path / "sin-config.toml"))
    monkeypatch.setattr(cfg, "WORKSPACES_DIR", str(tmp_path / "sin-workspaces"))
    cfg.load_state.cache_clear()
    yield
    cfg.load_state.cache_clear()


def _h(tmp_path, archivos):
    return qa.revisar(str(tmp_path), archivos)


def _hay(hs, texto):
    return any(texto in h for h in hs)


def test_commands_missing_entry_warns(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "COMMANDS.md").write_text("Use `novus-rag sync` and `novus-rag update`.\n")
    codigo = 'sub.add_parser("exportar").set_defaults(f=cmd_exportar)\n'
    hs = _h(tmp_path, {"src/cli.py": codigo})
    assert _hay(hs, "COMMANDS.md")
    assert _hay(hs, "exportar")


def test_commands_missing_entry_silent_when_doc_missing(tmp_path):
    codigo = 'sub.add_parser("exportar").set_defaults(f=cmd_exportar)\n'
    hs = _h(tmp_path, {"src/cli.py": codigo})
    assert not _hay(hs, "COMMANDS.md")


def test_doc_parity_warns_when_counterpart_unchanged(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs-es").mkdir()
    (tmp_path / "docs" / "FOO.md").write_text("x")
    (tmp_path / "docs-es" / "FOO.md").write_text("x")
    hs = _h(tmp_path, {"docs/FOO.md": "changed content"})
    assert _hay(hs, "contraparte")
    assert _hay(hs, "dessincron")


def test_doc_parity_silent_when_both_change(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs-es").mkdir()
    (tmp_path / "docs" / "FOO.md").write_text("x")
    (tmp_path / "docs-es" / "FOO.md").write_text("x")
    hs = _h(tmp_path, {"docs/FOO.md": "a", "docs-es/FOO.md": "b"})
    assert not _hay(hs, "contraparte")


def test_doc_parity_silent_when_counterpart_missing(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "FOO.md").write_text("x")
    hs = _h(tmp_path, {"docs/FOO.md": "changed"})
    assert not _hay(hs, "contraparte")


def test_novus_help_missing_entry_warns(tmp_path):
    (tmp_path / "novus_help.py").write_text("# only sync\nsync\n")
    codigo = 'sub.add_parser("exportar").set_defaults(f=cmd_exportar)\n'
    hs = _h(tmp_path, {"src/cli.py": codigo})
    assert _hay(hs, "novus_help.py")
    assert _hay(hs, "exportar")


def test_novus_help_silent_when_file_missing(tmp_path):
    codigo = 'sub.add_parser("exportar").set_defaults(f=cmd_exportar)\n'
    hs = _h(tmp_path, {"src/cli.py": codigo})
    assert not _hay(hs, "novus_help.py")
