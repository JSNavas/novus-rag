#!/usr/bin/env python3
"""
Una respuesta no puede contradecirse a si misma, ni desacreditarse sola.

Los dos fallos, reportados por el usuario tras usar `analyze_feature` sobre
notes-app y reproducidos aqui:

  1. AVISO FALSO. La cabecera decia "⚠️ Sin coincidencias para 'persistence' —
     lo que sigue es el contexto mas cercano, NO la feature pedida" sobre un
     informe que SI traia la feature entera. Se disparaba por una palabra con
     la que se DESCRIBE un sistema, no con la que se nombra. Un desmentido
     falso en la cabecera desacredita una respuesta buena, y la proxima vez el
     aviso de verdad tampoco se lee.

  2. LA PROSA CONTRADICE AL INDICE. ARCHITECTURE afirmo "sin evidencia de su
     existencia en el RAG actual" de `setReminder` —que esta en 8 chunks de
     ese mismo indice y rama— y la matriz dijo "requiere nueva migracion"
     mientras el bloque DDL de la MISMA respuesta listaba
     `remind_at TEXT [migracion]`. El agente lee la prosa, no el apendice.

Correr: ./venv_v9/bin/python test_contradictions.py
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo raiz
_BROAD_ERRORS = (Exception,)   # dependencias opcionales (gramaticas): cualquier fallo = skip
try:
    import novus_mcp as M
except _BROAD_ERRORS as _exc:
    import pytest
    pytest.skip(f"novus_mcp no importa en este entorno ({_exc})", allow_module_level=True)

fallos = []


def ok(cond, nombre, detalle=""):
    print(f"  {'✅' if cond else '❌'} {nombre}")
    if detalle:
        print(f"      {detalle}")
    if not cond:
        fallos.append(nombre)


print("\n[1] Que una palabra sea generica no es un hueco del indice")
# El vocabulario con el que se DESCRIBE un sistema no es un nombre del codigo.
for palabra in ("persistence", "persistencia", "architecture", "layer",
                "implementation", "workflow", "backend", "frontend"):
    ok(palabra in M._KW_GENERICAS, f"'{palabra}' no cuenta como keyword")
# Y las que SI nombran algo tienen que seguir contando.
for palabra in ("reminder", "template", "trash", "notebook"):
    ok(palabra not in M._KW_GENERICAS, f"'{palabra}' sigue siendo una keyword")

print("\n[2] Marcas de ausencia: solo las inequivocas")
casos = [
    # (linea, es_una_negacion_del_indice)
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
for linea, esperado in casos:
    got = bool(M._RE_AUSENCIA.search(linea))
    ok(got == esperado,
       f"{'niega' if esperado else 'NO niega'}: {linea[:58]}…")

print("\n[3] De una negación se extrae el símbolo, y solo de ahí")
texto = """## ARCHITECTURE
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
negados = M._simbolos_negados(texto)
ok("setReminder" in negados and "hasReminder" in negados,
   "coge los dos símbolos de la línea que niega", f"{negados}")
ok("findAll" not in negados, "no coge un símbolo de una línea que no niega")
ok("null" not in negados, "no coge el `null` del 'si no existe'")
ok("dentroDelFence" not in negados, "ignora lo que hay dentro de un fence")
ok("yaProbado" not in negados,
   "no se desmiente dentro de CUERPOS LITERALES: ahí está la prueba")

print("\n[4] El desmentido va en la línea, no en una nota al pie")
salida = M._desmentir_ausencias(
    texto, {"setReminder": "SÍ está indexado — su cuerpo literal va al final "
                            "de esta misma respuesta, en 📎 CUERPOS LITERALES"})
lineas = salida.split("\n")
_neg = next(ln for ln in lineas if "no aparecen en ningún chunk" in ln)
ok("DESMENTIDO POR EL ÍNDICE" in _neg,
   "la línea que niega queda marcada en el sitio")
ok("`setReminder`" in _neg.split("DESMENTIDO")[1],
   "y nombra el símbolo desmentido")
ok("CUERPOS LITERALES" in _neg.split("DESMENTIDO")[1],
   "y dice dónde está la prueba")
_sana = next(ln for ln in lineas if "Nada que objetar" in ln)
ok("DESMENTIDO" not in _sana, "una línea correcta no se toca")
ok("DESMENTIDO" not in salida.split("📎 CUERPOS LITERALES")[1],
   "el bloque literal sale intacto")
# Solo se desmiente lo que el índice respalda: hasReminder no se pasó como
# desmentido (no se pudo rescatar su cuerpo), así que no se le nombra.
ok("`hasReminder`" not in _neg.split("DESMENTIDO")[1],
   "no se desmiente lo que no se ha podido probar")

print("\n[5] Sin símbolos probados no se toca nada")
ok(M._desmentir_ausencias(texto, {}) == texto,
   "sin desmentidos, el texto sale igual")

