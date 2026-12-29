"""`novus-rag review --base REF` and route-consumer findings in review."""
import subprocess
from types import SimpleNamespace

import i18n
import novus_cli
import qa_review


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True,
                          capture_output=True, text=True)


def _init_repo(tmp_path, name="repo"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


def _commit_all(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=test@example.com", "-c", "user.name=Test",
         "commit", "-qm", message)


def _prepare_review(monkeypatch, tmp_path, repo, *, lang="es", findings=None,
                    route_findings=None):
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home" / ".novus-rag"))
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: lang)
    monkeypatch.setattr(novus_cli, "_table", lambda: object())
    import novus_mcp
    import task_resolver as tr

    seen = {"task": [], "route": []}
    static = findings if findings is not None else [
        "- ❌ `src/a.ts:1` problema en la línea cambiada"]
    monkeypatch.setattr(tr, "revisar", lambda table, project, archivos, **_k: static)
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def verify_ok(path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(novus_mcp, "verify_file", verify_ok)

    if route_findings is None:
        def route_fn(project, old, new, **_k):
            seen["route"].append((project, dict(old), dict(new)))
            return []
    else:
        def route_fn(project, old, new, **_k):
            seen["route"].append((project, dict(old), dict(new)))
            return route_findings
    monkeypatch.setattr(novus_mcp, "route_consumer_findings", route_fn)
    return seen


def test_base_reviews_committed_and_uncommitted_lines_only(monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "a.ts").write_text(
        "const a = 1;\nconst b = 2;\nconst c = 3;\n", encoding="utf-8")
    _commit_all(repo, "base")
    _git(repo, "checkout", "-qb", "feature")
    (repo / "src" / "a.ts").write_text(
        "const a = 10;\nconst b = 2;\nconst c = 3;\n", encoding="utf-8")
    _commit_all(repo, "committed change")
    (repo / "src" / "a.ts").write_text(
        "const a = 10;\nconst b = 2;\nconst c = 30;\n", encoding="utf-8")
    findings = [
        "- ❌ `src/a.ts:1` problema de la línea confirmada",
        "- ❌ `src/a.ts:2` problema de una línea sin tocar",
        "- ❌ `src/a.ts:3` problema de la línea sin confirmar",
    ]
    _prepare_review(monkeypatch, tmp_path, repo, findings=findings)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 1
    assert "src/a.ts:1" in out
    assert "src/a.ts:3" in out
    assert "src/a.ts:2" not in out


def test_base_works_in_clean_checkout_and_detached_head(monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path, "detached-repo")
    (repo / "src").mkdir()
    (repo / "src" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _commit_all(repo, "base")
    _git(repo, "checkout", "-qb", "feature")
    (repo / "src" / "a.ts").write_text("export const a = 2;\n", encoding="utf-8")
    _commit_all(repo, "feature change")
    _git(repo, "checkout", "--detach", "HEAD")
    monkeypatch.chdir(repo)
    assert novus_cli._repo() is None
    _prepare_review(monkeypatch, tmp_path, repo, findings=[
        "- ❌ `src/a.ts:1` problema confirmado en CI"])
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 1
    assert "detached-repo" in out
    assert "src/a.ts:1" in out
    assert "Traceback" not in out


def test_base_rejects_staged_combination_bad_ref_and_missing_merge_base(
        monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _commit_all(repo, "base")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home" / ".novus-rag"))
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")

    rc = novus_cli.cmd_review(SimpleNamespace(staged=True, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 2
    assert "--base no se puede combinar con --staged" in out
    assert "Traceback" not in out

    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="no-existe"))
    out = capsys.readouterr().out
    assert rc == 2
    assert "No se pudo calcular el merge-base con `no-existe`" in out
    assert "git fetch" in out and "fetch-depth: 0" in out
    assert "Traceback" not in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="no-existe"))
    out = capsys.readouterr().out
    assert rc == 2
    assert "Could not compute the merge-base with `no-existe`" in out
    assert "git fetch" in out and "fetch-depth: 0" in out

    # A history with no common ancestor (as in a shallow/unrelated clone).
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")
    _git(repo, "checkout", "--orphan", "unrelated")
    (repo / "other.ts").write_text("export const other = 1;\n", encoding="utf-8")
    _commit_all(repo, "unrelated root")
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 2
    assert "merge-base" in out and "git fetch" in out and "fetch-depth: 0" in out
    assert "Traceback" not in out


def test_route_consumer_findings_use_base_old_text_and_deleted_absent_from_new(
        monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "src").mkdir()
    legacy_base = "export const legacy = \"GET /legacy\";\n"
    controller_base = "export const routes = [\"GET /orders/:id\"];\n"
    (repo / "src" / "legacy.ts").write_text(legacy_base, encoding="utf-8")
    (repo / "src" / "orders.controller.ts").write_text(controller_base, encoding="utf-8")
    _commit_all(repo, "base")
    _git(repo, "checkout", "-qb", "feature")
    controller_new = "export const routes = [];\n"
    (repo / "src" / "orders.controller.ts").write_text(controller_new, encoding="utf-8")
    _commit_all(repo, "remove route")
    (repo / "src" / "legacy.ts").unlink()
    finding = ("- ⚠️ `src/legacy.ts`: la ruta `GET /legacy` ya no existe y la llaman desde "
               "otros repos: `shop-web` → `src/api.ts:12` (llama directo a `GET /legacy`) "
               "— actualízalos o conserva la ruta.")
    seen = _prepare_review(monkeypatch, tmp_path, repo, route_findings=[finding])
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 0
    assert len(seen["route"]) == 1
    project, old, new = seen["route"][0]
    assert project == repo.name
    assert old["src/legacy.ts"] == legacy_base
    assert "src/legacy.ts" not in new
    assert old["src/orders.controller.ts"] == controller_base
    assert new["src/orders.controller.ts"] == controller_new
    assert finding in out

    # The same finding is fully translated into English.
    seen = _prepare_review(monkeypatch, tmp_path, repo, lang="en", route_findings=[finding])
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base="main"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "the route `GET /legacy` no longer exists and is called from other repos" in out
    assert "calls directly `GET /legacy`" in out
    assert "update them or keep the route." in out
    assert "la ruta" not in out and "actualízalos" not in out


def test_staged_route_findings_compare_against_head(monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "src").mkdir()
    old_text = "export const routes = [\"POST /orders\", \"GET /orders\"];\n"
    new_text = "export const routes = [\"GET /orders\"];\n"
    (repo / "src" / "orders.controller.ts").write_text(old_text, encoding="utf-8")
    _commit_all(repo, "base")
    (repo / "src" / "orders.controller.ts").write_text(new_text, encoding="utf-8")
    _git(repo, "add", "src/orders.controller.ts")
    seen = _prepare_review(monkeypatch, tmp_path, repo)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=True, paths=[], base=None))
    capsys.readouterr()
    assert rc == 0
    assert len(seen["route"]) == 1
    _project, old, new = seen["route"][0]
    assert old["src/orders.controller.ts"] == old_text
    assert new["src/orders.controller.ts"] == new_text


