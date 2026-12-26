"""Deterministic tests for the preflight exclusion hints and their CLI wiring."""
import argparse

import novus_cli
import novus_excludes as ne


def _code(root, name="app", count=3):
    for i in range(count):
        (root / f"{name}_{i}.py").write_text("x = 1\n", encoding="utf-8")


def test_scan_noise_flags_backtest(tmp_path):
    d = tmp_path / "backtest"
    d.mkdir()
    for i in range(25):
        (d / f"case_{i}.py").write_text("x = 1\n", encoding="utf-8")
    _code(tmp_path)
    found = ne.scan_noise(str(tmp_path))
    assert any(c["path"] == "backtest/" and c["count"] == 25 and c["kind"] == "dir" for c in found)


def test_scan_noise_ignores_two_fixture_files(tmp_path):
    d = tmp_path / "fixtures"
    d.mkdir()
    (d / "a.json").write_text("{}", encoding="utf-8")
    (d / "b.json").write_text("{}", encoding="utf-8")
    _code(tmp_path)
    assert ne.scan_noise(str(tmp_path)) == []


def test_scan_noise_skips_already_ignored_dirs(tmp_path):
    d = tmp_path / "node_modules" / "backtest"
    d.mkdir(parents=True)
    for i in range(30):
        (d / f"m_{i}.py").write_text("x = 1\n", encoding="utf-8")
    _code(tmp_path)
    assert ne.scan_noise(str(tmp_path)) == []


def test_scan_noise_flags_large_data_file(tmp_path):
    _code(tmp_path, count=10)
    big = tmp_path / "train.csv"
    big.write_bytes(b"x" * ((1 << 20) + 1))
    found = ne.scan_noise(str(tmp_path))
    assert any(c["path"] == "train.csv" and c["kind"] == "file" and c["size_mb"] > 1 for c in found)


def test_apply_exclude_is_idempotent_and_remove_works(tmp_path):
    cfg = tmp_path / ".novus-rag.toml"
    cfg.write_text("# keep me\n[pack]\nignore = [\"x\"]\n\n[index]\ncommunity_llm_max = 3\n",
                   encoding="utf-8")
    first = ne.apply_exclude("backtest/", root=str(tmp_path))
    text = cfg.read_text(encoding="utf-8")
    assert first["changed"] is True
    assert 'exclude = ["backtest/**"]' in text
    for kept in ("# keep me", 'ignore = ["x"]', "community_llm_max = 3"):
        assert kept in text
    second = ne.apply_exclude("backtest/", root=str(tmp_path))
    assert second["changed"] is False
    assert cfg.read_text(encoding="utf-8").count("backtest/**") == 1
    ne.apply_exclude("research/", root=str(tmp_path))
    assert 'exclude = ["backtest/**", "research/**"]' in cfg.read_text(encoding="utf-8")
    removed = ne.remove_exclude("backtest/", root=str(tmp_path))
    assert removed["changed"] is True
    text = cfg.read_text(encoding="utf-8")
    assert "backtest/**" not in text and "research/**" in text
    assert ne.remove_exclude("backtest/", root=str(tmp_path))["changed"] is False


def test_apply_exclude_creates_config_when_missing(tmp_path):
    res = ne.apply_exclude("apps/ai-engine/backtest/", root=str(tmp_path))
    assert res["changed"] is True
    assert (tmp_path / ".novus-rag.toml").read_text(encoding="utf-8") == (
        "[index]\nexclude = [\"apps/ai-engine/backtest/**\"]\n")


def test_recommendation_block_has_path_count_and_exact_command(tmp_path):
    d = tmp_path / "backtest"
    d.mkdir()
    for i in range(25):
        (d / f"case_{i}.py").write_text("x = 1\n", encoding="utf-8")
    _code(tmp_path)
    block = ne.format_recommendation(ne.scan_noise(str(tmp_path)))
    assert "backtest/" in block
    assert "25 ficheros" in block
    assert "[index]" in block and "exclude = [\"backtest/**\"]" in block
    assert "novus-rag config --exclude backtest/" in block


