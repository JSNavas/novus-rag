"""Parity test for the tree-sitter extraction (P4-A).

Captures the output of extract_all_chunks for representative fixtures in each
supported language (TS/JS, Python, PHP, Rust, Vue) as an ORACLE taken from the
legacy tree-sitter 0.21.3 + tree-sitter-languages 1.10.2 extractor. After the
migration to the modular grammars (tree-sitter-language-pack) the output must be
equivalent or superior: every oracle item must still be present; any extra item
is an improvement and is reported, never a regression.
"""
import json as _json
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import index_project as ip

# Oracle captured from the legacy extractor (tree-sitter 0.21.3).
_ORACLE = _json.loads(r"""{"ts": {"chunks": [{"text": "class Svc {\n  async getItems(ids: number[]): Promise<Item[]> { return []; }\n  private helper(x: string) { return x; }\n}", "line": 2}, {"text": "async getItems(ids: number[]): Promise<Item[]> { return []; }", "line": 3}, {"text": "private helper(x: string) { return x; }", "line": 4}, {"text": "function topFn(a: number, b?: string): void {}", "line": 6}, {"text": "export const arrow = (x: number) => x + 1;", "line": 7}], "contracts": ["CONTRACT: Interface Foo { bar: number } [src/a.ts]", "CONTRACT: Method getItems(ids: number[]) -> Promise<Item[]> in Svc [src/a.ts]", "CONTRACT: Method helper(x: string) in Svc [src/a.ts]", "CONTRACT: Method topFn(a: number, b?: string) -> void in a.ts [src/a.ts]", "CONTRACT: Method arrow(x: number) in a.ts [src/a.ts]"], "deps": [], "health": "DEBT: a.ts has 8 lines and 4 public methods. [src/a.ts]", "db_impact": [], "flows": [], "error_paths": [], "cross_calls": [], "symbols": {"Foo": 1, "Svc": 2, "getItems": 3, "helper": 4, "topFn": 6, "arrow": 7}}, "js": {"chunks": [{"text": "getItems(ids) { return []; }", "line": 2}, {"text": "function topFn(a, b) { return a + b; }", "line": 4}, {"text": "const arrow = (x) => x + 1;", "line": 5}], "contracts": ["CONTRACT: Method getItems(ids) in Svc [src/a.js]", "CONTRACT: Method topFn(a, b) in a.js [src/a.js]", "CONTRACT: Method arrow(x) in a.js [src/a.js]"], "deps": [], "health": "DEBT: a.js has 6 lines and 3 public methods. [src/a.js]", "db_impact": [], "flows": [], "error_paths": [], "cross_calls": [], "symbols": {"Svc": 1, "getItems": 2, "topFn": 4, "arrow": 5}}, "py": {"chunks": [{"text": "def simple(a, b):\n    pass", "line": 1}, {"text": "def tipada(query: str, type_filter: str | None) -> tuple[str | None, str]:\n    pass", "line": 4}, {"text": "class K:\n    def metodo(self, q=None):\n        pass", "line": 7}, {"text": "def metodo(self, q=None):\n        pass", "line": 8}, {"text": "async def fetch(url: str) -> dict:\n    try:\n        x = 1\n    except Exception as e:\n        raise\n    return {}", "line": 11}], "contracts": ["CONTRACT: Method simple(a, b) in a.py [src/a.py]", "CONTRACT: Method tipada(query: str, type_filter: str | None) -> tuple[str | None, str] in a.py [src/a.py]", "CONTRACT: Method metodo(self, q = None) in K [src/a.py]", "CONTRACT: Method fetch(url: str) -> dict in a.py [src/a.py]"], "deps": [], "health": "DEBT: a.py has 17 lines and 4 public methods. [src/a.py]", "db_impact": [], "flows": [], "error_paths": ["ERROR_PATH: fetch [src/a.py]\nTRY: x = 1\nCATCH: except Exception as e:\n        raise"], "cross_calls": [], "symbols": {"simple": 1, "tipada": 4, "K": 7, "metodo": 8, "fetch": 11}}, "php": {"chunks": [{"text": "class FooController {\n    public function index(Request $req): JsonResponse {\n        $r = $this->repo->find(1);\n        return response()->json($r);\n    }\n    private function helper(int $x): int { return $x; }\n}", "line": 2}, {"text": "public function index(Request $req): JsonResponse {\n        $r = $this->repo->find(1);\n        return response()->json($r);\n    }", "line": 3}, {"text": "private function helper(int $x): int { return $x; }", "line": 7}, {"text": "function top_fn($a, $b) { return $a + $b; }", "line": 9}], "contracts": ["CONTRACT: index(Request $req): JsonResponse [src/a.php]", "CONTRACT: helper(int $x): int [src/a.php]", "CONTRACT: top_fn($a, $b) [src/a.php]"], "deps": [], "health": "DEBT: a.php has 10 lines and 3 public methods. [src/a.php]", "db_impact": [], "flows": ["FLOW: index [src/a.php]\nCALLS: repo->find \u2192 response->json \u2192 response"], "error_paths": [], "cross_calls": [], "symbols": {"FooController": 2, "index": 3, "helper": 7, "top_fn": 9}}, "rust": {"chunks": [{"text": "impl Foo {\n    pub fn bar(&self, y: i32) -> i32 { y + 1 }\n}", "line": 2}, {"text": "pub fn bar(&self, y: i32) -> i32 { y + 1 }", "line": 3}, {"text": "pub fn top_fn(a: i32) -> i32 { a }", "line": 5}], "contracts": ["CONTRACT: Struct Foo { pub x: i32 } [src/a.rs]", "CONTRACT: Method bar(&self, y: i32) -> i32 in Foo [src/a.rs]", "CONTRACT: Method top_fn(a: i32) -> i32 in a.rs [src/a.rs]", "CONTRACT: Enum Color { Red; Blue } [src/a.rs]"], "deps": [], "health": "DEBT: a.rs has 8 lines and 2 public methods. [src/a.rs]", "db_impact": [], "flows": [], "error_paths": [], "cross_calls": [], "symbols": {"Foo": 1, "bar": 3, "top_fn": 5, "Baz": 6, "Color": 7}}, "vue": {"chunks": [{"text": "onClick(x: number) { return x; }", "line": 9}, {"text": "const props = defineProps<{ msg: string; count?: number }>();", "line": 4}, {"text": "<template><div>{{ msg }}</div></template>", "line": 1}], "contracts": ["CONTRACT: Method onClick(x: number) in Comp.vue [src/Comp.vue]", "CONTRACT: Constant props [src/Comp.vue]", "CONTRACT: Interface CompProps { msg: string; count?: number; title } [src/Comp.vue]", "CONTRACT: Interface CompEmits { update } [src/Comp.vue]"], "deps": [], "health": "DEBT: Comp.vue has 13 lines and 1 public methods. [src/Comp.vue]", "db_impact": [], "flows": [], "error_paths": [], "cross_calls": [], "symbols": {"onClick": 9, "props": 4}}}""")