print("\n[6] Un bloque literal a media sección no se traga la prosa")
# El recorte "a mitad de frase" que reporto el usuario: la extraccion asumia
# que un bloque literal SIEMPRE cierra la seccion, asi que se llevaba todo lo
# que viniera detras. Con el bloque pronto, CONVENTIONS quedaba en el primer
# bullet y nada mas.
MARCAS = ("\n### 🗄️ ESQUEMA Y ESCRITURAS",
          "\n### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN",
          "\n### 🔏 SUPERFICIE DE LOS FICHEROS")


def extraer(cleaned):
    """Replica el bucle de la macro con el corte real de novus_mcp."""
    bloques = {}
    for marca in MARCAS:
        while marca in cleaned:
            i = cleaned.index(marca)
            j = len(cleaned)
            for otra in MARCAS:
                k = cleaned.find(otra, i + 1)
                if k != -1:
                    j = min(j, k)
            for m in M._RE_FIN_BLOQUE.finditer(cleaned, i + 1):
                if not any(cleaned.startswith(o.lstrip("\n"), m.start() + 1)
                           for o in MARCAS):
                    j = min(j, m.start())
                    break
            bloques[marca] = cleaned[i:j].rstrip()
            cleaned = (cleaned[:i] + cleaned[j:]).rstrip()
    return cleaned, bloques


_sec = """### 📐 CONVENTIONS

- **Persistencia de fecha (remindAt)**

### 🔏 SUPERFICIE DE LOS FICHEROS
  src/shared/note.ts: Note, NoteInput

### Naming
- `only` + sustantivo: `onlyWithReminder`, `onlyFavorites`
- Fechas ISO 8601 camelCase; columnas snake_case; mapeo en `mapRowToNote`
"""
_resto, _bl = extraer(_sec)
_sup = _bl["\n### 🔏 SUPERFICIE DE LOS FICHEROS"]
ok("onlyWithReminder" in _resto and "mapRowToNote" in _resto,
   "la prosa de DESPUÉS del bloque sigue en la sección")
ok("note.ts: Note, NoteInput" in _sup, "y el bloque se extrae entero")
ok("onlyWithReminder" not in _sup, "sin arrastrar la prosa al bloque común")
_sec2 = _sec.replace("### Naming", "## OTRA SECCIÓN")
ok("onlyWithReminder" in extraer(_sec2)[0],
   "lo mismo si lo que sigue es un encabezado de nivel 2")
_sec3 = """### 📐 X

- algo

### 🔏 SUPERFICIE DE LOS FICHEROS
  a.ts: A
"""
ok("a.ts: A" in extraer(_sec3)[1]["\n### 🔏 SUPERFICIE DE LOS FICHEROS"],
   "y un bloque que SÍ cierra la sección se sigue extrayendo entero")

print("\n[7] Una firma recortada no puede parecer entera")
# El extractor de contratos cortaba a 5 parametros SIN MARCA: `findAll` tiene
# 6 y se publicaba con 5, perdiendo justo `hasReminder`. El cuerpo literal, en
# otra seccion de la misma respuesta, si lo traia.
import index_project as IP

_seis = ("export function findAll(tagId?: string, search?: string, "
         "favorite?: boolean, notebookId?: string, pendingTasks?: boolean, "
         "hasReminder?: boolean): Note[] { return []; }\n")
_c = IP.extract_all_chunks("src/server/notes.repo.ts", _seis, "typescript")
_firma = next((x for x in _c["contracts"] if "findAll" in x), "")
ok("hasReminder" in _firma, "el 6º parámetro ya no se pierde", _firma[:120])

_muchos = ("export function f(" +
           ", ".join(f"p{i}: string" for i in range(16)) +
           "): void {}\n")
_c2 = IP.extract_all_chunks("x.ts", _muchos, "typescript")
_f2 = next((x for x in _c2["contracts"] if "Method f(" in x), "")
ok("params)" in _f2 and "…(+" in _f2,
   "y si de verdad hay que recortar, se DICE", _f2[-60:])

_react = ("export function NoteList({ notes, notebooks, onUpdate }: Props)"
          " { return null; }\n")
_c3 = IP.extract_all_chunks("src/client/components/NoteList.tsx", _react,
                            "typescript")
_f3 = next((x for x in _c3["contracts"] if "NoteList" in x), "")
ok("notes" in _f3 and "onUpdate" in _f3,
   "y las props desestructuradas tampoco: un componente no recibe nada",
   _f3.split("[")[0].strip())
_c4 = IP.extract_all_chunks("x.ts", "export function ping(): void {}\n",
                            "typescript")
ok("ping()" in next((x for x in _c4["contracts"] if "ping" in x), ""),
   "una función sin parámetros sigue publicándose sin parámetros")

