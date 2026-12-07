"""FQ.4 — exactamente UN estado por cuerpo (sin contradicciones entrega/omisión).

Escritos ANTES del cambio de producto: con el código congelado fallan. La
contradicción de Q1-3 es un mismo `cmd_task @ novus_cli.py:956` entregado como
cuerpo literal y, a la vez, listado en «1 cuerpos omitidos por presupuesto»
con un `Lanzar: ... body of cmd_task`. La deduplicación tiene que ser por
(símbolo, ruta:línea) contra los cuerpos literales REALES: un homónimo en otra
ruta no puede silenciar el estado del cuerpo verdadero.

Sin LLM, sin índice y sin escrituras: sólo funciones puras y el texto de la
respuesta congelada en bench/reproductions/q1-2026-12-07.
"""
import re

import novus_mcp as M

# Public, self-contained excerpt of the frozen Q1-3 answer. The full capture
# lives in the private bench/reproductions tree; the public suite must not
# depend on it (the export excludes bench/).
FROZEN_Q1_TEXT = """⚠️ `cmd_task` NO estaba en el contexto recuperado de esta query: se trajo del índice por nombre exacto.
_cuerpo no incluido — pedir con search_novus_knowledge("body of cmd_task", type_filter="code")_

_**1 cuerpos omitidos por presupuesto** (están indexados y su path:line es real — pedirlos con search_novus_knowledge("body of <símbolo>", type_filter="code"):_
  `cmd_task` @ `novus_cli.py:956`

### 📎 CUERPOS LITERALES (literal del índice)
_Byte a byte como están en el fichero._

`cmd_task` @ `novus_cli.py:956`
```python
def cmd_task(a) -> int:
    return _print_markdown(salida)
```
      cmd_task(a) -> int
"""

INCLUIDOS = ("incluido", "recuperado por nombre exacto")


def _unit(symbol: str, path: str, line: str, body: str, by_name: bool = False) -> str:
    """Unidad literal tal como la renderiza `search_novus_knowledge`."""
    head = (f"`{path}:{line}` ← traído por nombre exacto" if by_name
            else f"`{symbol}` @ `{path}:{line}`")
    return f"{head}\n```\n{body}\n```"


def _answer_with_delivered_and_omitted() -> str:
    """Q1-3 en miniatura: mismo (símbolo,ruta:línea) entregado y omitido."""
    return (
        "### 📦 SNIPPETS\n\n"
        '_cuerpo no incluido — pedir con search_novus_knowledge("body of cmd_task", type_filter="code")_\n'
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of cmd_task", '
        'type_filter="code")]\n'
        "_**1 cuerpos omitidos por presupuesto** — no cabe entero en la respuesta.\n"
        '  `cmd_task` @ `novus_cli.py:956` — search_novus_knowledge("body of cmd_task", '
        'type_filter="code")\n'
        "\n### 📎 CUERPOS LITERALES (literal del índice)\n"
        + _unit("cmd_task", "novus_cli.py", "956",
                "def cmd_task(a) -> int:\n    return 0")
    )


# --------------------------------------------------------------------------- 1

def test_literal_body_and_omission_of_the_same_key_is_only_incluido():
    text = _answer_with_delivered_and_omitted()

    states = M._body_status_states(text)

    assert states == {("cmd_task", "novus_cli.py", "956"): "incluido"}

    out = M._reconcile_body_status(text)

    assert "omitidos" not in out
    assert "CUERPO NO INDEXADO" not in out
    assert "body of cmd_task" not in out
    assert not re.search(r"Lanzar:[^\n]*body of cmd_task", out)
    assert out.count("[CUERPO LITERAL → novus_cli.py:956") == 1
    assert "def cmd_task(a) -> int:" in out  # el cuerpo literal no se toca


# --------------------------------------------------------------------------- 2

def test_signature_without_code_chunk_is_recortado_with_a_runnable_query():
    text = (
        "### 📦 SNIPPETS\n\n"
        "`novus_cli.py:956` `cmd_task(a) -> int` [CUERPO NO INDEXADO]\n"
        "\n### FIRMAS INDEXADAS\n  novus_cli.py\n      cmd_task(a) -> int\n"
    )
    recortados = {"cmd_task": ("novus_cli.py", "956")}

    states = M._body_status_states(text, recortados=recortados)

    assert states == {("cmd_task", "novus_cli.py", "956"): "recortado"}

    out = M._reconcile_body_status(text, recortados=recortados)

    assert M.query_body_status("cmd_task") in out
    assert "```" not in out  # no se inventa un cuerpo
    assert M._body_status_states(out, recortados=recortados)[
        ("cmd_task", "novus_cli.py", "956")] == "recortado"


