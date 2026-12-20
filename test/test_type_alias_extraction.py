"""TypeScript `type` aliases are indexed as declaration chunks, symbols and contracts.

Hermetic, self-contained reproduction of the real extraction -> table -> public
literal-lookup path. The demo-notes source is embedded verbatim from the indexed
origin body (`develop`, `src/client/utils/sortNotes.ts:4`); its full git blob SHA
is asserted below. All other fixtures are minimal and inline. No DB, MCP server,
network, Engram, LLM or embedding call. The Appendix A guard is injected by the
runner; provider sentinels fail closed on every test and are proved installed.

FAIL captured on base 4d6badb: the exact source yields only the `sortNotes`
function at Line 6 (the two real DB rows), with no `SortOrder` declaration row.
The candidate cf9e973 additionally emitted an uncapped giant-alias contract and
had a provider-event assertion that was never wired to the LLM hook. A later
CTO finding showed a SINGLE-line >8000-char alias also blew the contract budget
via the first-line shortcut; three FAIL tests capture that before the fix.
"""
import asyncio
import hashlib
import importlib.util
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ip = _load("ip_type_alias", "index_project.py")

import llm
import novus_embeddings
import novus_mcp as M

PATH = "src/client/utils/sortNotes.ts"
DECL = ("type SortOrder = 'recent' | 'oldest' | 'alphabetical' | 'longest' | "
        "'createdRecent' | 'createdOldest';")
# Two independent fingerprints of the SAME verbatim SOURCE body (including the
# `export` wrapper and the trailing newline): the git blob SHA1 and the full
# SHA256 verified by the CTO against the ISO source. They are different hash
# algorithms, not a contradiction; neither is computed from a local file.
ORIGIN_BLOB_SHA = "3a9aa7bfa8f4603ee0128401c26c049e064bb06c"
ORIGIN_SHA256 = "ce73a6b4ccffd0f418da531bd76801c0e29bbfc33be99fafa6d88e3df1136967"

SOURCE = """import type { Note } from '../../shared/note';
import { getTextStats } from './textStats';

export type SortOrder = 'recent' | 'oldest' | 'alphabetical' | 'longest' | 'createdRecent' | 'createdOldest';

export function sortNotes(notes: Note[], order: SortOrder): Note[] {
  const favorites = notes.filter((n) => n.favorite);
  const nonFavorites = notes.filter((n) => !n.favorite);

  const getComparator = (): ((a: Note, b: Note) => number) => {
    switch (order) {
      case 'recent':
        return (a, b) =>
          new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
      case 'oldest':
        return (a, b) =>
          new Date(a.updatedAt).getTime() - new Date(b.updatedAt).getTime();
      case 'createdRecent':
        return (a, b) =>
          new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
      case 'createdOldest':
        return (a, b) =>
          new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime();
      case 'alphabetical':
        return (a, b) => {
          const aTitle = a.title || '';
          const bTitle = b.title || '';

          if (aTitle === '' && bTitle === '') {
            return (
              new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime()
            );
          }
          if (aTitle === '')
            return 1;
          if (bTitle === '')
            return -1;

          const cmp = aTitle.localeCompare(bTitle, 'es', {
            sensitivity: 'base',
          });
          if (cmp !== 0)
            return cmp;

          return (
            new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime()
          );
        };
      case 'longest':
        return (a, b) => {
          const wordDiff =
            getTextStats(b.content).words - getTextStats(a.content).words;
          if (wordDiff !== 0)
            return wordDiff;

          return (
            new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime()
          );
        };
      default:
        return () => 0;
    }
  };

  const comparator = getComparator();

  const sortGroup = (group: Note[]): Note[] => {
    const pinned = group.filter((n) => n.pinned);
    const unpinned = group.filter((n) => !n.pinned);
    const sortedPinned = [...pinned].sort(comparator);
    const sortedUnpinned = [...unpinned].sort(comparator);
    return [...sortedPinned, ...sortedUnpinned];
  };

  const sortedFavorites = sortGroup(favorites);
  const sortedNonFavorites = sortGroup(nonFavorites);

  return [...sortedFavorites, ...sortedNonFavorites];
}
"""

