"""`ForwardTestView.vue` matches the `Class.method` shape; it is a file, not a symbol."""
import novus_mcp as M


def test_a_file_is_not_a_qualified_symbol():
    assert M._qualified_symbol("show me v6MarketRecords in ForwardTestView.vue") is None
    assert M._qualified_symbol("snippet of foo in notas.routes.ts") is None
    match = M._qualified_symbol("NotesService.create")
    assert match and match.group(1) == "NotesService" and match.group(2) == "create"


def test_deps_target_does_not_read_a_file_as_a_method():
    assert M._deps_line_target("who calls ForwardTestView.vue") != "vue"
