#!/usr/bin/env python3
"""
An answer cannot contradict itself, nor discredit itself on its own.

The two failures, reported by the user after using `analyze_feature` on
notes-app and reproduced here:

  1. FALSE WARNING. The header said "⚠️ Sin coincidencias para 'persistence' —
     lo que sigue es el contexto mas cercano, NO la feature pedida" over a
     report that DID bring the whole feature. It fired on a word used to
     DESCRIBE a system, not to name it. A false denial in the header discredits
     a good answer, and next time the real warning is not read either.

  2. THE PROSE CONTRADICTS THE INDEX. ARCHITECTURE claimed "sin evidencia de su
     existencia en el RAG actual" about `setReminder` —which is in 8 chunks of
     that same index and branch— and the matrix said "requiere nueva migracion"
     while the DDL block of the SAME answer listed
     `remind_at TEXT [migracion]`. The agent reads the prose, not the appendix.

Run: ./venv_v9/bin/python test_contradictions.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
_BROAD_ERRORS = (Exception,)   # optional dependencies (grammars): any failure = skip
try:
    import novus_mcp as M
except _BROAD_ERRORS as _exc:
    import pytest
    pytest.skip(f"novus_mcp does not import in this environment ({_exc})", allow_module_level=True)

failures = []


def ok(cond, name, detail=""):
    print(f"  {'✅' if cond else '❌'} {name}")
    if detail:
        print(f"      {detail}")
    if not cond:
        failures.append(name)


print("\n[1] A generic word is not a hole in the index")
# The vocabulary used to DESCRIBE a system is not a name from the code.
for word in ("persistence", "persistencia", "architecture", "layer",
             "implementation", "workflow", "backend", "frontend"):
    ok(word in M._KW_GENERICAS, f"'{word}' does not count as a keyword")
# And the ones that DO name something must keep counting.
for word in ("reminder", "template", "trash", "notebook"):
    ok(word not in M._KW_GENERICAS, f"'{word}' is still a keyword")

print("\n[2] Absence marks: only the unambiguous ones")
cases = [
    # (line, is_a_negation_of_the_index)
    ("`setReminder` recibe id y remindAt. Devuelve la nota o `null` si no existe.",
     False),
    ("El handler devuelve 404 si la nota no existe", False),
    ("Esta tabla no está en el esquema del cliente", False),
    (("Métodos: `setReminder` y `hasReminder` no aparecen en METHOD INDEX "
      "ni en ningún chunk del contexto."), True),
    ("- **`setReminder`:** NO_DATA. No aparece en el contexto.", True),
    ("`foo` no está indexado en esta rama", True),
    ("Sin evidencia de `bar` en el RAG actual", True),
    ("`baz` no figura en ningún MEMBERS de comunidad", True),
]
for line, expected in cases:
    got = bool(M._RE_AUSENCIA.search(line))
    ok(got == expected,
       f"{'denies' if expected else 'does NOT deny'}: {line[:58]}…")

print("\n[3] The symbol is extracted from a negation, and only from there")
text = """## ARCHITECTURE
`setReminder` y `hasReminder` no aparecen en ningún chunk del contexto.
`findAll` devuelve todas las notas. Nada que objetar aquí.
Devuelve `null` si no existe.

```ts
// `dentroDelFence` no aparece en el contexto
export function x() {}
```

### 📎 CUERPOS LITERALES
`yaProbado` no aparece en el contexto
"""
denied = M._simbolos_negados(text)
ok("setReminder" in denied and "hasReminder" in denied,
   "takes both symbols from the line that denies", f"{denied}")
ok("findAll" not in denied, "does not take a symbol from a line that does not deny")
ok("null" not in denied, "does not take the `null` from 'si no existe'")
ok("dentroDelFence" not in denied, "ignores what is inside a fence")
ok("yaProbado" not in denied,
   "does not deny inside CUERPOS LITERALES: that is where the proof is")

print("\n[4] The denial goes on the line, not in a footnote")
output = M._desmentir_ausencias(
    text, {"setReminder": "SÍ está indexado — su cuerpo literal va al final "
                          "de esta misma respuesta, en 📎 CUERPOS LITERALES"})
lines = output.split("\n")
_neg = next(ln for ln in lines if "no aparecen en ningún chunk" in ln)
ok("DESMENTIDO POR EL ÍNDICE" in _neg,
   "the line that denies gets flagged in place")
ok("`setReminder`" in _neg.split("DESMENTIDO")[1],
   "and it names the denied symbol")
ok("CUERPOS LITERALES" in _neg.split("DESMENTIDO")[1],
   "and it says where the proof is")
_healthy = next(ln for ln in lines if "Nada que objetar" in ln)
ok("DESMENTIDO" not in _healthy, "a correct line is not touched")
ok("DESMENTIDO" not in output.split("📎 CUERPOS LITERALES")[1],
   "the literal block comes out intact")
# Only what the index backs is denied: hasReminder was not passed as denied
# (its body could not be rescued), so it is not named.
ok("`hasReminder`" not in _neg.split("DESMENTIDO")[1],
   "it does not deny what could not be proven")

print("\n[5] Without proven symbols nothing is touched")
ok(M._desmentir_ausencias(text, {}) == text,
   "without denials, the text comes out the same")

print("\n[6] A literal block in the middle of a section does not swallow the prose")
# The "mid-sentence" cut the user reported: the extraction assumed a literal
# block ALWAYS closes the section, so it took everything that came after it.
# With the block early, CONVENTIONS ended up in the first bullet and nothing more.
MARCAS = ("\n### 🗄️ ESQUEMA Y ESCRITURAS",
          "\n### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN",
          "\n### 🔏 SUPERFICIE DE LOS FICHEROS")


def extract(cleaned):
    """Replicates the macro loop with the real novus_mcp cut."""
    blocks = {}
    for marker in MARCAS:
        while marker in cleaned:
            i = cleaned.index(marker)
            j = len(cleaned)
            for other in MARCAS:
                k = cleaned.find(other, i + 1)
                if k != -1:
                    j = min(j, k)
            for m in M._RE_FIN_BLOQUE.finditer(cleaned, i + 1):
                if not any(cleaned.startswith(o.lstrip("\n"), m.start() + 1)
                           for o in MARCAS):
                    j = min(j, m.start())
                    break
            blocks[marker] = cleaned[i:j].rstrip()
            cleaned = (cleaned[:i] + cleaned[j:]).rstrip()
    return cleaned, blocks


_sec = """### 📐 CONVENTIONS