print("\n[8] La superficie no puede desmentir al cuerpo")
_cuerpos = {"findAll": {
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
_rec = M._reconciliar_superficie(_sup, _cuerpos)
_l_mala = next(ln for ln in _rec.split("\n")
               if "findAll(tagId" in ln)
ok("FIRMA INCOMPLETA" in _l_mala, "la firma que discrepa queda marcada")
ok("hasReminder" in _l_mala, "y se da la real, sacada del cuerpo")
_l_homo = next(ln for ln in _rec.split("\n") if "findAll() -> Tag" in ln)
ok("FIRMA INCOMPLETA" not in _l_homo,
   "un homónimo de OTRO fichero no se toca")
_l_ok = next(ln for ln in _rec.split("\n") if "create(" in ln)
ok("FIRMA INCOMPLETA" not in _l_ok, "una firma sin cuerpo que cotejar tampoco")
_igual = {"findAll": {"path": "src/server/tags.repo.ts", "line": 1,
                      "text": "function findAll(): Tag[] {\n return [];\n}"}}
ok("FIRMA INCOMPLETA" not in M._reconciliar_superficie(_sup, _igual),
   "si coinciden, no se marca nada")
ok(M._params_de("findAll(a: string, b?: number) -> X", "findAll") == ["a", "b"],
   "los parámetros se leen sin tipos ni interrogantes")
ok(M._params_de("otra(a) -> X", "findAll") is None,
   "y no se confunde de símbolo")

# La corrección no puede depender del presupuesto del rescate: `findAll` se
# corrigió y `fetchNotes`, con el MISMO recorte, no, porque su cuerpo no cupo.
# Las firmas reales se piden al índice.
_sin_cuerpo = M._reconciliar_superficie(
    _sup, {}, {("src/server/notes.repo.ts", "findAll"):
               ["tagId", "search", "favorite", "hasReminder"]})
_l = next(ln for ln in _sin_cuerpo.split("\n") if "findAll(tagId" in ln)
ok("FIRMA INCOMPLETA" in _l and "hasReminder" in _l,
   "se corrige también sin cuerpo rescatado, con la firma del índice")
ok("FIRMA INCOMPLETA" not in next(
       ln for ln in _sin_cuerpo.split("\n") if "findAll() -> Tag" in ln),
   "y el homónimo de otro fichero sigue intacto")

print("\n[9] Un puntero sin literal detrás es peor que un hueco")
# Medido por el usuario: SNIPPETS escribió "`filter`: [CUERPO LITERAL →
# notes.repo.ts:335]" y la 335 es `setReminder`. Ningún chunk del índice
# declara `filter`, así que el puntero lo inventó el modelo copiando el
# formato. Quien lo sigue se lleva el cuerpo equivocado creyéndolo suyo.
_usados_ok = {"setReminder": {"path": "src/server/notes.repo.ts", "line": 335,
                              "text": "function setReminder() {}"}}
_con_falso = ("- `filter`: [CUERPO LITERAL → src/server/notes.repo.ts:335, "
              "código en 📎 CUERPOS LITERALES]\n"
              "- `setReminder`: [CUERPO LITERAL → src/server/notes.repo.ts:335, "
              "código en 📎 CUERPOS LITERALES]\n")
_val = M._validar_punteros(_con_falso, _usados_ok)
# V11.9.91 — ESTE CASO CAMBIA DE SIGNO, y lo cambia una medición. Hasta aquí
# se daba por bueno el puntero de `filter` porque el par path:line existía en
# la respuesta; el usuario lo volvió a encontrar en la corrida de V11.9.90 y
# tenía razón: la :335 es `setReminder`, el cuerpo del filtro es `findAll` @
# :7, y ningún chunk del índice declara `filter`. Que el par exista solo
# prueba que es el cuerpo de OTRO símbolo — es el mismo agujero de siempre
# visto desde el otro lado. Un símbolo nombrado que no es de esta respuesta
# invalida su puntero; el del símbolo que sí lo es se respeta.
ok(_val.count("PUNTERO DESCARTADO") == 1,
   "el puntero de un símbolo ajeno a la respuesta se descarta aunque el par exista")
ok("DESCARTADO" not in next(ln for ln in _val.split("\n") if "`setReminder`" in ln),
   "y el del símbolo que sí es de la respuesta se respeta")
_val2 = M._validar_punteros(
    "- `filter`: [CUERPO LITERAL → src/server/notes.repo.ts:999, "
    "código en 📎 CUERPOS LITERALES]\n", _usados_ok)
ok("PUNTERO DESCARTADO" in _val2 and "999" in _val2,
   "uno que apunta a otro sitio se descarta y se dice a dónde apuntaba")
ok(M._validar_punteros("sin punteros aquí", {}) == "sin punteros aquí",
   "un texto sin punteros sale igual")
ok(M._simbolos_apuntados(_con_falso) == ["filter", "setReminder"],
   "y los símbolos apuntados se recogen para intentar rescatar su cuerpo")

print("\n[9-bis] El desmentido no puede depender de cómo redacte el modelo")
# Reportado por el usuario: tres GAPs falsos sobre `hasReminder` —la palabra
# de su consulta— pasaron sin marcar mientras el de `remind_at`, justo al
# lado, sí se marcó. La causa no era una regresión: el mecanismo dependía de
# acertar la frase y de que el símbolo fuera entre backticks, y el modelo
# redacta distinto en cada llamada. Un GAP falso sin marcar hace que el
# agente reimplemente lo que ya existe.
_pr = {"hasReminder": "SÍ está en el índice: 5 chunks en notes.repo.ts"}
_frases = [
    ("Filtro hasReminder: sin símbolo en contexto", True, "sin símbolo, sin backticks"),
    ("filtro hasReminder NO ENCONTRADO en contexto", True, "NO ENCONTRADO"),
    ("hasReminder: sin ocurrencias en el contexto. NO_DATA.", True, "sin ocurrencias"),
    ("`hasReminder` no está confirmado en el índice", True, "no está confirmado"),
    (("**Sin chunk en contexto:** `hasReminder` no aparece en ningún chunk. "
      "Lanzar `search_novus_knowledge` con type_filter='db_impact'."), True,
     "el remedio nombra db_impact, pero la afirmación es falsa igual"),
    # Y lo que NO se debe desmentir: una ausencia ACOTADA puede ser cierta.
    ("- `hasReminder`: no aparece en el DDL ni en DB_IMPACT. No es columna.",
     False, "es verdad: es un parámetro, no una columna"),
    ("Campo remindAt está en community 1 pero hasReminder no aparece ahí",
     False, "acotada a una community"),
    ("El handler devuelve 404 si la nota no existe", False, "ni siquiera niega"),
]
for _t, _esp, _por in _frases:
    _got = "DESMENTIDO" in M._desmentir_ausencias(_t, _pr)
    ok(_got == _esp, f"{'marca' if _esp else 'NO marca'}: {_por}", _t[:70])
# Y los símbolos de la propia consulta entran siempre a probarse.
_src_m = inspect.getsource(M.analyze_feature)
ok("_simb_query" in _src_m and "feature_name" in _src_m.split("_simb_query")[1][:200],
   "los símbolos del feature_name se prueban aunque el modelo no los cite")

# Y el enganche al bloque de literales: solo el ENCABEZADO, no una mención.
# La nota de SNIPPETS dice "(punteros a 📎 CUERPOS LITERALES)" al principio;
# con `"CUERPOS LITERALES" in linea` eso desactivaba el marcado para TODO lo
# que viniera después. De ahí que un GAP falso se marcara arriba y el mismo,
# más abajo, pasara limpio.
_doc = ("## SNIPPETS\n"
        "_Las firmas vienen del índice (punteros a 📎 CUERPOS LITERALES)._\n"
        "- `hasReminder`: no aparece en el contexto.\n"
        "\n### 📎 CUERPOS LITERALES\n"
        "`hasReminder` no aparece en el contexto\n")
_out = M._desmentir_ausencias(_doc, _pr).split("\n")
ok("DESMENTIDO" in next(x for x in _out if x.startswith("- `hasReminder`")),
   "una MENCIÓN del bloque no desactiva el marcado de lo que sigue")
ok("DESMENTIDO" not in _out[-2],
   "pero dentro del bloque de verdad no se desmiente: ahí está la prueba")

print("\n[10] Un cuerpo solo se sustituye dentro de un fence")
# El texto pegado que reportó el usuario: la sustitución va de la llave de
# apertura a su pareja, y en PROSA eso no delimita nada. Se llevó el texto de
# en medio y dejó "no está enSolo se conoce la llamada".
_lit = {"create": {"path": "src/server/notes.repo.ts", "line": 68,
                   "text": "function create(input: NoteInput): Note {\n  return x;\n}"}}
_prosa = "`repo.create` no está en {contexto} Solo se conoce la llamada.\n"
ok(M._body_to_pointer(_prosa, _lit, "📎") == _prosa,
   "la prosa con llaves no se toca")
_fence = ("```ts\nfunction create(input: NoteInput): Note {\n"
          "  return inventado;\n}\n```\n")
_sub = M._body_to_pointer(_fence, _lit, "📎 CUERPOS LITERALES")
ok("CUERPO LITERAL →" in _sub and "inventado" not in _sub,
   "y el cuerpo redactado dentro de un fence sí se sustituye")

print("\n[10-bis] Un cuerpo que NO viene del índice no puede parecer que sí")
# Lo que paró el despliegue: SNIPPETS traía el cuerpo de `update` en un fence
# ```ts bajo el caveat "los cuerpos de esta sección vienen del índice", escrito
# por el modelo y ADEMÁS roto —un objeto literal sin comas, que no compila—.
# `update` no estaba en CUERPOS LITERALES. Código inventado con sello de
# autenticidad, en la pieza que la feature tiene que tocar.
_snip = ("### 📦 SNIPPETS\n"
         "```ts\nfunction update(id: string): Note {\n"
         "  return { id title }\n}\n```\n"
         "```ts\nfunction setReminder(id: string): Note {\n  return x;\n}\n```\n")
_marc = M._marcar_cuerpos_del_llm(_snip, {"setReminder": {}}, "📎 CUERPOS LITERALES")
_ls = _marc.split("\n")
ok(any("CÓDIGO DEL MODELO" in x and "`update`" in x for x in _ls),
   "el cuerpo sin respaldo queda marcado")
# Y `setReminder` TAMBIÉN se marca aquí, aunque esté en el mapa: su fence no
# lleva puntero. Ver [10-ter] — estar en el mapa no prueba nada, la
# sustitución puede no haberse hecho. Este assert afirmaba lo contrario
# mientras ese era el contrato, y lo cazó el propio test al cambiarlo.
ok(any("CÓDIGO DEL MODELO" in x and "`setReminder`" in x for x in _ls),
   "y el que está en el mapa pero sin puntero, también")
ok(M._marcar_cuerpos_del_llm(_snip, {"setReminder": {}}, "📎").count("```") == 4,
   "sin tocar los fences")
# `if (x) {` encaja con el patrón de declaración y NO es un símbolo: el aviso
# llegó a salir sobre un `if`.
ok(M._declared_symbol("if (x) {\n  y();\n}") is None,
   "una palabra clave no es un símbolo declarado")
ok(M._declared_symbol("function update(a) {\n}") == "update",
   "pero una función sí")
# Cada subquery marca con SU mapa, y el rescate de la macro llega después:
# `findAll` salía marcado como inventado y con su cuerpo literal al final.
_con_aviso = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `findAll` no está…]**\n"
              "```ts\nfunction findAll() {\n"
              "  [CUERPO LITERAL → notes.repo.ts:7, código en 📎]\n}\n```\n")
