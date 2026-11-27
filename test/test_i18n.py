import i18n


def test_es_no_cambia_nada():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `x`"
    assert i18n.traducir(t, "es") == t


def test_en_traduce_encabezados_y_no_el_codigo():
    t = "## 🗺️ Plan de implementación\n**2. Símbolo principal a editar:** `crearPedido` en `src/a.ts:3`"
    out = i18n.traducir(t, "en")
    assert "Implementation plan" in out and "Main symbol to edit" in out and "`crearPedido` en `src/a.ts:3`" in out