- **Persistencia de fecha (remindAt)**

### 🔏 SUPERFICIE DE LOS FICHEROS
  src/shared/note.ts: Note, NoteInput

### Naming
- `only` + sustantivo: `onlyWithReminder`, `onlyFavorites`
- Fechas ISO 8601 camelCase; columnas snake_case; mapeo en `mapRowToNote`
"""
_rest, _bl = extract(_sec)
_surface = _bl["\n### 🔏 SUPERFICIE DE LOS FICHEROS"]
ok("onlyWithReminder" in _rest and "mapRowToNote" in _rest,
   "the prose AFTER the block stays in the section")
ok("note.ts: Note, NoteInput" in _surface, "and the block is extracted whole")
ok("onlyWithReminder" not in _surface, "without dragging prose into the common block")
_sec2 = _sec.replace("### Naming", "## OTRA SECCIÓN")
ok("onlyWithReminder" in extract(_sec2)[0],
   "the same if what follows is a level-2 heading")
_sec3 = """### 📐 X

- algo

### 🔏 SUPERFICIE DE LOS FICHEROS
  a.ts: A
"""
ok("a.ts: A" in extract(_sec3)[1]["\n### 🔏 SUPERFICIE DE LOS FICHEROS"],
   "and a block that DOES close the section is still extracted whole")

print("\n[7] A trimmed signature cannot look complete")
# The contract extractor cut at 5 parameters WITHOUT A MARK: `findAll` has
# 6 and was published with 5, losing exactly `hasReminder`. The literal body,
# in another section of the same answer, did bring it.
import index_project as IP

_six = ("export function findAll(tagId?: string, search?: string, "
        "favorite?: boolean, notebookId?: string, pendingTasks?: boolean, "
        "hasReminder?: boolean): Note[] { return []; }\n")
_c = IP.extract_all_chunks("src/server/notes.repo.ts", _six, "typescript")
_signature = next((x for x in _c["contracts"] if "findAll" in x), "")
ok("hasReminder" in _signature, "the 6th parameter is no longer lost", _signature[:120])

_many = ("export function f(" +
         ", ".join(f"p{i}: string" for i in range(16)) +
         "): void {}\n")
_c2 = IP.extract_all_chunks("x.ts", _many, "typescript")
_f2 = next((x for x in _c2["contracts"] if "Method f(" in x), "")
ok("params)" in _f2 and "…(+" in _f2,
   "and if it really has to be trimmed, it SAYS so", _f2[-60:])

_react = ("export function NoteList({ notes, notebooks, onUpdate }: Props)"
          " { return null; }\n")
_c3 = IP.extract_all_chunks("src/client/components/NoteList.tsx", _react,
                            "typescript")
_f3 = next((x for x in _c3["contracts"] if "NoteList" in x), "")
ok("notes" in _f3 and "onUpdate" in _f3,
   "and destructured props neither: a component receives nothing",
   _f3.split("[")[0].strip())
_c4 = IP.extract_all_chunks("x.ts", "export function ping(): void {}\n",
                            "typescript")
ok("ping()" in next((x for x in _c4["contracts"] if "ping" in x), ""),
   "a function with no parameters is still published with no parameters")

print("\n[8] The surface cannot deny the body")
_bodies = {"findAll": {
    "path": "src/server/notes.repo.ts", "line": 7,
    "text": ("function findAll(tagId?: string, search?: string, "
             "favorite?: boolean, hasReminder?: boolean): Note[] {\n"
             "  return [];\n}")}}
_sup = """### 🔏 SUPERFICIE DE LOS FICHEROS (literal del índice)
  src/server/notes.repo.ts
      findAll(tagId: string, search: string, favorite: boolean) -> Note
      create(input: NoteInput) -> Note
  src/server/tags.repo.ts
      findAll() -> Tag
