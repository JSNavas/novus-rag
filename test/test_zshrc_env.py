#!/usr/bin/env python3
"""_load_env_from_zshrc(): the MCP last-resort env loader must parse the lines
like a SHELL does — a value ends at its closing quote (an inline `# comment`
after it belongs to the user, not the value). The old naive strip() left the
inner quote and the comment INSIDE the value: `60" # por intento de la cadena`
from a perfectly valid .zshrc line crashed every float(os.getenv(...)) later
(the LLM chain's NOVUS_LLM_PRIMARY_TIMEOUT) and degraded `ask` silently."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import novus_mcp


def _write_zshrc(tmp_path, monkeypatch, contenido):
    zshrc = tmp_path / ".zshrc"
    zshrc.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(zshrc) if p == "~/.zshrc" else os.path.expanduser(p))
    novus_mcp._load_env_from_zshrc()


def test_comillas_con_comentario_inline(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVUS_TEST_ZSHRC_A", raising=False)
    _write_zshrc(tmp_path, monkeypatch,
                  'export NOVUS_TEST_ZSHRC_A="60" # por intento de la cadena\n')
    assert os.environ.pop("NOVUS_TEST_ZSHRC_A") == "60"


def test_sin_comillas_el_comentario_inline_es_comentario(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVUS_TEST_ZSHRC_B", raising=False)
    _write_zshrc(tmp_path, monkeypatch,
                  "export NOVUS_TEST_ZSHRC_B=42 # segundos por intento\n")
    assert os.environ.pop("NOVUS_TEST_ZSHRC_B") == "42"


def test_valor_con_espacios_y_linea_comentada(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVUS_TEST_ZSHRC_C", raising=False)
    monkeypatch.delenv("NOVUS_TEST_ZSHRC_D", raising=False)
    _write_zshrc(tmp_path, monkeypatch,
                  'export NOVUS_TEST_ZSHRC_C="hola mundo"\n'
                  "# export NOVUS_TEST_ZSHRC_D=x\n")
    assert os.environ.pop("NOVUS_TEST_ZSHRC_C") == "hola mundo"
    assert "NOVUS_TEST_ZSHRC_D" not in os.environ   # comentada: no se aplica