ok("CÓDIGO DEL MODELO" not in M._quitar_avisos_respaldados(
       _con_aviso, {"findAll": {}}),
   "la macro retira el aviso cuando el cuerpo SÍ se sustituyó")
_sin_ptr = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `findAll` no está…]**\n"
            "```ts\nfunction findAll() { return []; }\n```\n")
ok("CÓDIGO DEL MODELO" in M._quitar_avisos_respaldados(_sin_ptr, {"otro": {}}),
   "y lo deja si no hay puntero NI literal en otra parte")

print("\n[10-ter] La ÚNICA prueba de procedencia es el puntero")
# Tres escapes seguidos, los tres por confiar en algo que no es la prueba:
#   · un FRAGMENTO (`if (x) { … }`) no se marcaba porque no se puede parsear
#     como declaración — y así es como el modelo enseña media validación.
#   · estar en el mapa de literales se tomaba por "ya sustituido", pero la
#     sustitución se salta a propósito si las llaves no cuadran: el fence
#     seguía siendo del LLM y salía sin marca (`handleSubmit`).
#   · y la macro quitaba el aviso por tener el literal en otra parte, aunque
#     el cuerpo mostrado siguiera siendo inventado (`fetchNotes`,`updateNote`).
_frag = "### SNIPPETS\n```ts\n  if (x !== undefined) {\n    y();\n  }\n```\n"
ok("CÓDIGO DEL MODELO" in M._marcar_cuerpos_del_llm(_frag, {}, "📎"),
   "un fragmento sin declaración también se marca")
