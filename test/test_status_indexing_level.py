"""P7 — estado de indexación por pilar y sync progresivo.

Cubre: el fichero de estado (~/.novus-rag/state/<proyecto>-<rama>.json) que
`novus-rag status` lee, el nivel por pilar que imprime, y el contrato de
`cmd_sync` progresivo (no borra hashes salvo --force; lanza el indexador con
--progressive; --wait bloquea; la purga solo cuando todo terminó).
"""
import os

import pytest

import novus_cli
import novus_config as _cfg_mod
from index_project import index_state_path, read_index_state, write_index_state


@pytest.fixture(autouse=True)
def estado_aislado(tmp_path, monkeypatch):
    """P7 — el estado se escribe en un USER_DIR temporal, nunca en el real."""
    fake = str(tmp_path / ".novus-rag")
    monkeypatch.setattr(_cfg_mod, "USER_DIR", fake)
    return fake


# ── helpers de estado ────────────────────────────────────────────────────────

def test_index_state_path_sanitize_branch():
    ruta = index_state_path("mi-proyecto", "feat/x-y")
    assert "feat__x-y" in os.path.basename(ruta)
    assert ruta.startswith(_cfg_mod.USER_DIR)


def test_read_state_inexistent_devuelve_vacio(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert read_index_state("no-existe", "main") == {}


def test_write_read_roundtrip_con_pilares(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_index_state("p", "main", phase="background",
                      pillars={"structural": {"status": "done"},
                               "summaries": {"done": 3, "total": 10,
                                             "status": "running"}},
                      pid=123, commit_sha="abc123")
    estado = read_index_state("p", "main")
    assert estado["project"] == "p"
    assert estado["branch"] == "main"
    assert estado["phase"] == "background"
    assert estado["pid"] == 123
    assert estado["commit_sha"] == "abc123"
    assert estado["pillars"]["structural"]["status"] == "done"
    assert estado["pillars"]["summaries"]["done"] == 3
    assert estado["pillars"]["summaries"]["total"] == 10
    assert estado["pillars"]["summaries"]["status"] == "running"
    assert estado["pillars"]["structural"]["at"]  # sello temporal por pilar


def test_write_mergea_pilares_sin_perder_los_anteriores(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_index_state("p", "main", phase="background",
                      pillars={"structural": {"status": "done"}})
    # Segunda escritura: solo un pilar; los demás deben sobrevivir.
    write_index_state("p", "main", phase="llm-continuation",
                      pillars={"graph": {"status": "running"}})
    estado = read_index_state("p", "main")
    assert estado["pillars"]["structural"]["status"] == "done"
    assert estado["pillars"]["graph"]["status"] == "running"


# ── cmd_status: nivel de indexación ─────────────────────────────────────────

def _estado_base():
    return {"project": "p", "branch": "b", "phase": "background",
            "pid": 999999,  # pid casi seguro inexistente
            "updated_at": "2026-12-01T01:00:00",
            "pillars": {"structural": {"status": "done"},
                        "summaries": {"done": 7, "total": 20,
                                      "status": "partial"},
                        "graph": {"status": "running"},
                        "conventions": {"status": "pending"}}}


def test_status_muestra_nivel_por_pilar(capsys, monkeypatch):
    write_index_state("p", "b", phase="background",
                      pillars=_estado_base()["pillars"], pid=999999)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "b")
    monkeypatch.setattr(novus_cli, "_continuation_viva", lambda p, r: False)
    rc = novus_cli.cmd_status(type("A", (), {"proyecto": "p"}))
    salida = capsys.readouterr().out
    assert rc == 0
    assert "[Index level] p | branch b" in salida
    assert "Structural" in salida and "done" in salida
    assert "Summaries: 7/20" in salida
    # pid 999999 no vive y no hay continuación real: debe avisar de reanudar.
    assert "Resume" in salida or "resume" in salida or "STOPPED" in salida


def test_status_sin_estado_no_explota(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")
    rc = novus_cli.cmd_status(type("A", (), {"proyecto": "sin-estado"}))
    salida = capsys.readouterr().out
    assert rc == 0
    assert "No progressive sync state" in salida


# ── cmd_sync progresivo: contrato ────────────────────────────────────────────

@pytest.fixture
def sync_aislado(monkeypatch, tmp_path):
    """cmd_sync sin efectos reales: sin clean/graph/pack/indexer/hooks reales."""
    llamadas = {"limpio": 0, "indexer": [], "purgas": 0, "pack": []}
    monkeypatch.setattr(novus_cli, "cmd_clean", lambda: None)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: None)
    monkeypatch.setattr(novus_cli.pack, "empaquetar",
                        lambda _d: llamadas["pack"].append(_d) or 0)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_limpiar_hashes",
                        lambda p, r: llamadas.__setitem__("limpio", llamadas["limpio"] + 1))
    monkeypatch.setattr(novus_cli, "_indexer",
                        lambda *args: llamadas["indexer"].append(list(args)) or 0)
    monkeypatch.setattr(novus_cli, "_continuation_viva", lambda p, r: False)
    return llamadas


def test_sync_conserva_hashes_sin_force(sync_aislado, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": False, "wait": False})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert sync_aislado["limpio"] == 0           # no borra hashes: reanudable
    assert sync_aislado["indexer"] == [["p", "--progressive"]]
    assert "you can start working now" in capsys.readouterr().out


def test_sync_force_borra_hashes(sync_aislado, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": True, "wait": False})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert sync_aislado["limpio"] == 1


def test_sync_wait_bloquea_y_purga(sync_aislado, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": False, "wait": True})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert sync_aislado["indexer"] == [["p", "--progressive", "--wait"]]
    salida = capsys.readouterr().out
    assert "you can start working now" not in salida
    assert "Purge" in salida


def test_sync_indexer_fallo_devuelve_1(sync_aislado, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    monkeypatch.setattr(novus_cli, "_indexer", lambda *a: 2)
    args = type("A", (), {"proyecto": "p", "force": False, "wait": False})
    assert novus_cli.cmd_sync(args) == 1
