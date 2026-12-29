"""cmd_clean must not delete user-owned client configuration files."""
import novus_cli


def test_cmd_clean_purges_artifacts_and_keeps_user_config(tmp_path, monkeypatch):
    user_files = {
        ".claude/settings.json": b'{"permissions": {"allow": ["Bash(ls)"]}}\n',
        ".claude/settings.local.json": b'{"env": {"FOO": "bar"}}\n',
        ".claudecode.json": b'{"model": "custom"}\n',
        "CLAUDE.md": b"# Project instructions\nDo not touch me.\n",
    }
    for rel, content in user_files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    artifacts = ("repomix-output.xml", ".graphify_analysis.json", "graph.json")
    for name in artifacts:
        (tmp_path / name).write_text("artifact\n", encoding="utf-8")

    graph_cache = tmp_path / "graphify-out"
    graph_cache.mkdir()
    (graph_cache / "graph.json").write_text("cache\n", encoding="utf-8")
    (graph_cache / "ast.json").write_text("ast\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    assert novus_cli.cmd_clean() == 0

    for rel, content in user_files.items():
        path = tmp_path / rel
        assert path.is_file(), f"{rel} must survive cmd_clean"
        assert path.read_bytes() == content, f"{rel} must stay byte-for-byte identical"

    for name in artifacts:
        assert not (tmp_path / name).exists(), f"{name} must be removed by cmd_clean"

    assert graph_cache.is_dir()
    assert (graph_cache / "graph.json").read_text(encoding="utf-8") == "cache\n"
    assert (graph_cache / "ast.json").read_text(encoding="utf-8") == "ast\n"
