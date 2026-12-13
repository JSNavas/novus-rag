"""What enters the pack per stack (was `mix` in the shell). Equality verified with `mix` on 56 repos."""
import json

import novus_pack as pk


def _mk(tmp_path, files):
    for rel, txt in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)
    return str(tmp_path)


def test_nestjs(tmp_path):
    r = _mk(tmp_path, {"package.json": json.dumps({"dependencies": {"@nestjs/core": "1"}}), "src/a.ts": "x"})
    inc, labels = pk.includes(r, log=lambda *a: None)
    assert "NestJS" in labels and inc[:2] == ["src/**/*", "package.json"]


def test_laravel_and_vendored_dependency(tmp_path):
    files = {"composer.json": json.dumps({"repositories": [{"type": "path", "url": "./nova"}]}),
             "app/A.php": "x", "routes/web.php": "x"}
    files.update({f"nova/src/F{i}.php": "x" for i in range(6)})
    r = _mk(tmp_path, files)
    inc, labels = pk.includes(r, log=lambda *a: None)
    assert "Laravel" in labels and "app/**/*" in inc and not any(i.startswith("nova/") for i in inc)


def test_symfony_includes_config_templates_and_translations(tmp_path):
    r = _mk(tmp_path, {
        "composer.json": "{}", "src/K.php": "x", "config/routes.yaml": "x",
        "templates/index.html.twig": "x", "translations/en.yaml": "x",
        "tests/KTest.php": "noise", "public/index.php": "noise",
    })
    inc, labels = pk.includes(r, log=lambda *a: None)
    assert "Symfony" in labels
    assert "config/**/*" in inc and "templates/**/*" in inc and "translations/**/*" in inc
    assert not any(i.startswith(("tests/", "public/")) for i in inc)


def test_autodetects_code_outside_the_template_and_skips_hidden_ones(tmp_path):
    files = {"package.json": json.dumps({"dependencies": {"express": "1"}}), "src/a.js": "x"}
    files.update({f"server/f{i}.js": "x" for i in range(6)})
    files.update({f".github/f{i}.js": "x" for i in range(6)})
    r = _mk(tmp_path, files)
    inc, _ = pk.includes(r, log=lambda *a: None)
    assert "server/**/*" in inc and not any(i.startswith(".github") for i in inc)


def test_measured_noise_dirs_are_not_indexed(tmp_path):
    """Reports, locales, snapshots, fixtures and datasets were still in the pack."""
    r = _mk(tmp_path, {
        "src/a.py": "x",
        "reports/run.md": "noise",
        "locales/en.json": "{}",
        "__snapshots__/a.snap": "noise",
        "fixtures/a.py": "noise",
        "datasets/a.csv": "noise",
        "sample/app/a.ts": "noise",
        "examples/demo/a.py": "noise",
        "integration/fixture/a.ts": "noise",
    })
    files = {p for p, _ in pk.pack_files(r)}
    assert "src/a.py" in files
    assert not any(f.startswith(("reports/", "locales/", "__snapshots__/",
                                 "fixtures/", "datasets/", "sample/", "examples/",
                                 "integration/")) for f in files)


def test_generic_default_ignore_and_user_extras(monkeypatch):
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    ig = pk.ignore_list()
    assert "**/fonts/**" in ig and "node_modules/**" in ig
    monkeypatch.setenv("NOVUS_MASTER_IA_IGNORE", "a/**,b/**")
    assert pk.ignore_list() == ["a/**", "b/**"]


def test_exclusions_by_user_company_project_layers(monkeypatch, tmp_path):
    import importlib

    import novus_config
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    home = tmp_path / "home"; (home / "workspaces").mkdir(parents=True)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    (home / "config.toml").write_text('[workspace]\nname = "acme"\n[pack]\nignore_extra = ["**/mio/**"]\n')
    (home / "workspaces" / "acme.toml").write_text('[pack]\nignore_extra = ["**/empresa/**"]\nignore_remove = ["**/tests/**"]\n')
    proj = tmp_path / "proj"; proj.mkdir()
    (proj / ".novus.toml").write_text('[pack]\nignore_extra = ["**/legacy/**"]\n')
    importlib.reload(novus_config).load_state.cache_clear()
    ig = pk.ignore_list(str(proj))
    assert {"**/mio/**", "**/empresa/**", "**/legacy/**"} <= set(ig)      # all three layers add up
    assert "**/tests/**" not in ig and "node_modules/**" in ig          # the company removes one; the rest stays


def test_the_repo_list_by_default(monkeypatch, tmp_path):
    import importlib

    import novus_config
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "vacio"))
    importlib.reload(novus_config).load_state.cache_clear()
    assert pk.ignore_list(str(tmp_path)) == list(dict.fromkeys(pk.DEFAULT_IGNORE))


def test_schema_folders_enter_the_pack_whatever_the_stack(tmp_path):
    import json as _json

    import novus_pack
    (tmp_path / "package.json").write_text(_json.dumps({"dependencies": {"@nestjs/core": "10"}}))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.ts").write_text("export const a = 1;\n")
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "001.sql").write_text("CREATE TABLE t (id int);\n")
    (tmp_path / "prisma").mkdir()
    inc, _ = novus_pack.includes(str(tmp_path), log=lambda *a: None)
    assert "src/**/*" in inc and "migrations/**/*" in inc and "prisma/**/*" in inc


def test_python_build_copies_are_excluded_but_build_sources_survive(tmp_path):
    root = _mk(tmp_path, {
        "pyproject.toml": "[project]\nname = 'sample'\n",
        "module.py": "value = 1",
        "build/lib/module.py": "value = 0",
        "build/src/tool.py": "value = 2",
    })
    paths = {path for path, _ in pk.pack_files(root)}
    assert "module.py" in paths
    assert "build/lib/module.py" not in paths
    assert "build/src/tool.py" in paths


def test_indexer_excludes_python_build_copies_even_with_build_sources(tmp_path, monkeypatch):
    import index_project
    _mk(tmp_path, {
        "pyproject.toml": "[project]\nname = 'sample'\n",
        "build/lib/module.py": "value = 0",
        "build/src/tool.py": "value = 2",
    })
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(index_project, "_MASTER_IGNORE", tuple(pk.ignore_list(str(tmp_path))))
    assert index_project.should_ignore("build/lib/module.py")
    assert not index_project.should_ignore("build/src/tool.py")
def test_go_gin_detection(tmp_path):
    r = _mk(tmp_path, {
        "go.mod": (
            "module example.com/myapp\n\n"
            "go 1.23\n\n"
            "require github.com/gin-gonic/gin v1.10.0\n"
        )
    })

    assert pk.detect_stack(r)[0] == "go"


def test_go_template_includes_project_files(tmp_path):
    r = _mk(tmp_path, {
        "go.mod": "module example.com/myapp\n",
        "go.sum": "",
        "main.go": "package main\n",
        "cmd/main.go": "package main\n",
        "internal/server.go": "package internal\n",
    })

    inc, _label = pk._template(r, "go", "Go")

    assert "*.go" in inc
    assert "go.mod" in inc
    assert "go.sum" in inc
    assert "cmd/**/*" in inc
    assert "internal/**/*" in inc
