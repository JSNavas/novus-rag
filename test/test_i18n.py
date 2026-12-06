import i18n


def test_es_changes_nothing():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `x`"
    assert i18n.traducir(t, "es") == t


def test_en_translates_headings_and_not_code():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `crearPedido` en `src/a.ts:3`"
    out = i18n.traducir(t, "en")
    assert "Implementation plan" in out and "Main symbol to edit" in out and "`crearPedido` in `src/a.ts:3`" in out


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
