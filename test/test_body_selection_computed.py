"""A named value (`const x = computed(...)`) is a body the RAG must resolve."""
import novus_mcp as M


def test_select_body_candidate_accepts_a_named_value():
    rows = [{
        "path": "apps/web/src/views/ForwardTestView.vue",
        "text": ("FILE: apps/web/src/views/ForwardTestView.vue (Line 1705)\n"
                 "const v6MarketRecords = computed(() => recalificar(rows));"),
    }]
    hit = M.select_body_candidate("v6MarketRecords", rows)
    assert hit and hit["path"].endswith("ForwardTestView.vue")


def test_select_body_candidate_still_accepts_a_function():
    rows = [{"path": "src/a.ts", "text": "FILE: src/a.ts (Line 3)\nfunction foo() {}"}]
    hit = M.select_body_candidate("foo", rows)
    assert hit and hit["path"] == "src/a.ts"