# Fixtures (source + path + lang).
_FIXTURES = {
    'ts': ('src/a.ts', 'typescript', 'export interface Foo { bar: number; }\nexport class Svc {\n  async getItems(ids: number[]): Promise<Item[]> { return []; }\n  private helper(x: string) { return x; }\n}\nexport function topFn(a: number, b?: string): void {}\nexport const arrow = (x: number) => x + 1;\n'),
    'js': ('src/a.js', 'javascript', 'class Svc {\n  getItems(ids) { return []; }\n}\nfunction topFn(a, b) { return a + b; }\nconst arrow = (x) => x + 1;\n'),
    'py': ('src/a.py', 'python', 'def simple(a, b):\n    pass\n\ndef tipada(query: str, type_filter: str | None) -> tuple[str | None, str]:\n    pass\n\nclass K:\n    def metodo(self, q=None):\n        pass\n\nasync def fetch(url: str) -> dict:\n    try:\n        x = 1\n    except Exception as e:\n        raise\n    return {}\n'),
    'php': ('src/a.php', 'php', '<?php\nclass FooController {\n    public function index(Request $req): JsonResponse {\n        $r = $this->repo->find(1);\n        return response()->json($r);\n    }\n    private function helper(int $x): int { return $x; }\n}\nfunction top_fn($a, $b) { return $a + $b; }\n'),
    'rust': ('src/a.rs', 'rust', 'pub struct Foo { pub x: i32 }\nimpl Foo {\n    pub fn bar(&self, y: i32) -> i32 { y + 1 }\n}\npub fn top_fn(a: i32) -> i32 { a }\npub trait Baz { fn qux(&self); }\nenum Color { Red, Blue }\n'),
    'vue': ('src/Comp.vue', 'vue', '<template><div>{{ msg }}</div></template>\n<script lang="ts">\nimport { defineProps } from \'vue\';\nconst props = defineProps<{ msg: string; count?: number }>();\nexport default {\n  props: [\'title\'],\n  emits: [\'update\'],\n  methods: {\n    onClick(x: number) { return x; }\n  }\n}\n</script>\n'),
}

def _subset_oracle(new, oracle):
    """Return (missing, extra) for lists; for dicts compare keys/values; scalars equality."""
    if isinstance(oracle, list):
        missing = [x for x in oracle if x not in new]
        extra = [x for x in new if x not in oracle]
        return missing, extra
    if isinstance(oracle, dict):
        missing = {}
        extra = {}
        for k, v in oracle.items():
            if k not in new:
                missing[k] = v
            else:
                m, e = _subset_oracle(new[k], v)
                if m:
                    missing[k] = m
                if e:
                    extra[k] = e
        for k in new:
            if k not in oracle:
                extra[k] = new[k]
        return missing, extra
    if new == oracle:
        return None, None
    return oracle, new

def test_treesitter_parity_ts():
    path, lang, src = _FIXTURES['ts']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['ts']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_js():
    path, lang, src = _FIXTURES['js']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['js']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_py():
    path, lang, src = _FIXTURES['py']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['py']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_php():
    path, lang, src = _FIXTURES['php']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['php']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_rust():
    path, lang, src = _FIXTURES['rust']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['rust']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_vue():
    path, lang, src = _FIXTURES['vue']
    result = ip.extract_all_chunks(path, src, lang)
    oracle = _ORACLE['vue']
    for key in oracle:
        assert key in result, f"missing key {key}"
        missing, extra = _subset_oracle(result[key], oracle[key])
        assert not missing, f"regression in {key}: {missing!r}"
        if extra:
            print(f"IMPROVEMENT [{key}]: {extra!r}")

def test_treesitter_parity_all_languages_present():
    assert set(_FIXTURES) == {"ts", "js", "py", "php", "rust", "vue"}
