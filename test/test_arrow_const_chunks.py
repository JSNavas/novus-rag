"""Function-valued consts must be indexed with their body.

``const x = (a) => {...}`` and ``const x = function ...`` are functions in
everything but the keyword. Before they were only recognised at module scope
through an ad-hoc check; declarations wrapped by a top-level block were
silently dropped, while ``function x()`` was indexed normally. These tests
pin the chunk (body, name and real start line) and the no-duplicate rule for
bodies the enclosing chunk already carries.
"""
import index_project as ip
import novus_mcp  # noqa: F401  (loads keys before the indexer)

SRC = """const x = (a) => {
  return a + 1;
};
function y() { return 2; }
const z = 42;
"""


def _declarators(src):
    """All ``variable_declarator`` nodes of a JavaScript fixture."""
    tree = ip.get_parser("javascript").parse(src.encode("utf-8"))
    raw = src.encode("utf-8")
    found = []

    def walk(node):
        if node.type == "variable_declarator":
            found.append((node, raw[node.start_byte:node.end_byte].decode("utf-8")))
        for child in node.children:
            walk(child)

    walk(tree.root_node)
    return found


def test_arrow_const_gets_body_chunk_with_signature_and_line():
    r = ip.extract_all_chunks("src/fixture.js", SRC, "javascript")
    chunks = [c for c in r["chunks"] if "const x" in c["text"]]
    assert len(chunks) == 1
    # The chunk starts at the declaration, not at the first body statement.
    assert chunks[0]["line"] == 1
    assert "const x = (a) =>" in chunks[0]["text"]
    assert "return a + 1;" in chunks[0]["text"]
    assert r["symbols"]["x"] == 1


def test_function_expression_const_gets_body_chunk():
    src = "const handler = function (event) {\n  return event.id;\n};\n"
    r = ip.extract_all_chunks("src/fixture.js", src, "javascript")
    chunks = [c for c in r["chunks"] if "const handler" in c["text"]]
    assert len(chunks) == 1
    assert chunks[0]["line"] == 1
    assert "function (event)" in chunks[0]["text"]
    assert "return event.id;" in chunks[0]["text"]


def test_plain_function_still_yields_exactly_one_chunk():
    r = ip.extract_all_chunks("src/fixture.js", SRC, "javascript")
    chunks = [c for c in r["chunks"] if "function y" in c["text"]]
    assert len(chunks) == 1
    assert chunks[0]["line"] == 4


def test_plain_const_is_not_a_function_declarator():
    decls = {text: node for node, text in _declarators(SRC)}
    assert ip.function_value_declarator(decls["z = 42"]) is None
    r = ip.extract_all_chunks("src/fixture.js", SRC, "javascript")
    # Its only chunk is the module constant itself, not a function body.
    assert [c["text"] for c in r["chunks"] if "const z" in c["text"]] == ["const z = 42;"]
    assert not any("Method z" in c for c in r["contracts"])


def test_const_inside_module_level_block_is_indexed():
    src = "if (flag) {\n  const inBlock = (a) => a + 1;\n}\n"
    r = ip.extract_all_chunks("src/fixture.js", src, "javascript")
    chunks = [c for c in r["chunks"] if "const inBlock" in c["text"]]
    assert len(chunks) == 1
    assert chunks[0]["line"] == 2
    assert r["symbols"]["inBlock"] == 2


def test_const_inside_enclosing_body_is_not_indexed_twice():
    # The whole IIFE is already one chunk; the inner const must not be
    # emitted again as its own body.
    src = "(() => {\n  const inner = (a) => a;\n  return inner;\n})();\n"
    r = ip.extract_all_chunks("src/fixture.js", src, "javascript")
    assert len(r["chunks"]) == 1
    assert "const inner" in r["chunks"][0]["text"]
    assert r["symbols"] == {}