# --------------------------------------------------------------------------- 3

def test_symbol_with_no_recovery_is_ausente_with_a_runnable_query():
    text = "### 📦 SNIPPETS\n\n`ghost_fn` [CUERPO NO INDEXADO]\n"
    ausentes = {"ghost_fn": ("", "")}

    states = M._body_status_states(text, ausentes=ausentes)

    assert states == {("ghost_fn", "", ""): "ausente"}

    out = M._reconcile_body_status(text, ausentes=ausentes)

    assert M.query_body_status("ghost_fn") in out
    assert M._body_status_states(out, ausentes=ausentes)[
        ("ghost_fn", "", "")] == "ausente"


# --------------------------------------------------------------------------- 4

def test_homonym_in_another_path_does_not_silence_the_real_body():
    text = (
        "### 📦 SNIPPETS\n\n"
        '_cuerpo no incluido — pedir con search_novus_knowledge("body of cmd_task", type_filter="code")_\n'
        "_**1 cuerpos omitidos por presupuesto**\n"
        '  `cmd_task` @ `novus_cli.py:956` — search_novus_knowledge("body of cmd_task", '
        'type_filter="code")\n'
        "\n### 📎 CUERPOS LITERALES (literal del índice)\n"
        + _unit("cmd_task", "other.py", "10",
                "def cmd_task(a) -> int:\n    return 0")
    )

    states = M._body_status_states(text)

    assert states[("cmd_task", "other.py", "10")] == "incluido"
    assert states[("cmd_task", "novus_cli.py", "956")] == "recortado"

    out = M._reconcile_body_status(text)

    # El cuerpo real sigue necesitando su query; el homónimo entregado no lo tapa.
    manifest = M._omitted_manifest_entries(out)
    assert ("cmd_task", "novus_cli.py", "956") in manifest
    assert ("cmd_task", "other.py", "10") not in manifest
    assert M.query_body_status("cmd_task") in out

    # La deduplicación es por par (símbolo,ruta:línea), jamás por nombre solo.
    assert M._dedup_omitted_by_literal(
        [("cmd_task", "novus_cli.py", "956"), ("cmd_task", "other.py", "10")],
        {"cmd_task": {"path": "other.py", "line": "10"}},
    ) == [("cmd_task", "novus_cli.py", "956")]


# --------------------------------------------------------------------------- 5

def test_single_query_pipeline_drops_omission_from_the_literal_map():
    """En `search_novus_knowledge` el cuerpo va en `_cuerpos_block`, no en
    `summary`: la deduplicación debe venir de `_lit_map`, no del texto."""
    summary = (
        '[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of cmd_task", '
        'type_filter="code")]\n'
        "_**1 cuerpos omitidos por presupuesto**\n"
        '  `cmd_task` @ `novus_cli.py:956` — search_novus_knowledge("body of cmd_task", '
        'type_filter="code")\n'
    )
    incluidos = {"cmd_task": {
        "path": "novus_cli.py", "line": "956",
        "text": "def cmd_task(a) -> int:\n    return 0",
    }}
    omitidos = [M._OmittedBody("cmd_task", "novus_cli.py", "956",
                               requested="cmd_task")]

    assert M._dedup_omitted_by_literal(omitidos, incluidos) == []

    states = M._body_status_states(summary, incluidos=incluidos)
    assert states == {("cmd_task", "novus_cli.py", "956"): "incluido"}

    out = M._reconcile_body_status(summary, incluidos=incluidos)

    assert "omitidos" not in out
    assert "body of cmd_task" not in out
    assert "[CUERPO LITERAL → novus_cli.py:956" in out


# --------------------------------------------------------------------------- 6

def test_frozen_q1_answer_has_one_state_for_cmd_task():
    text = FROZEN_Q1_TEXT

    states = M._body_status_states(text)

    assert states[("cmd_task", "novus_cli.py", "956")] in INCLUIDOS

    out = M._reconcile_body_status(text)

    assert "def cmd_task(a) -> int:" in out
    assert "body of cmd_task" not in out
    assert not re.search(
        r"cuerpos omitidos[^\n]*\n\s*`cmd_task` @ `novus_cli\.py:956`", out)