_en_mapa = "```ts\nfunction handleSubmit(e) {\n  return 1;\n}\n```\n"
ok("CÓDIGO DEL MODELO" in M._marcar_cuerpos_del_llm(
       _en_mapa, {"handleSubmit": {}}, "📎"),
   "estar en el mapa NO basta: sin puntero, se marca igual")
_con_ptr = ("```ts\nfunction handleSubmit(e) {\n"
            "  [CUERPO LITERAL → a.ts:1, código en 📎]\n}\n```\n")
ok("CÓDIGO DEL MODELO" not in M._marcar_cuerpos_del_llm(_con_ptr, {}, "📎"),
   "y con puntero no se marca, aunque el mapa venga vacío")
_u = {"fetchNotes": {"path": "src/client/api/notes.ts", "line": 20}}
_av = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `fetchNotes` no está…]**\n"
       "```ts\nasync function fetchNotes(a) {\n  return 1;\n}\n```\n")
_r = M._quitar_avisos_respaldados(_av, _u)
ok("SÍ está en el índice" in _r and "notes.ts:20" in _r,
   "si el literal existe pero no se sustituyó, el aviso dice dónde está")
ok("CÓDIGO DEL MODELO" not in M._quitar_avisos_respaldados(
       _av.replace("return 1;", "[CUERPO LITERAL → a.ts:1, código en 📎]"), _u),
   "y si sí se sustituyó, el aviso desaparece")

