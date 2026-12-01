import i18n


def test_es_no_cambia_nada():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `x`"
    assert i18n.traducir(t, "es") == t


def test_en_traduce_encabezados_y_no_el_codigo():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `crearPedido` en `src/a.ts:3`"
    out = i18n.traducir(t, "en")
    assert "Implementation plan" in out and "Main symbol to edit" in out and "`crearPedido` in `src/a.ts:3`" in out


def test_solo_traduce_la_llamada_externa(monkeypatch):
    import asyncio
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    vista = {}

    @i18n.in_language
    async def interna():
        return "## 🗺️ Plan de implementación"

    @i18n.in_language
    async def externa():
        vista["interna"] = await interna()
        return vista["interna"]

    assert asyncio.run(externa()) == "## 🗺️ Implementation plan"
    assert vista["interna"] == "## 🗺️ Plan de implementación"   # la externa la analiza en español
