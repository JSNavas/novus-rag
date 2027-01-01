"""What enters the pack per stack (was `mix` in the shell). Equality verified with `mix` on 56 repos."""
import json
import os
import shutil

import pytest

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


@pytest.mark.parametrize("files, stack", [
    (["app/layout.tsx"], "nextjs-app"),
    (["app/page.tsx", "pages/legacy.tsx"], "nextjs-app"),
    (["src/app/page.jsx"], "nextjs-app"),
    (["pages/index.tsx"], "nextjs"),
    (["pages/index.tsx", "app/utils.ts"], "nextjs"),
])
def test_nextjs_router(tmp_path, monkeypatch, files, stack):
    import index_project

    root = _mk(tmp_path, {
        "package.json": json.dumps({"dependencies": {"next": "15", "react": "19"}}),
        **{path: "export default function Page() { return null; }" for path in files},
    })
    assert pk.detect_stack(root)[0] == stack
    monkeypatch.chdir(tmp_path)
    assert index_project.detect_stack() == stack
    assert set(files) <= dict(pk.pack_files(root)).keys()


@pytest.mark.parametrize("config", ["next.config.js", "next.config.mjs", "next.config.ts"])
def test_nextjs_config_without_dependency(tmp_path, monkeypatch, config):
    import index_project

    root = _mk(tmp_path, {
        config: "export default {};",
        "app/layout.tsx": "export default function Layout() { return null; }",
        "app/api/items/route.ts": "export function GET() { return Response.json([]); }",
        "middleware.ts": "export function middleware() {}",
    })
    monkeypatch.chdir(tmp_path)
    assert pk.detect_stack(root)[0] == index_project.detect_stack() == "nextjs-app"
    assert {config, "app/api/items/route.ts", "middleware.ts"} <= dict(pk.pack_files(root)).keys()


def test_react_app_directory_does_not_imply_nextjs(tmp_path, monkeypatch):
    import index_project

    root = _mk(tmp_path, {
        "package.json": json.dumps({"dependencies": {"react": "19"}}),
        "app/layout.tsx": "export default function Layout() { return null; }",
    })
    monkeypatch.chdir(tmp_path)
    assert pk.detect_stack(root)[0] == index_project.detect_stack() == "react"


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


def _node_root_fixture(tmp_path, dependency):
    return _mk(tmp_path, {
        "package.json": json.dumps({"name": "sample", "dependencies": {dependency: "1"}}),
        "server.js": "export const start = () => 1;\n",
        "config.ts": "export const conf = 1;\n",
        "lib/helper.js": "export const h = 1;\n",
        "src/main.ts": "export const m = 1;\n",
    })


def test_node_root_source_enters_the_pack(tmp_path, monkeypatch):
    """A Node entry point lives at the repo root, not under lib/src."""
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    expected = {"express": "express", "fastify": "fastify", "some-lib": "node"}
    for dependency, stack in expected.items():
        case = tmp_path / dependency
        case.mkdir()
        root = _node_root_fixture(case, dependency)
        paths = dict(pk.pack_files(root))
        assert pk.detect_stack(root)[0] == stack
        assert "server.js" in paths
        assert "export const start" in paths["server.js"]
        assert "config.ts" in paths
        assert "lib/helper.js" in paths and "src/main.ts" in paths
        assert "package.json" in paths


def test_node_root_source_respects_exclusions(tmp_path, monkeypatch):
    """The new root includes do not override ignore rules, gitignore or symlinks."""
    monkeypatch.setenv("NOVUS_MASTER_IA_IGNORE", "dropped-root.js")
    root = _mk(tmp_path, {
        "package.json": json.dumps({"name": "sample", "dependencies": {"fastify": "1"}}),
        "server.js": "export const start = () => 1;\n",
        "dropped-root.js": "export const no = 1;\n",
        ".gitignore": "gitignored-root.js\n",
        "gitignored-root.js": "export const no = 1;\n",
        ".hidden.js": "export const no = 1;\n",
        "secret.env": "KEY=value\n",
        "node_modules/pkg/index.js": "export const no = 1;\n",
        "dist/bundle.js": "export const no = 1;\n",
    })
    os.symlink(os.path.join(root, "server.js"), os.path.join(root, "linked.js"))
    paths = dict(pk.pack_files(root))
    assert "server.js" in paths
    for excluded in ("dropped-root.js", "gitignored-root.js", ".hidden.js", "secret.env",
                     "node_modules/pkg/index.js", "dist/bundle.js", "linked.js", ".gitignore"):
        assert excluded not in paths