def test_review_tolerates_missing_route_consumer_function(monkeypatch, tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _commit_all(repo, "base")
    (repo / "a.ts").write_text("export const a = 2;\n", encoding="utf-8")
    _prepare_review(monkeypatch, tmp_path, repo, findings=[])
    import novus_mcp
    monkeypatch.delattr(novus_mcp, "route_consumer_findings", raising=False)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "revisión de repo" in out
    assert "✅ OK" in out


def test_route_consumer_finding_english_format_covers_all_how_forms():
    line = (
        "- ⚠️ `src/orders.controller.ts`: la ruta `DELETE /orders/:id` ya no existe y la "
        "llaman desde otros repos: `shop-web` → `src/api/orders.ts:12 (OrdersApi)` "
        "(llama directo a `DELETE /orders/:id`); `admin` → `gateway/src/routes.ts:5 (gw)` "
        "(gateway: expone `DELETE /public/orders/:id` → `DELETE /orders/:id`); "
        "`mobile` → `src/client.ts:7 (get)` (llama `DELETE /orders/:id` vía `gateway` "
        "(verbo de la llamada sin confirmar)) (+3 más) — actualízalos o conserva la ruta.")
    out = i18n.traducir(line, "en")
    assert "the route `DELETE /orders/:id` no longer exists and is called from other repos" in out
    assert "calls directly `DELETE /orders/:id`" in out
    assert "gateway: exposes `DELETE /public/orders/:id` → `DELETE /orders/:id`" in out
    assert "calls `DELETE /orders/:id` via `gateway`" in out
    assert "(call verb not confirmed)" in out
    assert "(+3 more)" in out
    assert "update them or keep the route." in out
    for spanish in ("la ruta", "ya no existe", "actualízalos", "vía", "verbo de la llamada",
                    "llama "):
        assert spanish not in out