print("\n[10-quater] La cabecera distingue dos builds")
# Con el número de versión congelado entre arreglos, dos corridas con código
# distinto salían con la misma cabecera y no se podían comparar pasadas.
ok(hasattr(M, "NOVUS_BUILD") and len(M.NOVUS_BUILD) == 7,
   "hay huella de build de 7 chars", M.NOVUS_BUILD)
ok(M.NOVUS_VER.startswith(M.NOVUS_RAG_VERSION + "+"),
   "y la versión la lleva pegada", M.NOVUS_VER)
ok("NOVUS_VER" in inspect.getsource(M.analyze_feature),
   "la cabecera de analyze_feature la usa")

print("\n[10-quinquies] La firma publicada no puede CAMBIAR el tipo")
# `[^\\[]*` paraba antes del ` [src/server/x.ts]` del final del chunk, pero
# paraba tambien en el `[` de un array: `-> Tag[]` se publicaba `-> Tag` y
# `Note { … tags: Tag[]; … }` se quedaba en `tags: Tag`, perdiendo el resto
# de la interfaz. No es una firma incompleta, es una FIRMA FALSA: quien lee
# `findAll() -> Tag` escribe `const tag = findAll()` y rompe. El índice tenía
# el tipo entero; se perdía al renderizar.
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
_todas = [f for fs in _pf.values() for f in fs]
ok(any(f.endswith("-> Tag[]") for f in _todas),
   "un array conserva sus corchetes", next(iter(_todas)))
ok(any("Promise<Note[]>" in f for f in _todas), "y un genérico su cierre")
ok(any("tasks: NoteTask[] }" in f for f in _todas),
   "y la interfaz entera, no hasta el primer array")
ok(not any("src/server" in f or "src/shared" in f for f in _todas),
   "sin arrastrar el path del final, que era lo que el patrón quería evitar")

print("\n[10-sexies] Una lista de 'no recuperado' no puede mentir")
_u2 = {"setReminder": {}, "validateRemindAt": {}}
_l1 = M._limpiar_no_recuperado(
    "- `setReminder`, `validateRemindAt`, `filter`: CUERPO NO RECUPERADO.", _u2)
ok("CORRECCIÓN" in _l1 and "`filter`" not in _l1.split("CORRECCIÓN")[1],
   "si parte de la lista sí está, se corrige nombrando solo esos")
# Tres marcadores en una línea para un solo hecho, con un nombre repetido y
# el verbo en singular para una lista: ruido que gasta la credibilidad de las
# marcas que sí dicen algo.
_l1b = M._limpiar_no_recuperado(
    "- `setReminder`, `validateRemindAt`, `setReminder`: CUERPO NO RECUPERADO.",
    _u2)
ok(_l1b.split("CUERPO DISPONIBLE")[1].count("`setReminder`") == 1,
   "sin repetir un nombre que aparece dos veces en la línea")
ok(" están" in _l1b, "y concordando en plural")
ok(" está" in M._limpiar_no_recuperado(
       "- `setReminder`: CUERPO NO RECUPERADO.", {"setReminder": {}}),
   "o en singular, según toque")
_ya = ("- `setReminder`: CUERPO NO RECUPERADO.  ⚠️ **[DESMENTIDO POR EL ÍNDICE: "
       "`setReminder` …]**")
ok(M._limpiar_no_recuperado(_ya, _u2) == _ya,
   "y si el desmentido ya corrigió la línea, no se apila una segunda marca")
_l2 = M._limpiar_no_recuperado("- `setReminder`: CUERPO NO RECUPERADO.", _u2)
ok("CUERPO DISPONIBLE" in _l2,
   "si están todos, la línea se sustituye por el hecho")
ok(M._limpiar_no_recuperado("- `filter`: CUERPO NO RECUPERADO.", _u2)
   == "- `filter`: CUERPO NO RECUPERADO.",
   "y si de verdad no está, no se toca")

print("\n[10-septies] Un tipo anidado no se desmonta")
# La regex por línea capturaba `tags: Array<{` y metía las líneas internas
# (`name`, `createdAt`) como campos sueltos de la interfaz, perdiendo el `}>`
# y el resto. La firma publicada quedaba mal formada y mentía sobre la forma
# del tipo.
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
   "el tipo anidado sale entero, con su cierre", _f5[:110])
ok("tasks: NoteTask[] }" in _f5, "y los campos de después no se pierden")
ok(_f5.count("name: string") == 1,
   "sin colar los campos internos como campos de la interfaz")

print("\n[10-octies] Un título escrito dos veces es un bug esperando")
# V11.9.85 renombró el bloque a "ESQUEMA, ESCRITURAS Y LECTURAS" y dejó la
# tupla del deduplicador con el nombre viejo: dejó de reconocerlo, el bloque
# salió 3 veces —uno por subquery— y la respuesta pasó de 49 KB a 68 KB hasta
# rebotar en el límite de tool del cliente. Y como el apéndice va al FINAL,
# lo que se perdió al truncar fueron los cuerpos literales: el salto a
# `findById` "desapareció" sin que nadie lo hubiera tocado.
_src_mac = inspect.getsource(M.analyze_feature)
ok("_CAB_ESQUEMA" in _src_mac and "_CAB_RUTAS" in _src_mac,
   "el deduplicador usa las MISMAS constantes que emiten los títulos")
