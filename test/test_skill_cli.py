"""`novus-rag skill install --to <destino>` — parser and handler.

The handler depends on novus_skill / novus_setup, so every test doubles them through
`sys.modules`: no real skill tree, no real HOME, no preferences written anywhere.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

import novus_cli


class _Cfg:
    """Only what the handler may ask the config: the language, never a HOME read."""

    def __init__(self, lang: str = "en") -> None:
        self.lang = lang

    def output_language(self) -> str:
        return self.lang


@pytest.fixture
def mensajes(monkeypatch):
    """Everything the CLI prints, as (text, file) pairs — i18n never runs."""
    salidas: list[tuple[str, object]] = []

    def _print(msg="", *args, **kwargs):
        salidas.append((str(msg), kwargs.get("file")))

    monkeypatch.setattr(novus_cli, "print", _print)
    monkeypatch.setattr(novus_cli, "cfg", _Cfg("en"))
    return salidas


def _texto(salidas) -> str:
    return "\n".join(m for m, _ in salidas)


def _dobles(monkeypatch, *, raiz="/opt/skills", resultado=None, falla_raiz=None, falla_install=None):
    """novus_skill + novus_setup doubles in sys.modules. Returns the recorded calls."""
    llamadas: dict = {"source": None, "destination": None}

    skill = types.ModuleType("novus_skill")

    def skill_root():
        if falla_raiz is not None:
            raise falla_raiz
        return raiz

    skill.skill_root = skill_root

    setup = types.ModuleType("novus_setup")

    def install_skill(destination, source):
        llamadas["destination"] = destination
        llamadas["source"] = source
        if falla_install is not None:
            raise falla_install
        if resultado is None:
            return {"status": "installed", "path": str(destination), "version": "1.2.3", "reason": ""}
        return resultado

    setup.install_skill = install_skill
    monkeypatch.setitem(sys.modules, "novus_skill", skill)
    monkeypatch.setitem(sys.modules, "novus_setup", setup)
    return llamadas


# --------------------------------------------------------------- parser


def test_parser_install_sin_to_falla(mensajes):
    with pytest.raises(SystemExit) as exc:
        novus_cli.main(["skill", "install"])
    assert exc.value.code == 2


def test_parser_install_sin_force(mensajes):
    with pytest.raises(SystemExit) as exc:
        novus_cli.main(["skill", "install", "--to", "/destino", "--force"])
    assert exc.value.code == 2


def test_parser_instala_en_el_destino_exacto(monkeypatch, mensajes):
    llamadas = _dobles(monkeypatch)
    rc = novus_cli.main(["skill", "install", "--to", "/destino/exacto"])
    assert rc == 0                       # main turns the dict into an exit code
    assert llamadas["destination"] == Path("/destino/exacto")   # exact, no subdirectory
    assert llamadas["source"] == "/opt/skills"
    assert "Skill installed at /destino/exacto" in _texto(mensajes)


def test_parser_to_vacio_es_error_sin_instalar(monkeypatch, mensajes):
    llamadas = _dobles(monkeypatch)
    assert novus_cli.main(["skill", "install", "--to", "   "]) == 2
    assert llamadas["destination"] is None    # nothing was written
    assert "Missing destination" in _texto(mensajes)


def test_parser_conserva_los_espacios_del_destino(monkeypatch, mensajes):
    """Leading/trailing spaces are part of the real path: only emptiness is checked."""
    llamadas = _dobles(monkeypatch)
    destino = " /destino/ con espacios "
    assert novus_cli.main(["skill", "install", "--to", destino]) == 0
    assert llamadas["destination"] == Path(destino)   # original value kept in Path


# -------------------------------------------------------------- handler


def test_handler_devuelve_el_dict_completo(monkeypatch, mensajes):
    _dobles(monkeypatch)
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res == {"status": "installed", "path": "/destino/exacto", "version": "1.2.3", "reason": ""}


def test_handler_unchanged_tambien_es_exito(monkeypatch, mensajes):
    _dobles(monkeypatch, resultado={"status": "unchanged", "path": "/destino/exacto",
                                    "version": "1.2.3", "reason": "already there"})
    assert novus_cli.main(["skill", "install", "--to", "/destino/exacto"]) == 0
    assert "already installed" in _texto(mensajes)


def test_handler_custom_no_sobrescribe(monkeypatch, mensajes):
    _dobles(monkeypatch, resultado={"status": "custom", "path": "/destino/exacto",
                                    "version": None, "reason": "user files"})
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res["status"] == "custom"
    assert novus_cli.main(["skill", "install", "--to", "/destino/exacto"]) == 2
    assert "nothing overwritten" in _texto(mensajes)


def test_handler_outdated_no_se_convierte_en_unavailable(monkeypatch, mensajes):
    """A new installer status must survive as-is: `outdated` is not `unavailable`."""
    _dobles(monkeypatch, resultado={"status": "outdated", "path": "/destino/exacto",
                                    "version": "1.0.0", "reason": "falta el marcador de versión"})
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res == {"status": "outdated", "path": "/destino/exacto",
                   "version": "1.0.0", "reason": "falta el marcador de versión"}


def test_handler_outdated_avisa_en_stderr_y_sale_con_dos(monkeypatch, mensajes):
    """It did not install: exit code 2, and the notice goes to stderr."""
    _dobles(monkeypatch, resultado={"status": "outdated", "path": "/destino/exacto",
                                    "version": "1.0.0", "reason": "falta el marcador de versión"})
    assert novus_cli.main(["skill", "install", "--to", "/destino/exacto"]) == 2
    errores = [m for m, f in mensajes if f is sys.stderr]
    aviso = "\n".join(errores)
    assert "/destino/exacto" in aviso
    assert "outdated" in aviso
    assert "intact" in aviso                      # la copia antigua y su respaldo siguen ahí
    assert "backup" in aviso
    assert "novus-rag skill install --to <new-folder>" in aviso
    assert "novus_rag_contract()" in aviso


def test_handler_outdated_mensaje_en_espanol(monkeypatch, mensajes):
    _dobles(monkeypatch, resultado={"status": "outdated", "path": "/destino/exacto",
                                    "version": "1.0.0", "reason": "falta el marcador de versión"})
    monkeypatch.setattr(novus_cli, "cfg", _Cfg("es"))
    novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    errores = "\n".join(m for m, f in mensajes if f is sys.stderr)
    assert "desactualizado" in errores
    assert "copia antigua quedó intacta" in errores
    assert "respaldo, conservado" in errores
    assert "novus-rag skill install --to <carpeta-nueva>" in errores
    assert "novus_rag_contract() sigue disponible" in errores


def test_handler_outdated_ingles_no_interpola_el_motivo(monkeypatch, mensajes):
    """`reason` is installer text (Spanish-only): it must not leak into the English message."""
    motivo_es = "falta el marcador de versión"
    _dobles(monkeypatch, resultado={"status": "outdated", "path": "/destino/exacto",
                                    "version": "1.0.0", "reason": motivo_es})
    novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert motivo_es not in _texto(mensajes)
    assert "Export the new version" in _texto(mensajes)


def test_handler_modulo_aun_no_disponible(monkeypatch, mensajes):
    monkeypatch.setitem(sys.modules, "novus_skill", None)   # import of novus_skill halted
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res["status"] == "unavailable"
    assert res["reason"]
    assert "Skill unavailable" in _texto(mensajes)


def test_handler_sin_raiz_es_missing(monkeypatch, mensajes):
    _dobles(monkeypatch, raiz="")
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res["status"] == "missing"
    assert res["reason"] == "skill_root()"


def test_handler_sin_acceso_no_saca_traceback(monkeypatch, mensajes):
    _dobles(monkeypatch, falla_install=PermissionError("permission denied"))
    res = novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert res["status"] == "unavailable"
    assert "permission denied" in res["reason"]
    assert "Could not install into /destino/exacto" in _texto(mensajes)


def test_handler_mensajes_en_espanol(monkeypatch, mensajes):
    _dobles(monkeypatch)
    monkeypatch.setattr(novus_cli, "cfg", _Cfg("es"))
    novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert "Skill instalado en /destino/exacto" in _texto(mensajes)
    monkeypatch.setattr(novus_cli, "cfg", _Cfg("en"))
    novus_cli.cmd_skill_install(types.SimpleNamespace(to="/destino/exacto"))
    assert "Skill installed at /destino/exacto" in _texto(mensajes)


def test_otros_comandos_siguen_devolviendo_int(monkeypatch, mensajes):
    class _CfgMcp(_Cfg):
        def python_exe(self):
            return sys.executable

    monkeypatch.setattr(novus_cli, "cfg", _CfgMcp("en"))
    assert novus_cli.main(["mcp-config", "codex"]) == 0
