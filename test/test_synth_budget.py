import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repository root: tests live in test/
"""The budget of synthesized responses (D2 and D3).

D2: with 2,289 chunks and a fresh index, `search_novus_knowledge` returned
`NO_DATA` because the summarizer spent its tokens on thinking (finish=length,
max_tokens=12000) and the section was left empty. There were chunks: the
fallback is a deterministic extractive summary, not an apology.

D3: `analyze_feature` returned 49 KB against a 40 KB cap because the notice was
added AFTER serialization; the client truncated `### 📎 CUERPOS LITERALES` in
the middle. The budget is applied beforehand and literal bodies are included
or omitted WHOLE.
"""
import asyncio

import llm as _llm
import novus_config
import novus_mcp as M

_CTX = """---
--- [CODE] PROYECTO: proj | ARCHIVO: a.ts ---
FILE: src/a.ts (Line 10)
export async function setReminder(id: string) {
  return repo.update(id);
}

--- [CONTRACT] PROYECTO: proj | ARCHIVO: b.ts ---
CONTRACT: Method validateRemindAt(at: Date) -> boolean [src/b.ts]
INTENT: validar recordatorios

--- [CODE] PROYECTO: proj | ARCHIVO: c.ts ---
FILE: src/c.ts (Line 3)
function fetchNotes() { return db.notes; }

--- [CODE] PROYECTO: proj | ARCHIVO: d.ts ---
FILE: src/d.ts (Line 4)
function markSeen() { return true; }

--- [METHOD INDEX] MÉTODOS ---
setReminder, validateRemindAt, fetchNotes, markSeen
"""


def _vacia(_prompt, **_kw):
    return _llm.Completion("", "length", 12000)


# --------------------------------------------------------------------- D2

def test_empty_twice_falls_back_to_extractive_summary(monkeypatch):
    llamadas = []

    async def fake_complete(prompt, **_kw):
        llamadas.append(prompt)
        return _vacia(prompt)

    monkeypatch.setattr(M.llm, "complete", fake_complete)
    out = asyncio.run(M.summarize_with_api_async(
        "propagación de pistas nuevas", _CTX, intent="code"))

    assert "RESUMEN EXTRACTIVO" in out
    assert "NO_DATA" not in out
    assert "src/a.ts:10" in out
    assert "setReminder" in out
    # Three calls: original, larger budget and reduced context.
    assert len(llamadas) == 3
    assert "Contexto reducido a los primeros 3 chunks" in llamadas[-1]


def test_retry_result_is_reused_without_a_third_call(monkeypatch):
    """An empty first call is retried once; that text is final.

    The cut-by-budget retry used to recompute the budget from the intent's
    initial `max_tokens` and repeat the same call, spending ~40 s to get the
    same truncated text. If the empty retry already answered, it is reused.
    """
    llamadas = []
    _texto = "## SNIPPETS\n" + ("linea\n" * 40)

    async def fake_complete(prompt, **kw):
        llamadas.append(kw.get("max_tokens"))
        if len(llamadas) == 1:
            return _llm.Completion("", "length", 12000)
        return _llm.Completion(_texto, "length", 12000)

    monkeypatch.setattr(M.llm, "complete", fake_complete)
    out = asyncio.run(M.summarize_with_api_async(
        "propagación de pistas nuevas", _CTX, intent="code"))

    assert len(llamadas) == 2, llamadas
    assert _texto in out
    assert "RESPUESTA CORTADA POR PRESUPUESTO" in out


def test_large_empty_context_retries_with_reduced_context(monkeypatch):
    """>6 chunks: the full-context retry came back empty, so skip it."""
    chunks = "\n".join(
        f"--- [CODE] PROYECTO: proj | ARCHIVO: f{i}.ts ---\n"
        f"FILE: src/f{i}.ts (Line {i + 1})\nfunction f{i}() {{ return {i}; }}\n"
        for i in range(12))
    llamadas = []

    async def fake_complete(prompt, **kw):
        llamadas.append((kw.get("max_tokens"), prompt))
        if len(llamadas) == 1:
            return _llm.Completion("", "length", 8000)
        return _llm.Completion("## SNIPPETS\nok", "stop", 10)

    monkeypatch.setattr(M.llm, "complete", fake_complete)
    out = asyncio.run(M.summarize_with_api_async(
        "propagación de pistas nuevas", chunks, intent="code"))

    assert len(llamadas) == 2, llamadas
    assert "Contexto reducido a los primeros 3 chunks" in llamadas[1][1]
    assert "ok" in out


def test_no_chunks_returns_no_data(monkeypatch):
    async def fake_complete(prompt, **_kw):
        return _llm.Completion("", "length", 12000)

    monkeypatch.setattr(M.llm, "complete", fake_complete)
    out = asyncio.run(M.summarize_with_api_async("x", "", intent="code"))
    assert "NO_DATA" in out


