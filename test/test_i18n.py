"""Public i18n contract.

Self-contained: the sdist/public export prunes ``bench/``, so this module must
not import any helper from there. The formatted messages below are the same
ones the private clean-wheel verifier checks; they are inlined here so the
public suite keeps the substantive translation regressions.
"""
import i18n

# Exact, already-formatted CLI lines: (Spanish, English). They are the runtime
# contract that used to be enforced only by a demo-wheel source patch.
RUNTIME_ASSERTIONS = (
    ("✅ Pack nativo listo: 3 ficheros.", "✅ Native pack ready: 3 files."),
    ("                uv tool install graphifyy  (o: pipx install graphifyy; ./install.sh lo hace solo)",
     "                uv tool install graphifyy  (or: pipx install graphifyy; ./install.sh does it)"),
    ("❌ No se pudo actualizar ./.novus-rag.toml: boom",
     "❌ Could not update ./.novus-rag.toml: boom"),
    ("   (no había nada que cambiar: ya estaba en el estado pedido)",
     "   (nothing to change: already in the requested state)"),
    ("📦 pack nativo: 4 ficheros, ~1234 tokens (estimado)",
     "📦 native pack: 4 files, ~1234 tokens (estimated)"),
    ("  🚦 Milestone: completo — todo queryable.",
     "  🚦 Milestone: complete — everything queryable."),
    ("  🚦 Milestone: listo para programar — el resto continúa en segundo plano.",
     "  🚦 Milestone: ready to code — the rest continues in the background."),
    ("  🧠 Cobertura del último checkpoint: 80% (4/5 chunks vectorizados)",
     "  🧠 Last-checkpoint coverage: 80% (4/5 vectorized chunks)"),
    ("Comprobaciones de review_change y del pre-commit:",
     "review_change and pre-commit checks:"),
    ("  embeddings    gemini vía https://example (3072d)",
     "  embeddings    gemini via https://example (3072d)"),
    ("openrouter: (sin modelo)", "openrouter: (no model)"),
    ("  servidor      max_concurrent libre, cache_hit_pause_ms 0",
     "  server        max_concurrent free, cache_hit_pause_ms 0"),
    ("  pack          +2 exclusiones propias", "  pack          +2 custom exclusions"),
    ("  herramientas  graphify y git presentes", "  tools         graphify and git present"),
    ("  telemetría    activa  (3 llamadas al RAG, 4 señales de FS, ratio review/edit 1/4)",
     "  telemetry     active  (3 RAG calls, 4 FS signals, review/edit ratio 1/4)"),
    ("  telemetría    desactivada  (0 llamadas al RAG, 0 señales de FS, ratio review/edit 0/0)",
     "  telemetry     inactive  (0 RAG calls, 0 FS signals, review/edit ratio 0/0)"),
    ("  telemetría    no available (boom)", "  telemetry     unavailable (boom)"),
    ("⚠️ telemetría: no se pudo registrar staged_review: boom",
     "⚠️ telemetry: could not record staged_review: boom"),
    ('✅ Añadido "x" a [index] exclude en ./.novus-rag.toml',
     '✅ Added "x" to [index] exclude in ./.novus-rag.toml'),
    ('✅ Eliminado "x" de [index] exclude en ./.novus-rag.toml',
     '✅ Removed "x" from [index] exclude in ./.novus-rag.toml'),
    ("\n✅ READY — listo para programar | cobertura semántica: 80% (4/5 chunks)",
     "\n✅ READY — ready to code | semantic coverage: 80% (4/5 chunks)"),
    ("(cobertura semántica 80%).", "(semantic coverage 80%)."),
    ("\n⚠️ [Demo] LLM no available: se indexa sin resumenes (solo AST).",
     "\n⚠️ [Demo] LLM not available: indexing without summaries (AST only)."),
    ("⛔ LLM no available: no hay OPENCODE_API_KEY configurada.",
     "⛔ LLM not available: no OPENCODE_API_KEY configured."),
    ("   Indexado abortado para no degradar el indice.",
     "   Indexing aborted to avoid degrading the index."),
    ("   Añade una key en ~/.novus-rag/.env (OPENCODE_API_KEY=...) o usa --progressive para fase AST-only.",
     "   Add a key to ~/.novus-rag/.env (OPENCODE_API_KEY=...) or use --progressive for AST-only."),
    ("⚠️ Error listando proyectos: boom", "⚠️ Error listing projects: boom"),
    ("(no existe ~/.novus-rag/config.toml: `novus-rag init`)",
     "(missing ~/.novus-rag/config.toml: `novus-rag init`)"),
)

