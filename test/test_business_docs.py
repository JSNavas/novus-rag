"""Pilar 6: las reglas de negocio salen de docs/ (solo esa carpeta) y solo de los docs que lo parecen."""
import os

import index_project as ip


def _w(base, rel, texto):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(texto)


REGLAS = ("# Refunds\n## Rules\nA refund must be approved by a manager. Only if the order is paid.\n"
          "The limit is 30 days. Refunds over the limit are not allowed. This policy must be followed.\n")


def test_elige_por_nombre_y_por_contenido(tmp_path):
    _w(tmp_path, "docs/business-rules.md", "# Pedidos\n## Envío\nTexto corto.\n")
    _w(tmp_path, "docs/refunds.md", REGLAS)
    _w(tmp_path, "docs/architecture.md", "# Arch\n## Layers\nControllers call services.\n")
    _w(tmp_path, "docs/README.md", REGLAS)
    _w(tmp_path, "doc/requirements.md", REGLAS)               # doc/ no cuenta
    _w(tmp_path, "notes/prd.md", REGLAS)                      # fuera de docs/
    assert ip.business_logic_files(str(tmp_path)) == ["docs/business-rules.md", "docs/refunds.md"]


def test_sin_docs_se_salta(tmp_path):
    assert ip.business_logic_files(str(tmp_path)) == []
    _w(tmp_path, "docs/setup.md", "# Setup\n## Run\nnpm start\n")
    assert ip.business_logic_files(str(tmp_path)) == []


def test_b_logic_en_la_raiz_sigue_valiendo(tmp_path):
    _w(tmp_path, "B-LOGIC.md", REGLAS)
    assert ip.business_logic_files(str(tmp_path)) == ["B-LOGIC.md"]