def test_config_cli_writes_and_reports_path(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert novus_cli.main(["config", "--exclude", "backtest/"]) == 0
    out = capsys.readouterr().out
    assert './.novus-rag.toml' in out and 'backtest/**' in out
    assert 'exclude = ["backtest/**"]' in (tmp_path / ".novus-rag.toml").read_text(encoding="utf-8")
    assert novus_cli.main(["config", "--remove", "backtest/"]) == 0
    # The configured output language decides the wording; both are valid.
    out = capsys.readouterr().out
    assert "Eliminado" in out or "Removed" in out
    assert 'exclude = []' in (tmp_path / ".novus-rag.toml").read_text(encoding="utf-8")


def _sync_args(no_hints=False):
    return argparse.Namespace(proyecto=None, force=False, wait=False, no_hints=no_hints)


def _stub_sync(monkeypatch, tmp_path):
    import novus_hooks
    import novus_pack
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "test")
    monkeypatch.setattr(novus_cli, "cmd_clean", lambda: 0)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: 0)
    monkeypatch.setattr(novus_pack, "empaquetar",
                        lambda *_a, **_k: (_ for _ in ()).throw(
                            AssertionError("legacy repomix pack must not be called")))
    monkeypatch.setattr(novus_cli, "_indexer", lambda *_a: 0)
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    monkeypatch.setattr(ne, "scan_noise", lambda root=".": [
        {"path": "backtest/", "count": 25, "share": 0.9, "reason": "backtest",
         "kind": "dir", "pattern": "backtest/**"}])


def test_sync_prints_hint_before_indexing(tmp_path, monkeypatch, capsys):
    _stub_sync(monkeypatch, tmp_path)
    assert novus_cli.cmd_sync(_sync_args()) == 0
    out = capsys.readouterr().out
    assert "Preflight" in out and "25 ficheros" in out
    # Language-independent: the hint must come before the indexing work, which
    # starts after the banner, so the hint is in the first part of the output.
    assert out.index("Preflight") < out.index("LanceDB"), out[:1200]


def test_sync_hint_can_be_silenced(tmp_path, monkeypatch, capsys):
    _stub_sync(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXCLUDE_HINTS", "1")
    assert novus_cli.cmd_sync(_sync_args()) == 0
    assert "Preflight" not in capsys.readouterr().out
    monkeypatch.delenv("NOVUS_NO_EXCLUDE_HINTS")
    assert novus_cli.cmd_sync(_sync_args(no_hints=True)) == 0
    assert "Preflight" not in capsys.readouterr().out


def test_remove_exclude_dir_without_slash_uses_root_not_cwd(tmp_path, monkeypatch):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    root = tmp_path / "project"
    (root / "noise").mkdir(parents=True)
    cfg = root / ".novus-rag.toml"
    cfg.write_text('[index]\nexclude = ["noise/**", "keep/**"]\n', encoding="utf-8")

    res = ne.remove_exclude("noise", root=str(root))

    assert res["pattern"] == "noise/**"
    assert res["changed"] is True
    assert cfg.read_text(encoding="utf-8") == '[index]\nexclude = ["keep/**"]\n'


def test_to_pattern_detects_dir_under_root_even_when_cwd_has_a_file(tmp_path, monkeypatch):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    (cwd / "data").write_text("not a directory\n", encoding="utf-8")
    monkeypatch.chdir(cwd)
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)

    assert ne._to_pattern("data", str(root)) == "data/**"
    assert ne._to_pattern("data/", str(root)) == "data/**"
    assert ne._to_pattern("data\\", str(root)) == "data/**"
    assert ne._to_pattern("*.tmp", str(root)) == "*.tmp"


def test_apply_remove_roundtrip_with_root_distinct_from_cwd(tmp_path, monkeypatch):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    root = tmp_path / "project"
    (root / "noise").mkdir(parents=True)
    (root / "big.csv").write_bytes(b"x")
    cfg = root / ".novus-rag.toml"
    cfg.write_text('[index]\nexclude = ["preexist/**"]\n', encoding="utf-8")

    added = ne.apply_exclude("noise", root=str(root))
    assert added["pattern"] == "noise/**"
    assert 'exclude = ["preexist/**", "noise/**"]' in cfg.read_text(encoding="utf-8")

    added_file = ne.apply_exclude("big.csv", root=str(root))
    assert added_file["pattern"] == "big.csv"
    assert 'exclude = ["preexist/**", "noise/**", "big.csv"]' in cfg.read_text(encoding="utf-8")

    removed_dir = ne.remove_exclude("noise/", root=str(root))
    assert removed_dir["changed"] is True
    text = cfg.read_text(encoding="utf-8")
    assert "noise/**" not in text and "preexist/**" in text and "big.csv" in text

    removed_file = ne.remove_exclude("big.csv", root=str(root))
    assert removed_file["pattern"] == "big.csv"
    assert 'exclude = ["preexist/**"]' in cfg.read_text(encoding="utf-8")

    assert ne.remove_exclude("noise", root=str(root))["changed"] is False