# Literals the code itself prints on its own, not as part of a larger phrase.
# They are translated by cli_value() at the call site. A bare word is never a
# global replacement on a formatted line (a user path may contain any of them).
RUNTIME_VALUE_ASSERTIONS = (
    ("archivos", "files"),
    ("patrones", "patterns"),
    ("no instalado", "not installed"),
    ("pendiente", "pending"),
)


def test_es_changes_nothing():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `x`"
    assert i18n.traducir(t, "es") == t


def test_en_translates_headings_and_not_code():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `crearPedido` en `src/a.ts:3`"
    out = i18n.traducir(t, "en")
    assert "Implementation plan" in out and "Main symbol to edit" in out and "`crearPedido` in `src/a.ts:3`" in out


def test_new_provenance_and_progress_messages_have_an_english_pair(monkeypatch):
    """Every FQ.3 / progress string added for this work is bilingual."""
    guia = [
        ("- **Swagger:** no se detectó `@ApiProperty`/`@ApiOperation`/`@nestjs/swagger` en ningún fichero TS/JS indexado; no añadir decoradores Swagger si el proyecto no los usa.",
         "do not add Swagger decorators"),
        ("No se localizaron tests hermanos para este fichero en el índice; créalos siguiendo la convención TESTS del proyecto.",
         "No sibling tests for this file were found in the index"),
        ("NO_DATA: no se localizaron tests para este símbolo; el índice sí registra la convención TESTS del proyecto. framework `pytest`. ficheros: `test/test_a.py`. Créalos o actualízalos junto al símbolo.",
         "Add or update them next to the symbol."),
        ("no se localizaron tests para este símbolo (el índice sí registra su convención TESTS); créalos antes de cerrar",
         "add them before closing"),
    ]
    for es, expected in guia:
        out = i18n.traducir(es, "en")
        assert expected in out, out
        assert "créalos" not in out and "fichero" not in out and "detectó" not in out, out

    import novus_config
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    cli = [
        ("  INTENT (archivos): 222/1149 — solo núcleo seleccionado; el resto se consulta por código",
         "selected core only"),
        ("  ⏳ ETA estimado: calculando… (aún sin muestras suficientes)",
         "not enough samples yet"),
    ]
    for es, expected in cli:
        out = i18n.cli(es)
        assert expected in out, out
        assert "solo núcleo" not in out and "calculando" not in out, out


def test_fq4_body_status_messages_have_an_english_pair():
    """By-name recovery pointers must not stay in Spanish for English clients."""
    for es in (
        "`novus_cli.py:956` ← traído por nombre exacto",
        "recuperado por nombre exacto",
    ):
        out = i18n.traducir(es, "en")
        assert "recovered by exact name" in out, out
        assert "traído" not in out and "recuperado" not in out, out


def test_only_the_outer_call_is_translated(monkeypatch):
    import asyncio
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    seen = {}

    @i18n.in_language
    async def inner():
        return "## 🗺️ Plan de implementación"

    @i18n.in_language
    async def outer():
        seen["inner"] = await inner()
        return seen["inner"]

    assert asyncio.run(outer()) == "## 🗺️ Implementation plan"
    assert seen["inner"] == "## 🗺️ Plan de implementación"   # the outer one analyses it in Spanish