# Cada bloque se emite desde su propia función: el de esquema vive aparte
# (`_bloque_esquema`) porque se calcula ANTES de la síntesis.
_src_inner = inspect.getsource(M._search_novus_knowledge_inner)
_src_esq = inspect.getsource(M._bloque_esquema)
for _const, _src, _n in (("_CAB_ESQUEMA", _src_esq, "esquema"),
                         ("_CAB_RUTAS", _src_inner, "rutas"),
                         ("_CAB_SUPERFICIE", _src_inner, "superficie")):
    ok("{" + _const + "}" in _src,
       f"y el bloque de {_n} se emite con la constante, no con el literal")
# Y ningún sitio escribe el título a mano: eso es lo que se desincronizó.
_mod = inspect.getsource(M)
ok(_mod.count('"### 🗄️ ESQUEMA') == 1,
   "el título literal aparece UNA vez: la definición de la constante")
ok(M._CAB_ESQUEMA.startswith("### "),
   "los títulos son encabezados markdown", M._CAB_ESQUEMA)

print("\n[10-nonies-a] La identidad de un cuerpo es nombre+fichero")
# El salto "no se disparaba": lo que pasaba es que un homónimo lo tapaba. Si
# ya había un `findById` de notebooks.repo.ts traído por su cuenta, el de
# notes.repo.ts —el que llama `setReminder` y el que decide el 404— no se
# pedía nunca, porque el filtro saltaba cualquier `nombre in usados`.
_src_salto = inspect.getsource(M._cuerpos_de_llamadas)
ok('_ya.get("path")' in _src_salto,
   "el salto compara el PATH, no solo el nombre")
# Sin contar los comentarios: ahí `_c in usados` sigue citado a propósito,
# explicando el bug que se arregló.
_codigo_salto = "\n".join(
    l for l in _src_salto.split("\n") if not l.strip().startswith("#"))
ok("_c in usados" not in _codigo_salto,
   "y ya no salta por nombre a secas")
_src_mac2 = inspect.getsource(M.analyze_feature)
ok("_prev.get(\"path\")" in _src_mac2 or "_prev.get('path')" in _src_mac2,
   "y al fusionar, un homónimo de otro fichero no pisa al anterior")
ok("_por_llamada" in _src_mac2,
   "los traídos por llamada van marcados como tales")

print("\n[10-nonies] Las lecturas de la BD")
# Un `uses_db` que exigía una ESCRITURA dejaba fuera el fichero entero cuando
# el repositorio solo lee. Y el WHERE construido en runtime —medio repo
# real— publicaba un chunk de lectura SIN WHERE, que es justo el dato.
_solo_lectura = """export function findById(id: string): Note | null {
  const row = db.prepare('SELECT * FROM notes WHERE id = ? AND archived = 0').get(id);
  return row ? mapRowToNote(row) : null;
}
"""
_d1 = IP.extract_all_chunks("src/server/ro.repo.ts", _solo_lectura, "typescript")
ok(any("DB_READ: findById" in x and "archived = 0" in x
       for x in _d1["db_impact"]),
   "un fichero que SOLO lee también emite su contrato")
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
   "y un WHERE armado en runtime se recoge igual", _l2[:120])
ok("n.deleted_at IS NULL" in _l2, "incluido el array inicial de condiciones")