@pytest.mark.parametrize("dependency", ["express", "fastify", "some-lib"])
def test_node_root_name_does_not_pull_out_of_template_homonym(tmp_path, monkeypatch, dependency):
    """A bare root name must not match the same basename in an unrelated folder.

    `other/` holds a single file, below CODE_DIR_MIN, so autodetection cannot be
    the reason it would enter the pack.
    """
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    root = _mk(tmp_path, {
        "package.json": json.dumps({"name": "sample", "dependencies": {dependency: "1"}}),
        "server.js": "export const root = 1;\n",
        "lib/helper.js": "export const h = 1;\n",
        "lib/server.js": "export const lib_server = 1;\n",
        "src/main.ts": "export const m = 1;\n",
        "src/server.js": "export const src_server = 1;\n",
        "other/server.js": "export const OTHER = 1;\n",
    })
    paths = dict(pk.pack_files(root))
    assert pk.detect_stack(root)[0] in ("express", "fastify", "node")
    assert "server.js" in paths and "export const root" in paths["server.js"]
    # directories selected by the template keep their own homonyms
    assert "lib/server.js" in paths and "src/server.js" in paths
    # the out-of-template folder is below the autodetect threshold and shares
    # only the basename, so it must not enter the pack
    assert "other/server.js" not in paths
    assert "export const OTHER" not in "".join(paths.values())


def test_node_root_source_names_with_glob_chars_are_literal(tmp_path, monkeypatch):
    """Real filenames with glob characters are matched literally, not as patterns."""
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    root = _mk(tmp_path, {
        "package.json": json.dumps({"name": "sample", "dependencies": {"fastify": "1"}}),
        "server[1].js": "export const literal = 1;\n",
        "other/server1.js": "export const decoy = 1;\n",
    })
    paths = dict(pk.pack_files(root))
    assert "server[1].js" in paths
    assert "other/server1.js" not in paths


def test_node_root_source_all_eight_extensions(tmp_path, monkeypatch):
    """The eight promised JS/TS extensions reach the pack from the root."""
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    exts = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
    files = {"package.json": json.dumps({"name": "sample", "dependencies": {"fastify": "1"}})}
    files.update({f"entry{i}{ext}": f"export const e{i} = {i};\n"
                  for i, ext in enumerate(exts)})
    root = _mk(tmp_path, files)
    paths = dict(pk.pack_files(root))
    assert {f"entry{i}{ext}" for i, ext in enumerate(exts)} <= set(paths)


@pytest.mark.skipif(shutil.which("repomix") is None,
                    reason="repomix is not installed; the XML pack path cannot be exercised")
def test_node_root_includes_reach_repomix_xml_unchanged(tmp_path, monkeypatch):
    """The '@root:' -> '--include' translation keeps exact root names in the real XML.

    This exercises the whole path: the real repomix subprocess and the indexer's
    XML parser, not the argv or the include helper. A bare root name must not
    pull an out-of-template homonym, and glob chars in a real name stay literal.
    """
    from index_project import parse_repomix_xml

    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    root = _mk(tmp_path, {
        "package.json": json.dumps({"name": "sample", "dependencies": {"fastify": "1"}}),
        "server.js": "export const root = 1;\n",
        "config.ts": "export const conf = 1;\n",
        "server[1].js": "export const literal = 1;\n",
        "lib/helper.js": "export const h = 1;\n",
        "lib/server.js": "export const lib_server = 1;\n",
        "src/main.ts": "export const m = 1;\n",
        "src/server.js": "export const src_server = 1;\n",
        "other/server.js": "export const OTHER = 1;\n",
        "other/server1.js": "export const DECOY = 1;\n",
    })
    assert pk.empaquetar(root, log=lambda *_: None) == 0
    parsed = dict(parse_repomix_xml(os.path.join(root, "repomix-output.xml")))

    assert "server.js" in parsed and "export const root" in parsed["server.js"]
    assert "config.ts" in parsed
    assert "server[1].js" in parsed and "export const literal" in parsed["server[1].js"]
    # directories selected by the template keep their own homonyms
    assert "lib/server.js" in parsed and "src/server.js" in parsed
    # out-of-template names share only the basename and must not ride along
    assert "other/server.js" not in parsed and "other/server1.js" not in parsed
    assert not any("OTHER" in c or "DECOY" in c for c in parsed.values())