def test_cli_demo_messages_are_english(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    assert i18n.cli("✅ Purga completada. 1 artefacto eliminado.") == "✅ Purge complete. 1 artifact removed."
    assert i18n.cli("✅ Purga completada. 2 artefactos eliminados.") == "✅ Purge complete. 2 artifacts removed."
    assert "process HOME" in i18n.cli("  HOME proceso  /tmp/demo")
    assert "Bounded response" in i18n.cli("⚠️ **Respuesta acotada**")
    assert "Full body:" in i18n.cli("· Cuerpo completo: `x`")


def test_cli_keeps_spanish_when_configured(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")
    text = "✅ Purga completada. 1 artefacto eliminado."
    assert i18n.cli(text) == text


def test_runtime_messages_translate_and_are_spanish_safe(monkeypatch):
    """The messages the old demo wheel patched are a product contract."""
    assert len(RUNTIME_ASSERTIONS) >= 27
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    for spanish, english in RUNTIME_ASSERTIONS:
        assert i18n.cli(spanish) == english
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")
    for spanish, _english in RUNTIME_ASSERTIONS:
        assert i18n.cli(spanish) == spanish


def test_standalone_values_are_translated_only_when_explicit(monkeypatch):
    """cli_value() handles the literal; cli() must not rewrite it inside data."""
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    for value, english in RUNTIME_VALUE_ASSERTIONS:
        assert i18n.cli_value(value) == english
        assert i18n.cli(f"ruta/{value}/archivo.md") == f"ruta/{value}/archivo.md"
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")
    for value, _english in RUNTIME_VALUE_ASSERTIONS:
        assert i18n.cli_value(value) == value


def test_dynamic_identifiers_keep_both_languages(monkeypatch):
    """No global word substitution may rewrite a user path, branch or model id."""
    identifiers = (
        "/tmp/libre/activa/desactivada/Añadido-Eliminado.md",
        "/tmp/archivos/patrones/no instalado/app.ts",
        "opencode-go/hy4-flash-libre",
        "rama-activa/libre/desactivada",
    )
    for lang in ("en", "es"):
        monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
        for value in identifiers:
            assert i18n.cli(value) == value


def test_formatted_cli_lines_keep_dynamic_paths_and_models(monkeypatch):
    """Real formatted lines, not isolated words: labels change, data does not."""
    path = "/tmp/archivos/patrones/libre"
    model = "opencode-go/hy4-flash-libre"
    lines = (
        f"  HOME proceso  {path}",
        f"  DB efectiva   {path}/index.lance",
        f"  modelo/dim.   {model} (768d)",
        f"✅ Añadido \"{path}/app.ts\" a [index] exclude en ./.novus-rag.toml",
        f"  Evidencia estructural: 3 archivos publicados en {path}",
        "  telemetría    activa  (1 llamadas al RAG, 2 señales de FS, ratio review/edit 1/2)",
    )
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    out = i18n.cli("\n".join(lines))
    for value in (path, model, f"{path}/app.ts"):
        assert value in out
    assert "process HOME" in out and "effective DB" in out
    assert "✅ Added" in out and "telemetry     active" in out
    assert "files published" in out
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")
    assert i18n.cli("\n".join(lines)) == "\n".join(lines)


def test_config_cli_preserves_a_user_path_with_translatable_words(tmp_path, monkeypatch, capsys):
    """Exercise the real command: a path with archivos/patrones must survive."""
    import novus_cli
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    pattern = "archivos/patrones/libre.py"
    assert novus_cli.main(["config", "--exclude", pattern]) == 0
    out = capsys.readouterr().out
    assert pattern in out
    assert "✅ Added" in out
    assert 'exclude = ["archivos/patrones/libre.py"]' in (
        tmp_path / ".novus-rag.toml").read_text(encoding="utf-8")
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "es")
    assert novus_cli.main(["config", "--remove", pattern]) == 0
    out = capsys.readouterr().out
    assert pattern in out
    assert "✅ Eliminado" in out


def test_index_runtime_preserves_dynamic_path_and_embedding_model(
    monkeypatch, tmp_path, capsys,
):
    """Exercise the real doctor/status runtime block in English and Spanish."""
    import novus_cli
    import novus_embeddings

    home = tmp_path / "archivos" / "patrones" / "libre"
    home.mkdir(parents=True)
    model = "nomic-embed-text-libre"

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home / ".novus-rag"))
    monkeypatch.setenv("NOVUS_EMBED_DIM", "768")
    monkeypatch.setattr(novus_cli.cfg, "db_path", lambda: str(home / "index.lance"))
    monkeypatch.setattr(novus_cli.cfg, "embed_model", lambda: model)

    def _unavailable(*_args, **_kwargs):
        raise ImportError("no embedding provider in this test")

    monkeypatch.setattr(novus_embeddings, "resolve", _unavailable)
    for lang in ("en", "es"):
        monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
        novus_cli._print_index_runtime()
        out = capsys.readouterr().out
        assert str(home) in out
        assert model in out
        if lang == "en":
            assert "process HOME" in out and "effective DB" in out
        else:
            assert "HOME proceso" in out and "DB efectiva" in out


