"""The file a task names must resolve the named symbol to that file, not to a homonym."""
import re

import novus_mcp as M

TASK = ("La tabla de calibración de v6 se repinta: v6Records (SampleView.vue) no lee "
        "sample_track y lineOf() cae a DEFAULT_LINE.")

VUE = "apps/web/src/views/SampleView.vue"
BACK = "apps/api/src/sample/sample-domain.service.ts"
ROWS = {
    "v6Records": [
        {"path": VUE, "branch": "main", "indexed_at": "2026-01-01",
         "text": f"FILE: {VUE} (Line 1467)\nconst v6Records = computed(() => recalculate(rows));"},
    ],
    "lineOf": [
        {"path": BACK, "branch": "main", "indexed_at": "2026-01-01",
         "text": f"FILE: {BACK} (Line 329)\nfunction lineOf(row) {{}}"},
        {"path": VUE, "branch": "main", "indexed_at": "2026-01-01",
         "text": f"FILE: {VUE} (Line 1460)\nfunction lineOf(pick) {{}}"},
    ],
}


class _Query:
    """LanceDB's chain without spelling each hop as a method of this test double."""

    def __init__(self):
        self.sql = ""

    def __getattr__(self, name):
        if name == "to_list":
            return self._read_rows

        def _hop(*a, **k):
            if name == "where" and a:
                self.sql = a[0]
            return self

        return _hop

    def _read_rows(self):
        if "db_impact" in self.sql:
            return []
        m = re.search(r"text LIKE '%([^%]+)%'", self.sql)
        return ROWS.get(m.group(1), []) if m else []


def test_named_file_wins_over_the_domain_layer(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Query())
    res = M._definiciones_literales("sample-app", TASK)
    assert res, "the named definitions must be found"
    assert res[0][1].startswith(VUE + ":")
    assert res[0][2] == "v6Records"
    # the backend homonym is still listed, just behind the named file
    back = [r for r in res if r[1].startswith(BACK + ":")]
    assert back and res.index(back[0]) > 0
