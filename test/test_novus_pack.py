"""Qué entra al pack por stack (antes `mix` en el shell). Igualdad verificada con `mix` en 56 repos."""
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
    inc, et = pk.includes(r, log=lambda *a: None)
    assert "NestJS" in et and inc[:2] == ["src/**/*", "package.json"]


def test_laravel_y_dependencia_vendida(tmp_path):
    files = {"composer.json": json.dumps({"repositories": [{"type": "path", "url": "./nova"}]}),
             "app/A.php": "x", "routes/web.php": "x"}
    files.update({f"nova/src/F{i}.php": "x" for i in range(6)})
    r = _mk(tmp_path, files)
    inc, et = pk.includes(r, log=lambda *a: None)
    assert "Laravel" in et and "app/**/*" in inc and not any(i.startswith("nova/") for i in inc)


def test_autodetecta_codigo_fuera_de_la_plantilla_y_salta_ocultas(tmp_path):
    files = {"package.json": json.dumps({"dependencies": {"express": "1"}}), "src/a.js": "x"}
    files.update({f"server/f{i}.js": "x" for i in range(6)})
    files.update({f".github/f{i}.js": "x" for i in range(6)})
    r = _mk(tmp_path, files)
    inc, _ = pk.includes(r, log=lambda *a: None)
    assert "server/**/*" in inc and not any(i.startswith(".github") for i in inc)


def test_ignore_por_defecto_generico_y_extra_del_usuario(monkeypatch):
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    ig = pk.ignore_list()
    assert "**/fonts/**" in ig and "node_modules/**" in ig
    monkeypatch.setenv("NOVUS_MASTER_IA_IGNORE", "a/**,b/**")
    assert pk.ignore_list() == ["a/**", "b/**"]


def test_exclusiones_por_capas_usuario_empresa_proyecto(monkeypatch, tmp_path):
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
    importlib.reload(novus_config).cargar.cache_clear()
    ig = pk.ignore_list(str(proj))
    assert {"**/mio/**", "**/empresa/**", "**/legacy/**"} <= set(ig)      # suman las tres capas
    assert "**/tests/**" not in ig and "node_modules/**" in ig          # la empresa quita uno; el resto sigue


def test_por_defecto_la_lista_del_repo(monkeypatch, tmp_path):
    import importlib
    import novus_config
    monkeypatch.delenv("NOVUS_MASTER_IA_IGNORE", raising=False)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "vacio"))
    importlib.reload(novus_config).cargar.cache_clear()
    assert pk.ignore_list(str(tmp_path)) == list(dict.fromkeys(pk.DEFAULT_IGNORE))