# UN WHERE PARCIAL INVIERTE EL CONTRATO. El array inicial compartía regex con
# el `.push` y esa solo captura UN literal, así que de
# `['n.deleted_at IS NULL', 'n.archived = 0']` entraba la primera y se perdía
# la segunda: la línea afirmaba que `findAll` SÍ devuelve archivadas. Más un
# tope de 3 que recortaba en silencio. En un contrato de lectura —cuyo valor
# entero es qué filas NO devuelve— eso es peor que no emitir la línea.
_seis = """export function findAll(a?: string, b?: string, c?: boolean,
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
_d3 = IP.extract_all_chunks("src/server/notes.repo.ts", _seis, "typescript")
_l3 = next((x for x in _d3["db_impact"] if "findAll" in x), "")
ok("n.archived = 0" in _l3,
   "la SEGUNDA condición del array inicial no se pierde", _l3[:130])
for _c3 in ("nt.tag_id = ?", "n.favorite = ?", "n.notebook_id = ?",
            "nt.done = 0", "n.remind_at IS NOT NULL"):
    ok(_c3 in _l3, f"y entra `{_c3}`")
ok("…(+" not in _l3, "nueve condiciones caben sin recortar")
# Y si de verdad hay que recortar, se dice.
_muchas = ("export function f(): Note[] {\n"
           "  const where: string[] = ['SELECT'];\n"
           + "".join(f"  where.push('c{_i} = ?');\n" for _i in range(20))
           + "  return db.prepare('SELECT * FROM notes').all() as Note[];\n}\n")
_d4 = IP.extract_all_chunks("x.ts", _muchas, "typescript")
_l4 = next((x for x in _d4["db_impact"] if "DB_READ" in x), "")
ok("…(+" in _l4 and "condiciones)" in _l4,
   "y si se recorta, la línea lo DICE", _l4[-60:])

print("\n[11] Las marcas no pueden romper una tabla")
ok(M._pegar_marca("| a | b | c |", "⚠️ OJO") == "| a | b | c ⚠️ OJO |",
   "en una fila, la marca va DENTRO de la última celda")
ok(M._pegar_marca("- texto", "⚠️ OJO") == "- texto  ⚠️ OJO",
   "fuera de una tabla, al final de la línea")
ok("\\|" in M._pegar_marca("| x | y |", "⚠️ con | tubería"),
   "y una tubería dentro de la marca se escapa")

print("\n[12] Un truncado no puede ser silencioso")
# CONVENTIONS acababa en "- Se pas". Habia tratamiento para la respuesta
# VACIA (finish=length, content=None) pero no para la CORTADA: finish=length
# CON texto se devolvia tal cual, a media palabra y sin decirlo. Verificado
# ademas en caliente forzando max_tokens: reintenta a 3x y, si sigue cortada,
# pega el aviso (log SUMMARIZER_CORTADO / SUMMARIZER_CORTADO_2).
_src_sum = inspect.getsource(M.summarize_with_api_async)
ok('_fin_len == "length"' in _src_sum,
   "se mira finish_reason=='length' además del caso vacío")
ok("RESPUESTA CORTADA POR PRESUPUESTO" in _src_sum,
   "y si sigue cortada tras el reintento, se dice")
_i_corte = _src_sum.find('_fin_len == "length"')
_i_cap = _src_sum.find("_HARD_MAX")
ok(_i_corte != -1 and _i_cap != -1 and _i_corte < _i_cap,
   "la comprobación va antes del cap de tamaño, no después")

print("\n[13] El dato vive en el cuerpo de OTRO símbolo")
# `hasReminder` es un parametro y `remind_at` una columna: no tienen cuerpo
# propio que rescatar, pero el SQL del filtro esta dentro de `findAll`. Sin
# esto, que ese cuerpo llegara dependia de que el modelo nombrara `findAll`
# en su prosa.
_src_macro2 = inspect.getsource(M.analyze_feature)
ok("_duenos_de(" in _src_macro2,
   "los símbolos huérfanos se resuelven a la función que los contiene")
ok("su lógica vive en" in _src_macro2,
   "y la respuesta dice de quién es el cuerpo que adjunta")
ok("_rescue_bodies(" in inspect.getsource(M.analyze_feature),
   "cuyo cuerpo se rescata como el de cualquier otro")

print("\n[14] El orden del rescate es presupuesto, no estética")
# `_rescue_bodies` gasta un tope de caracteres recorriendo la lista: lo que no
# cabe se cae sin ruido. Poner los negados delante tiró el cuerpo de findAll
# —el que traía el filtro remind_at— para meter símbolos que solo había que
# desmentir.
_src_macro = inspect.getsource(M.analyze_feature)
_orden = _src_macro[_src_macro.find("_todos_simb = list("):][:200]
ok(_orden.find("_simb_render") < _orden.find("_simb_negados"),
   "los símbolos con cuerpo renderizado van ANTES que los solo negados",
   _orden.split("\n")[1].strip() if "\n" in _orden else _orden[:80])

print("\n[15] El DDL literal se construye antes de sintetizar")
# La firma importa: si vuelve a calcularse DESPUES de lanzar el summarizer, el
# modelo no lo ve y puede negar lo que el bloque demuestra.
src = inspect.getsource(M._search_novus_knowledge_inner)
i_bloque = src.find("_bloque_esquema(")
i_sum = src.find("summarize_with_api_async(")
ok(i_bloque != -1, "el inner llama a _bloque_esquema")
ok(i_bloque != -1 and i_sum != -1 and i_bloque < i_sum,
   "y lo hace ANTES de lanzar la síntesis",
   f"bloque@{i_bloque} < summarizer@{i_sum}")
ok("[DDL LITERAL]" in src and "PROHIBIDO declararla ausente" in src,
   "el DDL entra en el contexto marcado como hecho, no como material")

print("\n" + "=" * 60)
if fallos:
    print(f"❌ {len(fallos)} FALLOS")
    for f in fallos:
        print("  •", f)
    sys.exit(1)
print("✅ NI AVISOS FALSOS NI PROSA QUE CONTRADIGA AL ÍNDICE")