# --------------------------------------------------------------------- D3

_CAB_CUERPOS = "### 📎 CUERPOS LITERALES"


def _seccion_grande(n: int) -> str:
    return "prosa de la sección " * (n // 20)


def _fake_search_factory():
    async def fake(q, mode, **kw):
        intent = kw.get("intent")
        marcas = "".join(
            f'[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of '
            f'sym{i}", type_filter="code")]\n' for i in range(8))
        return f"## {intent}\n\n" + _seccion_grande(9_000) + "\n" + marcas
    return fake


def _fake_rescate(project, syms, **_kw):
    return {s: {"path": f"src/{s}.ts", "line": "10",
                "text": f"// {s}\n" + "cuerpo literal\n" * 900,
                "otros": []}
            for s in syms}


def _instalar_mocks(monkeypatch):
    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _fake_search_factory())

    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_latest_branch", lambda *a, **k: _as_awaitable(None))
    monkeypatch.setattr(M, "_has_conventions", lambda *a, **k: _as_awaitable(False))
    monkeypatch.setattr(M, "_rescue_bodies", lambda *a, **k: _as_awaitable(_fake_rescate(*a, **k)))
    monkeypatch.setattr(M, "_probe_index", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_duenos_de", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_firmas_reales", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_cuerpos_de_llamadas", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_literal_bodies", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_nearest_indexed", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_index_header_stamp", lambda *a, **k: _as_awaitable({}))
    monkeypatch.setattr(M, "_kw_sin_match", lambda *a, **k: _as_awaitable(([], [])))
    monkeypatch.setattr(M, "_task_memory", lambda *a, **k: _as_awaitable(""))
    monkeypatch.setattr(M, "_engram_seeds", lambda *a, **k: _as_awaitable(([], [])))


def _as_awaitable(value):
    async def _coro():
        return value
    return _coro()


def _bloques_de_cuerpos(texto: str) -> list[str]:
    """Units `` `sym` @ `path:line` `` with their fence, already serialized."""
    if _CAB_CUERPOS not in texto:
        return []
    _sec = texto.split(_CAB_CUERPOS, 1)[1]
    import re
    # Trim the omitted-items manifest and the tool directive: they are not
    # bodies and must not take part in the fence-closing check.
    _fin_sec = len(_sec)
    for _pat in (r"(?m)^_\*\*\d+ cuerpos omitidos", r"\n---\n⛔ NOVUS"):
        _m = re.search(_pat, _sec)
        if _m:
            _fin_sec = min(_fin_sec, _m.start())
    _sec = _sec[:_fin_sec]
    _re = re.compile(r"(?m)^`([^`\n]+)` @ `([^`\n]+):(\d+)`")
    _ms = list(_re.finditer(_sec))
    _out = []
    for _i, _m in enumerate(_ms):
        _fin = _ms[_i + 1].start() if _i + 1 < len(_ms) else len(_sec)
        _out.append(_sec[_m.start():_fin])
    return _out


def test_analyze_feature_respects_the_cap_and_does_not_split_bodies(monkeypatch):
    # Output is translated per config: in CI the default is English, while the
    # headers this test checks are the index ones (Spanish).
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _instalar_mocks(monkeypatch)
    out = asyncio.run(M.analyze_feature("propagación de pistas nuevas", mode="full"))

    assert len(out) <= M._TOPE_ANALYZE, (len(out), M._TOPE_ANALYZE)
    _bloques = _bloques_de_cuerpos(out)
    assert _bloques, "la respuesta debería traer algún cuerpo o su manifiesto"
    for _b in _bloques:
        _cuerpo = _b.split("\n", 1)[1]
        assert _cuerpo.lstrip().startswith("```"), _b[:120]
        # No block may be left open: it starts and ends with its marker.
        assert "```" in _cuerpo.rstrip().rsplit("\n", 1)[-1], _b[-120:]
    # Omissions are declared with their path:line and query.
    if "cuerpos omitidos" in out:
        assert "body of" in out


def test_pure_cap_adjustment_omits_whole_bodies():
    tick = "`"
    _unidades = "\n\n".join(
        f"{tick}sym{i}{tick} @ {tick}a/b{i}.ts:{i}{tick}\n```\n"
        + ("linea\n" * 600) + "```" for i in range(5))
    _texto = ("## seccion\n\n" + "prosa " * 4000
              + "\n\n---\n\n" + _CAB_CUERPOS + " (literal del índice)\n"
              + "_intro_\n\n" + _unidades)
    _out = M._ajustar_analyze_a_tope(_texto, 20_000)
    assert len(_out) <= 20_000
    for _b in _bloques_de_cuerpos(_out):
        assert _b.rstrip().endswith("```")