SHAPES = [
    ("typescript", "export type Color = 'red' | 'blue';\n", "Color", "export"),
    ("typescript", "type Status = 'open' | 'closed';\n", "Status", "plain"),
    ("typescript", "export type Box<T> = { value: T };\n", "Box", "generic"),
    ("typescript", "type Point = { x: number; y: number };\n", "Point", "object"),
    ("typescript", "export type Theme =\n  | 'light'\n  | 'dark';\n", "Theme", "multiline"),
    ("tsx", "export type Mode = 'a' | 'b';\nexport const C = () => <div/>;\n", "Mode", "tsx"),
]

PROVIDER_CALLS = []
EMBED_CALLS = []


def _blob_sha(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha1(
        b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def _giant_source() -> str:
    values = "\n".join(f"  | 'value{i:04d}'" for i in range(1200))
    return f"type Big =\n{values};\n"


@pytest.fixture(autouse=True)
def provider_sentinel(monkeypatch):
    """Fail closed on the real hooks the public path uses, and record calls.

    Patching `M.llm` / `M.novus_embeddings` patches the same module objects the
    code imports (proved in `test_hooks_are_installed_on_provider_modules`),
    so a zero count is evidence, not an unpatched local fake.
    """
    PROVIDER_CALLS.clear()
    EMBED_CALLS.clear()

    def fail_provider(*_a, **_k):
        PROVIDER_CALLS.append(True)
        raise AssertionError("PROVIDER_CALLED")

    def fail_embed(*_a, **_k):
        EMBED_CALLS.append(True)
        raise AssertionError("EMBED_CALLED")

    monkeypatch.setattr(M.llm, "complete", fail_provider, raising=False)
    monkeypatch.setattr(M.novus_embeddings, "embed", fail_embed, raising=False)


def _chunks_with(out, needle):
    return [c for c in out["chunks"] if needle in c["text"]]


# --- Source identity -------------------------------------------------------

def test_source_fixture_matches_full_origin_blob_sha():
    """No local file path is read: both hashes come from the embedded body."""
    data = SOURCE.encode("utf-8")
    assert _blob_sha(SOURCE) == ORIGIN_BLOB_SHA
    assert hashlib.sha256(data).hexdigest() == ORIGIN_SHA256
    assert "new Date(a.createdAt)" in SOURCE
    assert "case 'createdOldest'" in SOURCE


# --- Exact-source FAIL decision -------------------------------------------

def test_exact_source_recovers_declaration_byte_exact_at_line4():
    out = ip.extract_all_chunks(PATH, SOURCE, "typescript")
    assert out["symbols"].get("SortOrder") == 4, out["symbols"]
    rows = _chunks_with(out, "type SortOrder =")
    assert len(rows) == 1, rows
    assert rows[0]["line"] == 4, rows[0]["line"]
    assert rows[0]["text"] == DECL, repr(rows[0]["text"])


def test_exact_source_contract_uses_existing_type_format():
    out = ip.extract_all_chunks(PATH, SOURCE, "typescript")
    signature = DECL[len("type "):]
    assert f"CONTRACT: Type {signature} [{PATH}]" in out["contracts"], out["contracts"]


def test_exact_source_keeps_existing_function_rows():
    out = ip.extract_all_chunks(PATH, SOURCE, "typescript")
    assert out["symbols"].get("sortNotes") == 6, out["symbols"]
    assert any("CONTRACT: Method sortNotes" in c for c in out["contracts"])


# --- Minimal TS/TSX shapes -------------------------------------------------

@pytest.mark.parametrize("lang,src,name,kind", SHAPES, ids=[s[3] for s in SHAPES])
def test_type_alias_shapes(lang, src, name, kind):
    path = f"src/{kind}.{'tsx' if lang == 'tsx' else 'ts'}"
    out = ip.extract_all_chunks(path, src, lang)
    assert out["symbols"].get(name) == 1, out["symbols"]
    rows = _chunks_with(out, f"type {name}")
    assert len(rows) == 1, rows
    assert rows[0]["line"] == 1, rows[0]
    assert any(c.startswith(f"CONTRACT: Type {name}") for c in out["contracts"]), out["contracts"]


# --- Negatives -------------------------------------------------------------

def test_parameter_reference_is_not_a_declaration():
    out = ip.extract_all_chunks("src/use.ts",
                                "export function f(order: SortOrder): void {}\n",
                                "typescript")
    assert "SortOrder" not in out["symbols"], out["symbols"]
    assert not any("Type SortOrder" in c for c in out["contracts"]), out["contracts"]


def test_int_string_is_not_a_false_alias_symbol():
    out = ip.extract_all_chunks("src/kind.ts",
                                "export type Kind = 'int' | 'float';\n",
                                "typescript")
    assert "int" not in out["symbols"], out["symbols"]
    assert "Kind" in out["symbols"], out["symbols"]


def test_no_duplicate_declaration_rows():
    out = ip.extract_all_chunks(PATH, SOURCE, "typescript")
    assert sum(c["text"] == DECL for c in out["chunks"]) == 1
    assert sum("Type SortOrder" in c for c in out["contracts"]) == 1


# --- Giant alias: bounded contract, honest fragment -----------------------

def test_giant_alias_uses_line_split_without_silent_truncation():
    out = ip.extract_all_chunks("src/big.ts", _giant_source(), "typescript")
    rows = [c for c in out["chunks"] if "value" in c["text"]]
    assert len(rows) > 1, len(rows)
    assert all(c["text"].startswith("[parte ") for c in rows), rows[0]["text"][:40]
    joined = "\n".join(c["text"] for c in rows)
    for i in (0, 600, 1199):
        assert f"value{i:04d}" in joined, i

    contracts = [c for c in out["contracts"] if "Type Big" in c]
    assert len(contracts) == 1, contracts
    contract = contracts[0]
    # Minimal correction: the compact signature respects the same cap the
    # body chunks use, so an >8000-char alias cannot duplicate the payload or
    # evade the budget through its contract.
    assert len(contract) <= ip.CODE_CHUNK_MAX_CHARS, len(contract)
    assert "[src/big.ts]" in contract
    assert "…" in contract and "[parte" in contract
    for i in (0, 600, 1199):
        assert f"value{i:04d}" not in contract, i
    # An honest fragment notice, not a complete-body claim.
    assert "completo" not in contract.lower()


def test_named_literal_selection_of_giant_alias_excludes_continuations():
    out = ip.extract_all_chunks("src/big.ts", _giant_source(), "typescript")
    rows = _generated_rows(out, project="demo-notes", branch="develop", path="src/big.ts")
    selected = M._select_literal_rows(rows, "Big", "src/big.ts")
    assert selected, "the declaration contract must remain selectable"
    # Continuation chunks start with `[parte N/M]`; they never pass as the
    # named declaration. The delimitation note inside the contract may mention
    # them, but the contract itself stays selectable and bounded.
    assert not any(str(c.get("text") or "").lstrip().startswith("[parte ")
                   for c in selected), selected
    assert all(c.get("type") == "contract" and "Type Big" in str(c.get("text") or "")
               for c in selected), selected
    # Delivering one part is not a complete body: no FULL claim is made.
    assert all("completo" not in str(c.get("text") or "").lower() for c in selected)


# --- Single-line giant: the old first-line shortcut blew the contract budget -

def test_giant_single_line_alias_contract_stays_bounded():
    # One ~11k-char RHS on a SINGLE line. The previous `text.split('\n', 1)[0]`
    # shortcut copied that whole line into the contract, so the contract was
    # over CODE_CHUNK_MAX_CHARS even though the body was already chunked.
    rhs = "z" * 11000
    out = ip.extract_all_chunks("src/huge.ts", f"type Huge = '{rhs}';\n",
                                "typescript")

    assert out["symbols"].get("Huge") == 1, out["symbols"]
    # Body: `_split_by_lines` never cuts a line, so the single long line stays
    # one over-cap chunk (pre-existing, honest limit). No new body cap is
    # introduced here; only the contract must fit the budget.
    body = [c for c in out["chunks"] if "Huge" in c["text"]]
    assert len(body) == 1, body
    assert len(body[0]["text"]) > ip.CODE_CHUNK_MAX_CHARS

    contracts = [c for c in out["contracts"] if "Type Huge" in c]
    assert len(contracts) == 1, contracts
    contract = contracts[0]
    assert len(contract) <= ip.CODE_CHUNK_MAX_CHARS, len(contract)
    assert "Huge" in contract and "[src/huge.ts]" in contract
    assert rhs not in contract and "zz" not in contract  # no payload duplicated
    assert "…" in contract and "[parte" in contract      # explicit fragment notice
    # A truncated RHS must never masquerade as a complete type definition.
    assert "completo" not in contract.lower()


def test_giant_generic_alias_contract_keeps_type_params_within_budget():
    # Long AST type parameters fit the compact contract; the giant single-line
    # RHS does not. The real name `Box` and its params are retained exactly.
    params = ", ".join(f"T{i}" for i in range(400))
    rhs = "q" * 11000
    src = f"type Box<{params}> = '{rhs}';\n"
    out = ip.extract_all_chunks("src/box.ts", src, "typescript")

    assert out["symbols"].get("Box") == 1, out["symbols"]
    contracts = [c for c in out["contracts"] if "Type Box" in c]
    assert len(contracts) == 1, contracts
    contract = contracts[0]
    assert len(contract) <= ip.CODE_CHUNK_MAX_CHARS, len(contract)
    assert "T0" in contract and "T399" in contract  # params kept when they fit
    assert rhs not in contract and "qq" not in contract
    assert "…" in contract and "[parte" in contract


def test_alias_pair_similar_names_keep_contracts_bounded():
    # Ambiguous-looking pair of names; neither alias may produce a huge
    # contract, and both real names must survive exactly.
    src = ("type SortOrder = 'recent' | 'oldest';\n"
           "type SortOrderLegacy = '" + ("p" * 11000) + "';\n")
    out = ip.extract_all_chunks("src/pair.ts", src, "typescript")
    contracts = [c for c in out["contracts"] if "Type SortOrder" in c]
    assert len(contracts) == 2, contracts
    assert all(len(c) <= ip.CODE_CHUNK_MAX_CHARS
               for c in contracts), [len(c) for c in contracts]
    assert any("SortOrderLegacy" in c for c in contracts)
    assert "pp" not in " ".join(contracts)


# --- Public literal lookup, table generated from extractor output ----------

def _generated_rows(out, project="demo-notes", branch="develop", path=PATH):
    """Rows are BUILT from the extractor, never hand-written as an ideal row."""
    meta = {"project": project, "branch": branch,
            "commit_sha": "7eaae9286dd4a826395616d1ffea2dff6f70790f"}
    rows = []
    for c in out["chunks"]:
        rows.append({**meta, "path": path, "type": "code",
                     "text": f"FILE: {path} (Line {c['line']})\n{c['text']}"})
    for contract in out["contracts"]:
        rows.append({**meta, "path": path, "type": "contract", "text": contract})
    return rows


def _public_answer(rows, query, monkeypatch):
    events = {"provider": [], "summarizer": []}

    class Query:
        def __init__(self):
            self._where = ""
            self._cols = []

        def where(self, where):
            self._where = where
            return self

        def select(self, cols):
            self._cols = cols
            return self

        def limit(self, _n):
            return self

        def to_list(self):
            w, cols = self._where, self._cols
            if "branch" not in w and "indexed_at" in (cols or []):
                return [{"branch": r["branch"], "indexed_at": "2026-12-16T00:00:00Z"}
                        for r in {(_r["project"], _r["branch"]): _r for _r in rows}.values()]
            found = []
            for r in rows:
                if r["project"] not in re.findall(r"project = '([^']+)'", w):
                    continue
                tb = re.search(r"type IN \(([^)]*)\)", w)
                if tb and r["type"] not in re.findall(r"'([^']+)'", tb.group(1)):
                    continue
                pb = re.search(r"branch = '([^']+)'", w)
                if pb and r["branch"] != pb.group(1):
                    continue
                pa = re.search(r"path = '([^']+)'", w)
                if pa and r["path"] != pa.group(1):
                    continue
                found.append({k: r[k] for k in (cols or r.keys())})
            return found

    class Table:
        def search(self):
            return Query()

    async def summarizer(*args, **_kwargs):
        events["summarizer"].append(args[0] if args else None)
        return "__SUMMARIZER_ROUTE__"

    monkeypatch.setattr(M, "_get_table", lambda: Table())
    monkeypatch.setattr(M, "_latest_branch", lambda _p: asyncio.sleep(0, result="develop"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *_a, **_k: None)
    monkeypatch.setattr(M, "_search_novus_knowledge_public_impl", summarizer)

    answer = asyncio.run(M.search_novus_knowledge(
        query, type_filter="code", projects=["demo-notes"], literal=True))
    return answer, events


def test_public_literal_lookup_shows_real_union_at_line4(monkeypatch):
    rows = _generated_rows(ip.extract_all_chunks(PATH, SOURCE, "typescript"))
    answer, events = _public_answer(
        rows,
        "show me the snippet of SortOrder in src/client/utils/sortNotes.ts",
        monkeypatch)

    assert "createdRecent" in answer, answer
    assert "Line 4" in answer, answer
    # Counts come from the real hooks installed by the autouse fixture, not
    # from a local function that was never monkeypatched.
    assert PROVIDER_CALLS == [], PROVIDER_CALLS
    assert EMBED_CALLS == [], EMBED_CALLS
    assert events["provider"] == [], events
    assert events["summarizer"] == [], events


def test_public_literal_lookup_returns_only_requested_project_branch(monkeypatch):
    """A same-name alias on another project/branch must not leak into the answer."""
    rows = _generated_rows(ip.extract_all_chunks(PATH, SOURCE, "typescript"))
    other_src = "export type SortOrder = 'only-other-branch';\n"
    rows += _generated_rows(
        ip.extract_all_chunks(PATH, other_src, "typescript"),
        project="other-project", branch="main")

    answer, events = _public_answer(
        rows,
        "show me the snippet of SortOrder in src/client/utils/sortNotes.ts",
        monkeypatch)

    assert "Line 4" in answer, answer
    assert "createdRecent" in answer, answer
    assert "only-other-branch" not in answer, answer
    assert "other-project" not in answer, answer
    assert PROVIDER_CALLS == [] and EMBED_CALLS == [], (PROVIDER_CALLS, EMBED_CALLS)
    assert events["summarizer"] == [], events


# --- Provider/embedding hooks are real, not a false zero -------------------

def test_hooks_are_installed_on_provider_modules():
    assert M.llm is llm
    assert M.novus_embeddings is novus_embeddings
    with pytest.raises(AssertionError, match="PROVIDER_CALLED"):
        M.llm.complete("embedding-probe")
    with pytest.raises(AssertionError, match="EMBED_CALLED"):
        M.novus_embeddings.embed(["embedding-probe"])
    assert PROVIDER_CALLS, "provider hook was not installed"
    assert EMBED_CALLS, "embedding hook was not installed"