"""
_rec = M._reconcile_surface(_sup, _bodies)
_bad_line = next(ln for ln in _rec.split("\n")
                 if "findAll(tagId" in ln)
ok("FIRMA INCOMPLETA" in _bad_line, "the signature that disagrees gets flagged")
ok("hasReminder" in _bad_line, "and the real one is given, taken from the body")
_homonym_line = next(ln for ln in _rec.split("\n") if "findAll() -> Tag" in ln)
ok("FIRMA INCOMPLETA" not in _homonym_line,
   "a homonym from ANOTHER file is not touched")
_ok_line = next(ln for ln in _rec.split("\n") if "create(" in ln)
ok("FIRMA INCOMPLETA" not in _ok_line, "neither a signature with no body to compare")
_same = {"findAll": {"path": "src/server/tags.repo.ts", "line": 1,
                     "text": "function findAll(): Tag[] {\n return [];\n}"}}
ok("FIRMA INCOMPLETA" not in M._reconcile_surface(_sup, _same),
   "if they match, nothing is flagged")
ok(M._params_de("findAll(a: string, b?: number) -> X", "findAll") == ["a", "b"],
   "parameters are read without types or question marks")
ok(M._params_de("otra(a) -> X", "findAll") is None,
   "and it does not confuse the symbol")

# The fix cannot depend on the rescue budget: `findAll` was fixed and
# `fetchNotes`, with the SAME trim, was not, because its body did not fit.
# The real signatures are requested from the index.
_without_body = M._reconcile_surface(
    _sup, {}, {("src/server/notes.repo.ts", "findAll"):
               ["tagId", "search", "favorite", "hasReminder"]})
_line = next(ln for ln in _without_body.split("\n") if "findAll(tagId" in ln)
ok("FIRMA INCOMPLETA" in _line and "hasReminder" in _line,
   "it is fixed without a rescued body too, with the index signature")
ok("FIRMA INCOMPLETA" not in next(
       ln for ln in _without_body.split("\n") if "findAll() -> Tag" in ln),
   "and the homonym from another file stays intact")

print("\n[9] A pointer with no literal behind it is worse than a gap")
# Measured by the user: SNIPPETS wrote "`filter`: [CUERPO LITERAL →
# notes.repo.ts:335]" and 335 is `setReminder`. No chunk of the index declares
# `filter`, so the pointer was invented by the model copying the format. Whoever
# follows it takes the wrong body believing it is theirs.
_used_ok = {"setReminder": {"path": "src/server/notes.repo.ts", "line": 335,
                            "text": "function setReminder() {}"}}
_with_fake = ("- `filter`: [CUERPO LITERAL → src/server/notes.repo.ts:335, "
              "código en 📎 CUERPOS LITERALES]\n"
              "- `setReminder`: [CUERPO LITERAL → src/server/notes.repo.ts:335, "
              "código en 📎 CUERPOS LITERALES]\n")
_val = M._validar_punteros(_with_fake, _used_ok)
# V11.9.91 — THIS CASE FLIPS SIGN, and a measurement flips it. Until here the
# `filter` pointer was accepted because the path:line pair existed in the
# answer; the user found it again in the V11.9.90 run and was right: :335 is
# `setReminder`, the filter body is `findAll` @ :7, and no chunk of the index
# declares `filter`. That the pair exists only proves it is the body of
# ANOTHER symbol — it is the same hole as always seen from the other side. A
# named symbol that is not from this answer invalidates its pointer; the one of
# the symbol that is from it is respected.
ok(_val.count("PUNTERO DESCARTADO") == 1,
   "the pointer of a symbol foreign to the answer is discarded even if the pair exists")
ok("DESCARTADO" not in next(ln for ln in _val.split("\n") if "`setReminder`" in ln),
   "and the one of the symbol that is from the answer is respected")
_val2 = M._validar_punteros(
    "- `filter`: [CUERPO LITERAL → src/server/notes.repo.ts:999, "
    "código en 📎 CUERPOS LITERALES]\n", _used_ok)
ok("PUNTERO DESCARTADO" in _val2 and "999" in _val2,
   "one that points elsewhere is discarded and it says where it pointed to")
ok(M._validar_punteros("sin punteros aquí", {}) == "sin punteros aquí",
   "a text with no pointers comes out the same")
ok(M._simbolos_apuntados(_with_fake) == ["filter", "setReminder"],
   "and the pointed symbols are collected to try to rescue their body")

print("\n[9-bis] The denial cannot depend on how the model words things")
# Reported by the user: three false GAPs about `hasReminder` —the word from
# their query— went unflagged while the `remind_at` one right next to it was
# flagged. The cause was not a regression: the mechanism depended on getting
# the phrase right and on the symbol being in backticks, and the model words
# it differently on each call. A false GAP left unflagged makes the agent
# reimplement what already exists.
_proof = {"hasReminder": "SÍ está en el índice: 5 chunks en notes.repo.ts"}
_phrases = [
    ("Filtro hasReminder: sin símbolo en contexto", True, "no symbol, no backticks"),
    ("filtro hasReminder NO ENCONTRADO en contexto", True, "NO ENCONTRADO"),
    ("hasReminder: sin ocurrencias en el contexto. NO_DATA.", True, "sin ocurrencias"),
    ("`hasReminder` no está confirmado en el índice", True, "no está confirmado"),
    (("**Sin chunk en contexto:** `hasReminder` no aparece en ningún chunk. "
      "Lanzar `search_novus_knowledge` con type_filter='db_impact'."), True,
     "the remedy names db_impact, but the claim is false all the same"),
    # And what must NOT be denied: a BOUNDED absence can be true.
    ("- `hasReminder`: no aparece en el DDL ni en DB_IMPACT. No es columna.",
     False, "it is true: it is a parameter, not a column"),
    ("Campo remindAt está en community 1 pero hasReminder no aparece ahí",
     False, "bounded to one community"),
    ("El handler devuelve 404 si la nota no existe", False, "it does not even deny"),
]
for _t, _expected, _why in _phrases:
    _got = "DESMENTIDO" in M._desmentir_ausencias(_t, _proof)
    ok(_got == _expected, f"{'flags' if _expected else 'does NOT flag'}: {_why}", _t[:70])
# And the symbols of the query itself always enter the proof.
_src_m = inspect.getsource(M.analyze_feature)
ok("_simb_query" in _src_m and "feature_name" in _src_m.split("_simb_query")[1][:200],
   "the feature_name symbols are tested even if the model does not cite them")

# And the hook to the literal block: only the HEADING, not a mention.
# The SNIPPETS note says "(punteros a 📎 CUERPOS LITERALES)" at the start;
# with `"CUERPOS LITERALES" in linea` that disabled flagging for EVERYTHING
# that came after. That is why a false GAP was flagged above and the same one,
# further down, passed clean.
_doc = ("## SNIPPETS\n"
        "_Las firmas vienen del índice (punteros a 📎 CUERPOS LITERALES)._\n"
        "- `hasReminder`: no aparece en el contexto.\n"
        "\n### 📎 CUERPOS LITERALES\n"
        "`hasReminder` no aparece en el contexto\n")
_out = M._desmentir_ausencias(_doc, _proof).split("\n")
ok("DESMENTIDO" in next(x for x in _out if x.startswith("- `hasReminder`")),
   "a MENTION of the block does not disable flagging what follows")
ok("DESMENTIDO" not in _out[-2],
   "but inside the real block nothing is denied: that is where the proof is")

print("\n[10] A body is only replaced inside a fence")
# The pasted text the user reported: the replacement goes from the opening
# brace to its partner, and in PROSE that delimits nothing. It took the text in
# between and left "no está enSolo se conoce la llamada".
_lit = {"create": {"path": "src/server/notes.repo.ts", "line": 68,
                   "text": "function create(input: NoteInput): Note {\n  return x;\n}"}}
_prose = "`repo.create` no está en {contexto} Solo se conoce la llamada.\n"
ok(M._body_to_pointer(_prose, _lit, "📎") == _prose,
   "prose with braces is not touched")
_fence = ("```ts\nfunction create(input: NoteInput): Note {\n"
          "  return inventado;\n}\n```\n")
_sub = M._body_to_pointer(_fence, _lit, "📎 CUERPOS LITERALES")
ok("CUERPO LITERAL →" in _sub and "inventado" not in _sub,
   "and the body written inside a fence IS replaced")

print("\n[10-bis] A body that does NOT come from the index cannot look like it does")
# What stopped the deploy: SNIPPETS brought the body of `update` in a fence
# ```ts under the caveat "los cuerpos de esta sección vienen del índice", written
# by the model and ALSO broken —an object literal without commas, which does not compile—.
# `update` was not in CUERPOS LITERALES. Invented code with a seal of
# authenticity, in the piece the feature has to touch.
_snip = ("### 📦 SNIPPETS\n"
         "```ts\nfunction update(id: string): Note {\n"
         "  return { id title }\n}\n```\n"
         "```ts\nfunction setReminder(id: string): Note {\n  return x;\n}\n```\n")
_marked = M._marcar_cuerpos_del_llm(_snip, {"setReminder": {}}, "📎 CUERPOS LITERALES")
_lines = _marked.split("\n")
ok(any("CÓDIGO DEL MODELO" in x and "`update`" in x for x in _lines),
   "the unsupported body gets flagged")
# And `setReminder` is ALSO flagged here, even though it is in the map: its
# fence carries no pointer. See [10-ter] — being in the map proves nothing, the
# replacement may not have happened. This assert claimed the opposite while
# that was the contract, and the test itself caught it when it changed.
ok(any("CÓDIGO DEL MODELO" in x and "`setReminder`" in x for x in _lines),
   "and the one in the map but without a pointer, too")
ok(M._marcar_cuerpos_del_llm(_snip, {"setReminder": {}}, "📎").count("```") == 4,
   "without touching the fences")
# `if (x) {` matches the declaration pattern and is NOT a symbol: the notice
# once came out about an `if`.
ok(M._declared_symbol("if (x) {\n  y();\n}") is None,
   "a keyword is not a declared symbol")
ok(M._declared_symbol("function update(a) {\n}") == "update",
   "but a function is")
# Each subquery flags with ITS map, and the macro rescue comes later:
# `findAll` came out flagged as invented and with its literal body at the end.
_with_notice = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `findAll` no está…]**\n"
                "```ts\nfunction findAll() {\n"
                "  [CUERPO LITERAL → notes.repo.ts:7, código en 📎]\n}\n```\n")
ok("CÓDIGO DEL MODELO" not in M._quitar_avisos_respaldados(
       _with_notice, {"findAll": {}}),
   "the macro removes the notice when the body WAS replaced")
_without_ptr = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `findAll` no está…]**\n"
                "```ts\nfunction findAll() { return []; }\n```\n")
ok("CÓDIGO DEL MODELO" in M._quitar_avisos_respaldados(_without_ptr, {"otro": {}}),
   "and leaves it if there is no pointer NOR a literal elsewhere")

print("\n[10-ter] The ONLY proof of provenance is the pointer")
# Three escapes in a row, all three for trusting something that is not the proof:
#   · a FRAGMENT (`if (x) { … }`) was not flagged because it cannot be parsed
#     as a declaration — and that is how the model shows half a validation.
#   · being in the literal map was taken as "already replaced", but the
#     replacement is skipped on purpose if the braces do not add up: the fence
#     was still the LLM's and came out unflagged (`handleSubmit`).
#   · and the macro removed the notice for having the literal elsewhere, even
#     though the body shown was still invented (`fetchNotes`,`updateNote`).
_frag = "### SNIPPETS\n```ts\n  if (x !== undefined) {\n    y();\n  }\n```\n"
ok("CÓDIGO DEL MODELO" in M._marcar_cuerpos_del_llm(_frag, {}, "📎"),
   "a fragment with no declaration is flagged too")
_in_map = "```ts\nfunction handleSubmit(e) {\n  return 1;\n}\n```\n"
ok("CÓDIGO DEL MODELO" in M._marcar_cuerpos_del_llm(
       _in_map, {"handleSubmit": {}}, "📎"),
   "being in the map is NOT enough: without a pointer, it is flagged all the same")
_with_ptr = ("```ts\nfunction handleSubmit(e) {\n"
             "  [CUERPO LITERAL → a.ts:1, código en 📎]\n}\n```\n")
ok("CÓDIGO DEL MODELO" not in M._marcar_cuerpos_del_llm(_with_ptr, {}, "📎"),
   "and with a pointer it is not flagged, even if the map comes empty")
_u = {"fetchNotes": {"path": "src/client/api/notes.ts", "line": 20}}
_notice = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `fetchNotes` no está…]**\n"
           "```ts\nasync function fetchNotes(a) {\n  return 1;\n}\n```\n")
_r = M._quitar_avisos_respaldados(_notice, _u)
ok("SÍ está en el índice" in _r and "notes.ts:20" in _r,
   "if the literal exists but was not replaced, the notice says where it is")
ok("CÓDIGO DEL MODELO" not in M._quitar_avisos_respaldados(
       _notice.replace("return 1;", "[CUERPO LITERAL → a.ts:1, código en 📎]"), _u),
   "and if it WAS replaced, the notice disappears")

print("\n[10-quater] The header tells two builds apart")
# With the version number frozen between fixes, two runs with different code
# came out with the same header and past runs could not be compared.
ok(hasattr(M, "NOVUS_BUILD") and len(M.NOVUS_BUILD) == 7,
   "there is a 7-char build fingerprint", M.NOVUS_BUILD)
ok(M.NOVUS_VER.startswith(M.NOVUS_RAG_VERSION + "+"),
   "and the version carries it attached", M.NOVUS_VER)
ok("NOVUS_VER" in inspect.getsource(M.analyze_feature),
   "the analyze_feature header uses it")

print("\n[10-quinquies] The published signature cannot CHANGE the type")
# `[^\\[]*` stopped before the ` [src/server/x.ts]` at the end of the chunk, but
# it also stopped at the `[` of an array: `-> Tag[]` was published `-> Tag` and
# `Note { … tags: Tag[]; … }` ended at `tags: Tag`, losing the rest of the
# interface. It is not an incomplete signature, it is a FALSE SIGNATURE:
# whoever reads `findAll() -> Tag` writes `const tag = findAll()` and it breaks.
# The index had the whole type; it was lost when rendering.
_cs = [
    {"text": "CONTRACT: Method findAll() -> Tag[] in tags.repo.ts "
             "[src/server/tags.repo.ts]", "path": "src/server/tags.repo.ts"},
    {"text": "CONTRACT: Method fetchNotes(a: string) -> Promise<Note[]> in "
             "notes.ts [src/client/api/notes.ts]", "path": "src/client/api/notes.ts"},
    {"text": "CONTRACT: Interface Note { id: string; tags: Tag[]; "
             "tasks: NoteTask[] } in note.ts [src/shared/note.ts]",
     "path": "src/shared/note.ts"},
]
_pf, _ = M._group_contracts(_cs)
_all = [f for fs in _pf.values() for f in fs]
ok(any(f.endswith("-> Tag[]") for f in _all),
   "an array keeps its brackets", next(iter(_all)))
ok(any("Promise<Note[]>" in f for f in _all), "and a generic keeps its closing")
ok(any("tasks: NoteTask[] }" in f for f in _all),
   "and the whole interface, not up to the first array")
ok(not any("src/server" in f or "src/shared" in f for f in _all),
   "without dragging the trailing path, which was what the pattern wanted to avoid")

print("\n[10-sexies] A 'not recovered' list cannot lie")
_u2 = {"setReminder": {}, "validateRemindAt": {}}
_l1 = M._limpiar_no_recuperado(
    "- `setReminder`, `validateRemindAt`, `filter`: CUERPO NO RECUPERADO.", _u2)
ok("CORRECCIÓN" in _l1 and "`filter`" not in _l1.split("CORRECCIÓN")[1],
   "if part of the list IS there, it is fixed naming only those")
# Three markers on one line for a single fact, with a repeated name and the
# verb in singular for a list: noise that spends the credibility of the marks
# that do say something.
_l1b = M._limpiar_no_recuperado(
    "- `setReminder`, `validateRemindAt`, `setReminder`: CUERPO NO RECUPERADO.",
    _u2)
ok(_l1b.split("CUERPO DISPONIBLE")[1].count("`setReminder`") == 1,
   "without repeating a name that appears twice on the line")
ok(" están" in _l1b, "and agreeing in plural")
ok(" está" in M._limpiar_no_recuperado(
       "- `setReminder`: CUERPO NO RECUPERADO.", {"setReminder": {}}),
   "or in singular, as it fits")
_already = ("- `setReminder`: CUERPO NO RECUPERADO.  ⚠️ **[DESMENTIDO POR EL ÍNDICE: "
            "`setReminder` …]**")
ok(M._limpiar_no_recuperado(_already, _u2) == _already,
   "and if the denial already fixed the line, a second mark is not stacked")
_l2 = M._limpiar_no_recuperado("- `setReminder`: CUERPO NO RECUPERADO.", _u2)
ok("CUERPO DISPONIBLE" in _l2,
   "if they are all there, the line is replaced by the fact")
ok(M._limpiar_no_recuperado("- `filter`: CUERPO NO RECUPERADO.", _u2)
   == "- `filter`: CUERPO NO RECUPERADO.",
   "and if it really is not there, it is not touched")

print("\n[10-septies] A nested type is not taken apart")
# The per-line regex captured `tags: Array<{` and put the inner lines
# (`name`, `createdAt`) as loose interface fields, losing the `}>` and the
# rest. The published signature came out malformed and lied about the shape of
# the type.
_iface = """export interface ExportedNote {
  title: string;
  tags: Array<{
    name: string;
    createdAt: string;
  }>;
  tasks: NoteTask[];
}
"""
_c5 = IP.extract_all_chunks("x.ts", _iface, "typescript")
_f5 = next((x for x in _c5["contracts"] if "ExportedNote" in x), "")
ok("Array<{ name: string; createdAt: string; }>" in _f5,
   "the nested type comes out whole, with its closing", _f5[:110])
ok("tasks: NoteTask[] }" in _f5, "and the fields after it are not lost")
ok(_f5.count("name: string") == 1,
   "without slipping the inner fields in as interface fields")

print("\n[10-octies] A title written twice is a bug waiting")
# V11.9.85 renamed the block to "ESQUEMA, ESCRITURAS Y LECTURAS" and left the
# deduplicator tuple with the old name: it stopped recognising it, the block
# came out 3 times —one per subquery— and the answer went from 49 KB to 68 KB
# until it bounced off the client's tool limit. And since the appendix goes at
# the END, what was lost when truncating were the literal bodies: the jump to
# `findById` "disappeared" without anyone having touched it.
_src_mac = inspect.getsource(M.analyze_feature)
ok("_CAB_ESQUEMA" in _src_mac and "_CAB_RUTAS" in _src_mac,
   "the deduplicator uses the SAME constants that emit the titles")
# Each block is emitted from its own function: the schema one lives apart
# (`_bloque_esquema`) because it is computed BEFORE the synthesis.
_src_inner = inspect.getsource(M._search_novus_knowledge_inner)
_src_schema = inspect.getsource(M._bloque_esquema)
for _const, _src, _name in (("_CAB_ESQUEMA", _src_schema, "schema"),
                            ("_CAB_RUTAS", _src_inner, "routes"),
                            ("_CAB_SUPERFICIE", _src_inner, "surface")):
    ok("{" + _const + "}" in _src,
       f"and the {_name} block is emitted with the constant, not the literal")
# And nowhere writes the title by hand: that is what got out of sync.
_mod = inspect.getsource(M)
ok(_mod.count('"### 🗄️ ESQUEMA') == 1,
   "the literal title appears ONCE: the constant definition")
ok(M._CAB_ESQUEMA.startswith("### "),
   "the titles are markdown headings", M._CAB_ESQUEMA)

print("\n[10-nonies-a] A body's identity is name+file")
# The jump "was not firing": what happened is that a homonym was hiding it. If
# there was already a `findById` from notebooks.repo.ts brought on its own, the
# one from notes.repo.ts —the one that calls `setReminder` and the one that
# decides the 404— was never requested, because the filter skipped any
# `nombre in usados`.
_src_hop = inspect.getsource(M._cuerpos_de_llamadas)
ok('_ya.get("path")' in _src_hop,
   "the jump compares the PATH, not just the name")
# Not counting comments: there `_c in usados` is still quoted on purpose,
# explaining the bug that was fixed.
_hop_code = "\n".join(
    l for l in _src_hop.split("\n") if not l.strip().startswith("#"))
ok("_c in usados" not in _hop_code,
   "and it no longer jumps by bare name")
_src_mac2 = inspect.getsource(M.analyze_feature)
ok("_prev.get(\"path\")" in _src_mac2 or "_prev.get('path')" in _src_mac2,
   "and when merging, a homonym from another file does not overwrite the previous one")
ok("_por_llamada" in _src_mac2,
   "the ones brought by call are marked as such")

print("\n[10-nonies] DB reads")
# A `uses_db` that required a WRITE left the whole file out when the repository
# only reads. And the WHERE built at runtime —half a real repo— published a
# read chunk WITHOUT WHERE, which is exactly the data.
_read_only = """export function findById(id: string): Note | null {
  const row = db.prepare('SELECT * FROM notes WHERE id = ? AND archived = 0').get(id);
  return row ? mapRowToNote(row) : null;
}
"""
_d1 = IP.extract_all_chunks("src/server/ro.repo.ts", _read_only, "typescript")
ok(any("DB_READ: findById" in x and "archived = 0" in x
       for x in _d1["db_impact"]),
   "a file that ONLY reads also emits its contract")
_runtime = """export function findAll(hasReminder?: boolean): Note[] {
  let query = 'SELECT DISTINCT n.* FROM notes n';
  const where: string[] = ['n.deleted_at IS NULL'];
  if (hasReminder) { where.push('n.remind_at IS NOT NULL'); }
  query += ' WHERE ' + where.join(' AND ');
  return db.prepare(query).all() as Note[];
}
"""
_d2 = IP.extract_all_chunks("src/server/notes.repo.ts", _runtime, "typescript")
_l2 = next((x for x in _d2["db_impact"] if "findAll" in x), "")
ok("n.remind_at IS NOT NULL" in _l2,
   "and a WHERE assembled at runtime is collected too", _l2[:120])
ok("n.deleted_at IS NULL" in _l2, "including the initial conditions array")

# A PARTIAL WHERE INVERTS THE CONTRACT. The initial array shared a regex with
# the `.push` and that one only captures ONE literal, so from
# `['n.deleted_at IS NULL', 'n.archived = 0']` the first went in and the second
# was lost: the line claimed that `findAll` DOES return archived notes. Plus a
# cap of 3 that trimmed silently. In a read contract —whose whole value is which
# rows it does NOT return— that is worse than not emitting the line.
_six = """export function findAll(a?: string, b?: string, c?: boolean,
                        d?: string, e?: boolean, f?: boolean): Note[] {
  let query = 'SELECT DISTINCT n.* FROM notes n';
  const where: string[] = ['n.deleted_at IS NULL', 'n.archived = 0'];
  if (a) { where.push('nt.tag_id = ?'); }
  if (b) { where.push('(n.title LIKE ? OR n.content LIKE ?)'); }
  if (c !== undefined) { where.push('n.favorite = ?'); }
  if (d) { where.push('n.notebook_id = ?'); }
  if (e) { where.push('nt.done = 0'); }
  if (f !== undefined) { where.push('n.remind_at IS NOT NULL'); }
  query += ' WHERE ' + where.join(' AND ');
  return db.prepare(query).all() as Note[];
}
"""
_d3 = IP.extract_all_chunks("src/server/notes.repo.ts", _six, "typescript")
_l3 = next((x for x in _d3["db_impact"] if "findAll" in x), "")
ok("n.archived = 0" in _l3,
   "the SECOND condition of the initial array is not lost", _l3[:130])
for _cond in ("nt.tag_id = ?", "n.favorite = ?", "n.notebook_id = ?",
              "nt.done = 0", "n.remind_at IS NOT NULL"):
    ok(_cond in _l3, f"and `{_cond}` goes in")
ok("…(+" not in _l3, "nine conditions fit without trimming")
# And if it really has to be trimmed, it is said.
_many_conds = ("export function f(): Note[] {\n"
               "  const where: string[] = ['SELECT'];\n"
               + "".join(f"  where.push('c{_i} = ?');\n" for _i in range(20))
               + "  return db.prepare('SELECT * FROM notes').all() as Note[];\n}\n")
_d4 = IP.extract_all_chunks("x.ts", _many_conds, "typescript")
_l4 = next((x for x in _d4["db_impact"] if "DB_READ" in x), "")
ok("…(+" in _l4 and "condiciones)" in _l4,
   "and if it is trimmed, the line SAYS so", _l4[-60:])

print("\n[11] The marks cannot break a table")
ok(M._pegar_marca("| a | b | c |", "⚠️ OJO") == "| a | b | c ⚠️ OJO |",
   "in a row, the mark goes INSIDE the last cell")
ok(M._pegar_marca("- texto", "⚠️ OJO") == "- texto  ⚠️ OJO",
   "outside a table, at the end of the line")
ok("\\|" in M._pegar_marca("| x | y |", "⚠️ con | tubería"),
   "and a pipe inside the mark is escaped")

print("\n[12] A truncation cannot be silent")
# CONVENTIONS ended at "- Se pas". There was handling for the EMPTY answer
# (finish=length, content=None) but not for the CUT one: finish=length WITH
# text was returned as is, mid-word and without saying so. Also verified live
# by forcing max_tokens: it retries at 3x and, if still cut, adds the notice
# (log SUMMARIZER_CORTADO / SUMMARIZER_CORTADO_2).
_src_sum = inspect.getsource(M.summarize_with_api_async)
ok('_fin_len == "length"' in _src_sum,
   "it checks finish_reason=='length' besides the empty case")
ok("RESPUESTA CORTADA POR PRESUPUESTO" in _src_sum,
   "and if it is still cut after the retry, it says so")
_i_cut = _src_sum.find('_fin_len == "length"')
_i_cap = _src_sum.find("_HARD_MAX")
ok(_i_cut != -1 and _i_cap != -1 and _i_cut < _i_cap,
   "the check goes before the size cap, not after")

print("\n[13] The data lives in the body of ANOTHER symbol")
# `hasReminder` is a parameter and `remind_at` a column: they have no body of
# their own to rescue, but the filter SQL is inside `findAll`. Without this,
# that body arriving depended on the model naming `findAll` in its prose.
_src_macro2 = inspect.getsource(M.analyze_feature)
ok("_duenos_de(" in _src_macro2,
   "orphan symbols are resolved to the function that contains them")
ok("su lógica vive en" in _src_macro2,
   "and the answer says whose body it attaches")
ok("_rescue_bodies(" in inspect.getsource(M.analyze_feature),
   "whose body is rescued like any other")

print("\n[14] The rescue order is budget, not aesthetics")
# `_rescue_bodies` spends a character cap walking the list: what does not fit
# drops without noise. Putting the denied ones first threw away findAll's body
# —the one that carried the remind_at filter— to fit symbols that only had to
# be denied.
_src_macro = inspect.getsource(M.analyze_feature)
_order = _src_macro[_src_macro.find("_todos_simb = list("):][:200]
ok(_order.find("_simb_render") < _order.find("_simb_negados"),
   "the symbols with a rendered body go BEFORE the only-denied ones",
   _order.split("\n")[1].strip() if "\n" in _order else _order[:80])

print("\n[15] The literal DDL is built before synthesising")
# The order matters: if it is computed again AFTER launching the summarizer,
# the model does not see it and can deny what the block proves.
src = inspect.getsource(M._search_novus_knowledge_inner)
i_block = src.find("_bloque_esquema(")
i_sum = src.find("summarize_with_api_async(")
ok(i_block != -1, "the inner calls _bloque_esquema")
ok(i_block != -1 and i_sum != -1 and i_block < i_sum,
   "and it does so BEFORE launching the synthesis",
   f"bloque@{i_block} < summarizer@{i_sum}")
ok("[DDL LITERAL]" in src and "PROHIBIDO declararla ausente" in src,
   "the DDL enters the context marked as fact, not as material")

print("\n" + "=" * 60)
if failures:
    print(f"❌ {len(failures)} FAILURES")
    for f in failures:
        print("  •", f)
    sys.exit(1)
print("✅ NEITHER FALSE WARNINGS NOR PROSE CONTRADICTING THE INDEX")
