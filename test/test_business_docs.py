"""Pillar 6: business rules come from docs/ (that folder only) and only from the docs that look like it."""
import os

import index_project as ip


def _w(base, rel, text):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)


RULES = ("# Refunds\n## Rules\nA refund must be approved by a manager. Only if the order is paid.\n"
         "The limit is 30 days. Refunds over the limit are not allowed. This policy must be followed.\n")


def test_picks_by_name_and_by_content(tmp_path):
    _w(tmp_path, "docs/business-rules.md", "# Pedidos\n## Envío\nTexto corto.\n")
    _w(tmp_path, "docs/refunds.md", RULES)
    _w(tmp_path, "docs/architecture.md", "# Arch\n## Layers\nControllers call services.\n")
    _w(tmp_path, "docs/README.md", RULES)
    _w(tmp_path, "doc/requirements.md", RULES)                # doc/ does not count
    _w(tmp_path, "notes/prd.md", RULES)                       # outside docs/
    assert ip.business_logic_files(str(tmp_path)) == ["docs/business-rules.md", "docs/refunds.md"]


def test_without_docs_it_is_skipped(tmp_path):
    assert ip.business_logic_files(str(tmp_path)) == []
    _w(tmp_path, "docs/setup.md", "# Setup\n## Run\nnpm start\n")
    assert ip.business_logic_files(str(tmp_path)) == []


def test_b_logic_at_the_root_still_counts(tmp_path):
    _w(tmp_path, "B-LOGIC.md", RULES)
    assert ip.business_logic_files(str(tmp_path)) == ["B-LOGIC.md"]