def test_public_tests_are_self_contained_without_bench():
    """The sdist/public export prunes bench/: no helper may be imported from it."""
    import pathlib
    tests = pathlib.Path(i18n.__file__).resolve().parent / "test"
    own = (tests / "test_i18n.py").read_text(encoding="utf-8")
    # Split the tokens so this audit does not match its own source.
    assert "import" + "lib" not in own
    assert "spec_from_" + "file_location" not in own


def test_mcp_list_error_is_translated_by_traducir():
    assert i18n.traducir("⚠️ Error listando proyectos: boom", "en") == \
        "⚠️ Error listing projects: boom"
    assert i18n.traducir("⚠️ Error listando proyectos: boom", "es") == \
        "⚠️ Error listando proyectos: boom"


# _refuse_stale_answer: faithful inputs of the real MCP helper. The SHA
# prefixes, stale/unchecked path lists and truncation counts are exactly what
# _validate_answer_files hands over, so ES/EN is reproduced without a real
# LanceDB index, a reindex, or touching the account home.
def _refusal_samples():
    import novus_mcp
    shas = ("abcdef1234567890", "1234abcd5678ef90")
    return {
        "branch": (
            novus_mcp._refuse_stale_answer([], ["src/unchecked.py"], "q", shas),
            ("⛔", "❔", "abcdef12 → 1234abcd", "src/unchecked.py"),
        ),
        "files": (
            novus_mcp._refuse_stale_answer(
                [f"src/stale{i}.py" for i in range(45)],
                [f"docs/unchecked{i}.md" for i in range(25)], "q"),
            ("⛔", "🔴", "❔", "src/stale0.py", "src/stale39.py",
             "docs/unchecked0.md", "docs/unchecked19.md"),
        ),
    }


def test_refuse_stale_answer_en_has_no_spanish_left():
    """The header alone used to be translated; explanation and steps stayed ES."""
    leaks = (
        "La rama se movió", "Un merge, un pull", "Estos ficheros cambiaron",
        "No se pudo verificar", "Qué hacer", "Si solo cambiaron",
        "Solo si hubo", "O acotar", "NO es permiso", "fichero(s)", "más",
    )
    for label, (spanish, _kept) in _refusal_samples().items():
        out = i18n.traducir(spanish, "en")
        assert "⛔ NOVUS RAG cannot answer from this index." in out, (label, out)
        assert "What to do, in this order:" in out, (label, out)
        assert "`novus-rag update`" in out and "`novus-rag sync`" in out
        for leak in leaks:
            assert leak not in out, (label, leak, out)


def test_refuse_stale_answer_es_and_en_preserve_markers_shas_and_paths():
    """Markers, 8-char SHAs and file paths are data, never translation targets."""
    for label, (spanish, kept) in _refusal_samples().items():
        assert i18n.traducir(spanish, "es") == spanish, label
        for lang in ("es", "en"):
            out = i18n.traducir(spanish, lang)
            for token in kept:
                assert token in out, (label, lang, token, out)


def test_refuse_stale_answer_truncation_counts_keep_the_number():
    spanish = _refusal_samples()["files"][0]
    assert "… y 5 más" in spanish
    out = i18n.traducir(spanish, "en")
    assert "… and 5 more" in out
    assert "… and 5 more (narrow the query)" in out


def test_refuse_stale_answer_through_in_language(monkeypatch):
    """The real localization decorator applies the same table to the rejection."""
    import asyncio

    import novus_mcp

    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")

    @i18n.in_language
    async def answer():
        return novus_mcp._refuse_stale_answer(
            [], ["src/x.py"], "q", ("aaaabbbbcccc", "ddddeeeeffff"))

    out = asyncio.run(answer())
    assert "cannot answer from this index" in out
    assert "What to do, in this order:" in out
    assert "Qué hacer" not in out
