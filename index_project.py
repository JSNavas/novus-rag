import functools
import json
import os
import sys
import warnings
from datetime import UTC, datetime

import novus_config  # noqa: F401 — rellena las NOVUS_* de ~/.novus-rag antes de leerlas

try:
    import novus_pack
except ImportError:
    novus_pack = None

warnings.filterwarnings("ignore")
import array
import asyncio
import fnmatch
import hashlib
import re
import sqlite3
import time

import lancedb
from lancedb.pydantic import LanceModel, Vector
from openai import APIError, AsyncOpenAI

# El paquete de gramaticas es opcional para arrancar: puede fallar SOLO por su
# JSON interno (medido en un runner de CI: "JSON parse error") y no debe tumbar
# el import del indexador entero (ni la coleccion de la suite). Sin parser, los
# extractores AST devuelven vacio y el resto del indice trabaja igual.
_BROAD_ERRORS = (Exception,)
try:
    from tree_sitter_language_pack import get_parser
except _BROAD_ERRORS as _exc:
    print(f"⚠️ [AST] tree-sitter no available en este entorno: {_exc}", file=sys.stderr)

    def get_parser(_lang):  # sin gramaticas no hay arbol; los extractores lo toleran
        return None

# Fuente única de versión — compartida con novus_mcp.py vía _version.py.
# Bump centralizado: editar _version.py y todo el stack toma la nueva versión.
try:
    from novus_banner import imprimir as _banner
except ImportError:                       # el banner es cosmetica, no un requisito
    def _banner() -> None:
        print("\n── NOVUS RAG ──\n")

import llm
from _version import NOVUS_RAG_VERSION

# --- CONFIGURACIÓN TITAN (versión definida en _version.py) ---
# V11.9.123: embeddings env-gated. Default = OpenRouter con
# text-embedding-3-small (como siempre). Con NOVUS_EMBED_BASE_URL apuntando a
# Ollama (http://localhost:11434/v1) + NOVUS_EMBED_MODEL=nomic-embed-text +
# NOVUS_EMBED_DIM=768 el index-side queda local y $0.
MODEL_EMBED = os.getenv("NOVUS_EMBED_MODEL", "nomic-embed-text")
_EMBED_SLUG = MODEL_EMBED.split("/")[-1]

# V11.9.123 — RUTAS DINAMICAS: DB, hashes y cache se namespacen SOLOS segun el
# modelo de embeddings activo. La ruta A (OpenRouter, modelo default) conserva
# los paths historicos (compatibilidad total con lo ya indexado). Cualquier
# otro modelo (ruta C: nomic local) obtiene sus propios archivos
# (~/.novus_rag_db_nomic-embed-text, etc.): cambiar de ruta nunca pisa los
# datos de la otra, y las dimensiones de LanceDB nunca se mezclan.
def _by_embed(stem: str, ext: str = "") -> str:
    if _EMBED_SLUG == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{_EMBED_SLUG}{ext}"

import novus_config as _cfg

DB_PATH = _cfg.db_path()
HASH_DB_PATH = _cfg.hashes_path()
EMBED_CACHE_PATH = os.path.expanduser(
    os.getenv("NOVUS_EMBED_CACHE") or _by_embed("~/.novus_indexer_embed_cache", ".json"))
# La dimension del modelo de embeddings. El esquema de LanceDB (CodeIndex.vector)
# y el cache se derivan de aqui: si se cambia MODEL_EMBED hay que cambiar esto
# en el mismo commit, y entonces el indice entero hay que reconstruirlo
# (LanceDB no mezcla dimensiones). text-embedding-3-small=1536,
# nomic-embed-text=768, qwen3-embedding=1024.
EMBED_DIM = int(os.getenv("NOVUS_EMBED_DIM", "768"))
EMBED_PROVIDERS = ["Azure", "OpenAI"]
MAX_CONCURRENT_API_CALLS = 20
# OJO: este semaforo envuelve TODO el procesado de un fichero, la llamada de
# intent incluida, asi que si queda por debajo del tope de intent es EL tope
# real y el de intent no se nota. Paso justo eso en V11.9.103: subir
# ENDPOINT_MAX_PARALLEL a 24 no se noto porque esto estaba en 16.
# El comentario viejo decia "el costo real ahora es CPU AST": medido sobre los
# 400 ficheros PHP de un proyecto Laravel, el AST son 1ms por fichero, 0,3s en total. No
# es el costo de nada. Medido con la anidacion real (120 ficheros de un proyecto Laravel):
#     files=16 -> 3,25 fich/s    files=24 -> 4,80    files=32 -> 4,85
# o sea 6,1 min contra 4,2 para los 1196 ficheros del proyecto. De 24 en
# adelante manda el tope de intent, que es donde debe estar.
MAX_CONCURRENT_FILES = 32
PROVIDERS = ["Alibaba"]

# V11.9.79 — vuelve GLM 5.3 Flash a los dos trabajos de SINTESIS, y esta vez
# con el dato encima de la mesa. La historia completa, porque es una leccion
# cara: se cambio A GLM por coste (V11.9.64), se revirtio A GEMINI por
# velocidad (V11.9.72) y ahora vuelve a GLM — y las tres decisiones se tomaron
# sobre el mismo indexado de 7 minutos del que el modelo era el 5%.
#
# El cuello NUNCA fue el modelo: era el cache de embeddings, un JSON de 5,8 GB
# que se leia y reescribia entero en cada corrida (V11.9.77). Arreglado eso,
# un proyecto React de prueba pasa de 682s a ~12s y la fase de intent es lo unico que queda que se
# pueda mover. Con el total en segundos en vez de minutos, los ~10s de
# diferencia entre modelos ya no compran nada, y el 3,31x de ahorro si.
#
# REGLA QUE QUEDA: antes de optimizar, medir el reparto. El resumen del
# indexado lo imprime desde V11.9.77 — mirarlo cuesta cero.
#
# Lo medido sobre un proyecto React de prueba (54-57 ficheros):
#   · intent: GLM 3,31x MAS BARATO que gemini. Gemini es mas rapido (8,4s a
#     sem=8 contra 20,7s de GLM a sem=28), y ese es el precio.
#   · comunidades: GLM 1,70x mas barato que deepseek-v4-flash y ademas mas
#     preciso — sobre db.ts + app.ts + index.ts + trash-purge.ts deepseek
#     etiquetaba "purga automatica de notas eliminadas" (un miembro, perdiendo
#     el conjunto) y GLM "punto de entrada y orquestador". Ese texto va a la
#     tabla COMUNIDADES DEL GRAFO que lee el agente.
#
# EL EFFORT NO ES OPCIONAL. `reasoning.mandatory=true` en este modelo: no se
# puede apagar el razonamiento (400 "Reasoning is mandatory for this
# endpoint") y su default_effort es "max", con el que gasta 5-7x tokens de
# salida y sale MAS caro y 2-5x mas lento que lo que reemplaza. Medirlo con el
# default y concluir "caro" fue el error que casi cierra la investigacion en
# V11.9.64. Los efforts admitidos son solo max/high/low.
SYNTH_MODEL_COMMUNITY = "z-ai/glm-5.3-flash"
SYNTH_MODEL_INTENT = "z-ai/glm-5.3-flash"
SYNTH_REASONING = {"effort": "low"}

# UN SOLO MAPA extension -> parser. Habia TRES copias (sync completo, symbols
# de --smart-all y el recorrido por disco del AUTO-PATCH) y se desincronizaban:
# lo que el sync parseaba, `novus-rag update` no lo veia. Lo que no esta aqui cae al
# troceo ciego, que da `path:line` INVENTADOS (`line = i // 80`).
#   .mts/.cts : TypeScript.
#   .rs       : rama propia de contratos (fn / impl / trait / struct / enum).
#   .vue      : no hay gramatica de Vue en tree-sitter-languages; se parsea el
#               <script> con el parser de TS/JS (ver _vue_a_script).
LANG_MAP = {
    '.ts': 'typescript', '.tsx': 'tsx',
    '.js': 'javascript', '.jsx': 'tsx',   # JSX usa parser tsx (compatible)
    '.mjs': 'javascript', '.cjs': 'javascript',
    '.mts': 'typescript', '.cts': 'typescript',
    '.py': 'python', '.php': 'php',
    '.rs': 'rust',
    '.vue': 'vue',
}
CODE_EXTS = frozenset(LANG_MAP)

# Embedding batch — text-embedding-3-small acepta hasta 2048 inputs, 8192 tokens c/u.
# Empacamos por tamaño de batch (texts) y por tiempo de espera máximo.
EMBED_BATCH_SIZE = 50                # textos por request
EMBED_BATCH_TIMEOUT = 0.30           # segundos de espera antes de flush parcial
EMBED_MAX_PARALLEL_BATCHES = 8       # batches concurrentes hacia OpenRouter

# Chunks code: límite por chunk (usado por extract_all_chunks)
CODE_CHUNK_MAX_CHARS = 8000
# Documentacion: se trocea por headings y se indexa como type="documentation",
# fuera del pilar de salud (un doc no tiene metodos publicos que medir).
_MARKDOWN_EXTS = (".md", ".mdx", ".markdown", ".rst", ".txt")
# Tope DURO por texto hacia el modelo de embeddings. El limite real es de
# 8192 TOKENS, no de caracteres: el comentario viejo decia "~32k chars" y por
# eso nadie lo vigilaba. CODE_CHUNK_MAX_CHARS (8000) basta para el codigo
# normal, pero `_split_by_lines` corta por LINEAS COMPLETAS a proposito y una
# sola linea puede pasarse: el codigo generado trae lineas de cientos de
# miles de caracteres (standalone-validators.ts: 190.588 en una linea).
# 20.000 chars son ~6-7k tokens para codigo denso, con margen bajo los 8192.
_MAX_EMBED_CHARS = 20_000
# Las migraciones SQL son esquema, no prosa ni metodos. Se trocean por
# SENTENCIA (con su linea real) y alimentan db_impact con las tablas que
# tocan. Antes caian al fallback ciego de 3000 chars con line = i // 80 y
# encima generaban una entrada de deuda tecnica por fichero: en un monorepo grande,
# 459 "DEBT: 0 public methods" que eran el 6% del pilar de salud. Una
# migracion no tiene metodos publicos que medir.
_SQL_EXTS = (".sql",)

# Pillar 6 — Business Logic Extractor
# Las reglas de negocio se buscan en la carpeta `docs/` de la raíz (solo esa: ni `doc/` ni otras).
# No se indexa todo: solo los .md que parecen lógica de negocio por nombre o por contenido
# (reglas, requisitos, políticas, criterios de aceptación...). Si no hay ninguno, se salta.
# `B-LOGIC.md` en la raíz se sigue leyendo si existe. Cada sección (##, ###) es un chunk
# type="business_rule". Ver business_logic_files() / index_business_rules().
BUSINESS_LOGIC_FILENAME = "B-LOGIC.md"
BUSINESS_DOCS_DIR = "docs"
BUSINESS_DOCS_MAX_FILES = 40
BUSINESS_DOCS_MAX_BYTES = 400_000
_BUSINESS_NOMBRE = re.compile(
    r"(business|rule|regla|requirement|requisito|prd|spec|domain|dominio|policy|politica|política|"
    r"logic|logica|lógica|negocio|workflow|flujo|acceptance|aceptacion|aceptación|user.?stor|historia)",
    re.IGNORECASE)
_BUSINESS_NO = re.compile(
    r"^(readme|changelog|contributing|license|licence|code_of_conduct|security|install|setup|"
    r"deploy|deployment|troubleshooting|faq)\b", re.IGNORECASE)
_BUSINESS_SENALES = re.compile(
    r"(business rule|regla de negocio|reglas de negocio|business logic|lógica de negocio|logica de negocio|"
    r"acceptance criteria|criterios de aceptaci[oó]n|user stor(y|ies)|historias? de usuario|"
    r"requirement|requisito|\bpolicy\b|pol[ií]tica|\bmust\b|\bdebe\b|\bonly if\b|\bsolo si\b|"
    r"not allowed|no se permite|\bSLA\b|\bvalidation\b|validaci[oó]n|\bapproval\b|aprobaci[oó]n|"
    r"\blimit\b|l[ií]mite|\brules?\b|\breglas?\b|\bnever\b|\bnunca\b|\balways\b|\bsiempre\b|"
    r"prohibid[oa]|forbidden|mandatory|obligatori[oa]|invariant|invariante|"
    r"decision|decisi[oó]n|por qu[eé]|\bwhy\b)", re.IGNORECASE)


def business_logic_files(raiz: str = ".") -> list[str]:
    """Los ficheros de reglas de negocio del proyecto: `B-LOGIC.md` (si existe) y los .md de
    `docs/` que lo parecen. Un doc entra si su nombre lo dice (business, rules, requisitos, prd,
    policy...) o si su texto acumula señales de reglas (6+ coincidencias de 3+ tipos distintos).
    Las guías técnicas (README, CHANGELOG, INSTALL...) no entran. Orden estable y con tope."""
    out = []
    if os.path.isfile(os.path.join(raiz, BUSINESS_LOGIC_FILENAME)):
        out.append(BUSINESS_LOGIC_FILENAME)
    base = os.path.join(raiz, BUSINESS_DOCS_DIR)
    if not os.path.isdir(base):
        return out
    candidatos = []
    for d, dirs, files in os.walk(base):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for nombre in sorted(files):
            if not nombre.lower().endswith((".md", ".mdx")):
                continue
            ruta = os.path.join(d, nombre)
            rel = os.path.relpath(ruta, raiz)
            if _BUSINESS_NO.match(nombre) or should_ignore(rel):
                continue
            try:
                if os.path.getsize(ruta) > BUSINESS_DOCS_MAX_BYTES:
                    continue
                with open(ruta, encoding="utf-8", errors="ignore") as _f:
                    texto = _f.read()
            except OSError:
                continue
            hits = [m.group(0).lower() for m in _BUSINESS_SENALES.finditer(texto)]
            if _BUSINESS_NOMBRE.search(os.path.splitext(rel)[0]) or (len(hits) >= 6 and len(set(hits)) >= 3):
                candidatos.append(rel)
    return out + candidatos[:BUSINESS_DOCS_MAX_FILES]

# Timeouts explícitos — sin esto, una conexión TCP que OpenRouter deja
# abierta sin responder cuelga el indexado entero (el asyncio.gather nunca
# resuelve). El SDK reintenta automáticamente al agotarse el timeout.
API_TIMEOUT = 90.0      # chat.completions (resúmenes de comunidad / intent)
EMBED_TIMEOUT = 60.0    # embeddings batch
API_MAX_RETRIES = 3

# Clave propia (NOVUS_OPENROUTER_KEY) para no chocar con una OPENROUTER_API_KEY que el usuario
# use para otra cosa; si no existe, se usa esa.
NOVUS_OPENROUTER_KEY = os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY")
# Sin ninguna clave (instalación nueva) los clientes se crean igual: el MCP arranca, `status` y los
# tests funcionan, y una llamada real falla con un 401 claro en vez de romper al importar.
_SIN_CLAVE = "sin-configurar"

client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=NOVUS_OPENROUTER_KEY or _SIN_CLAVE,
    default_headers={"HTTP-Referer": "https://github.com/JSNavas/novus-rag", "X-Title": "NOVUS RAG"},
    timeout=API_TIMEOUT,
    max_retries=API_MAX_RETRIES,
)

# V11.9.123: cliente de embeddings env-gated (NOVUS_EMBED_BASE_URL /
# NOVUS_EMBED_API_KEY). Default OpenRouter igual que siempre; apuntando a
# Ollama queda local y $0. El `client` de chat NO se toca aqui.
embed_client = AsyncOpenAI(
    base_url=os.getenv("NOVUS_EMBED_BASE_URL", "http://localhost:11434/v1"),
    api_key=os.getenv("NOVUS_EMBED_API_KEY") or NOVUS_OPENROUTER_KEY or _SIN_CLAVE,
    default_headers={"HTTP-Referer": "https://github.com/JSNavas/novus-rag", "X-Title": "NOVUS RAG"},
    timeout=EMBED_TIMEOUT,
    max_retries=API_MAX_RETRIES,
)

semaphore = asyncio.Semaphore(llm.parallel_limit(MAX_CONCURRENT_API_CALLS))
# El tope de intent se calcula UNA vez y el de ficheros no puede quedar por
# debajo: asi, suba quien suba, el cuello nunca vuelve a ser el envoltorio.
_INTENT_LIMIT = llm.parallel_limit(28)
file_semaphore = asyncio.Semaphore(max(MAX_CONCURRENT_FILES, _INTENT_LIMIT))
# EL PAR MODELO+SEMAFORO VA JUNTO. GLM genera ~2x tokens de salida por fichero
# (su thinking no se puede apagar), asi que su cuello es el PARALELISMO, no la
# latencia: medido sobre los 56 ficheros de un proyecto React de prueba, sem=8 -> 32,1s,
# sem=16 -> 26,4s, sem=28 -> 20,7s, sin reintentos ni respuestas vacias.
# Gemini no tiene ese problema (8,4s a sem=8) pero si limite de tasa, y con el
# 28 pedia 429. Por eso esto bajo a 8 en V11.9.72 al volver a gemini y vuelve
# a 28 ahora con GLM (V11.9.79): cambiar el modelo sin mover esto deja la
# mitad del cambio sin hacer.
# Con NOVUS_LLM_BASE_URL el tope pasa a llm.ENDPOINT_MAX_PARALLEL (24): el
# endpoint es una suscripcion de Claude con su propio rate limit. Ese tope
# estuvo en 8 por suposicion hasta V11.9.103 y era el 60% del tiempo de cada
# indexado; la medida esta en llm.py. Aviso para el proximo que venga a
# optimizar esto: la latencia la manda los TOKENS DE SALIDA. Apretar el prompt
# del intent para que escriba menos parece la via obvia (820 -> 550 tokens,
# 1,44x) pero trunca 30 de 32 respuestas, y lo que se corta es la linea
# PATRON:, que es la que alimenta IDIOMA_VARIABLES. Medido y descartado.
intent_semaphore = asyncio.Semaphore(_INTENT_LIMIT)

class CodeIndex(LanceModel):
    vector: Vector(EMBED_DIM)
    text: str
    path: str
    project: str
    branch: str
    type: str
    indexed_at: str  # ISO timestamp del momento de indexación
    file_hash: str = ""  # md5 del archivo fuente — fuente de verdad para el re-index incremental (novus-rag update)
    # SHA del commit de la rama en el momento de indexar. Es la referencia de
    # frescura: el indice describe LA RAMA COMMITEADA, no tu arbol de trabajo.
    # Editar 20 ficheros sin commitear no desfasa nada (un `git checkout` los
    # deshace y nunca fueron la realidad de la rama); lo que desfasa el indice
    # es que el tip de la rama se MUEVA — un merge, un pull, un commit. El MCP
    # compara esto contra `git rev-parse <rama>`: una llamada a git en vez de
    # leer y hashear hasta 200 ficheros del disco.
    commit_sha: str = ""

# --- GESTIÓN DE HASHES ---
def get_file_hash(content):
    return hashlib.md5(content.encode('utf-8')).hexdigest()

# ── Contrato con repomix ──────────────────────────────────────────────────────
# El XML por defecto envuelve cada fichero en:
#     <file path="...">\n<contenido>\n</file>
# Ese \n de apertura lo pone repomix, no esta en el fichero. Si se cuela, TODO
# `path:line` del indice sale +1 — y `path:line` es justo lo que el agente usa
# para abrir el fichero antes de un Edit. Medido en un proyecto React de prueba: 124 de 124 chunks
# de codigo desplazados.
#
# Repomix no versiona este formato ni lo cubre con tests publicos, asi que es
# un contrato IMPLICITO con una dependencia externa: un cambio de indentacion
# o de escapado en un release menor nos rompe sin error visible. Por eso
# test_repomix_contract.py lo verifica contra el repomix realmente instalado,
# y hay que correrlo ANTES de cada subida de version de repomix.
REPOMIX_OUTPUT = "repomix-output.xml"
# El \n va DENTRO del patron de apertura: no se captura, asi no hay que
# quitarlo despues (que es como se colo el bug de un proyecto React de prueba).
_REPOMIX_OPEN_RE = re.compile(r'<file path="([^"]+)">\n')
_REPOMIX_CLOSE = "\n</file>"


if novus_pack is not None:
    pack_files = novus_pack.pack_files
    native_pack = novus_pack.native_pack
    pack_native = novus_pack.pack_native
    collect_files = novus_pack.collect_files
    read_pack = novus_pack.read_pack
    pack_repo = novus_pack.pack_repo

def parse_repomix_xml(path: str = REPOMIX_OUTPUT) -> list[tuple[str, str]]:
    """[(ruta, contenido)] con el contenido alineado linea a linea con el disco.

    Repomix NO escapa el contenido: un fichero que contenga el texto
    "</file>" emite ese literal tal cual. Por eso NO se puede cortar en el
    primer cierre (una regex no-greedy truncaba el fichero en silencio, y con
    el los chunks que vinieran despues). Se delimita cada bloque por el
    siguiente tag de APERTURA —que si es inequivoco— y dentro de ese segmento
    se corta por el ULTIMO "\n</file>", que es el cierre de verdad.
    """
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()

    abiertos = list(_REPOMIX_OPEN_RE.finditer(raw))
    resultado: list[tuple[str, str]] = []
    for i, m in enumerate(abiertos):
        fin_segmento = abiertos[i + 1].start() if i + 1 < len(abiertos) else len(raw)
        segmento = raw[m.end():fin_segmento]
        corte = segmento.rfind(_REPOMIX_CLOSE)
        if corte == -1:
            # Sin cierre: XML truncado. Mejor el contenido parcial que nada,
            # las lineas que haya siguen estando bien numeradas.
            resultado.append((m.group(1), segmento))
            continue
        # El \n del cierre se reinyecta: repomix garantiza un salto antes de
        # </file>, y casi todo fichero termina en salto. El unico desajuste
        # posible es un \n de sobra al final de un fichero que no lo tenia,
        # que no mueve ningun numero de linea.
        resultado.append((m.group(1), segmento[:corte] + "\n"))
    return resultado

# Clave reservada dentro de ~/.novus_rag_hashes.json. No es una ruta: guarda
# la identidad del CODIGO que produjo esos hashes.
_STAMP_KEY = "__indexer_stamp__"
_STAMP_SOURCES = ("index_project.py", "_version.py")

# True when load_hashes() discarded the stored hashes because the indexer
# stamp differs. The full-sync flow uses it to force a REAL re-chunk of every
# file (the early "everything in sync" shortcut must not run: the stored
# chunks were produced by another extractor) and to guarantee that the new
# stamp gets persisted even when no file changed on disk.
_STAMP_MISMATCH = False


def indexer_stamp():
    """Hash del propio indexador. Cambia con cualquier edicion de su codigo.

    Por que: los hashes por fichero dicen "este fichero no ha cambiado", no
    "este fichero se indexo con ESTE extractor". Si tocamos una regex o el
    stripper, cada fichero sigue teniendo los mismos bytes, asi que el
    re-index incremental lo salta y el indice se queda con chunks del
    extractor viejo — fresco segun los hashes y equivocado de hecho.

    Era la regla manual "novus-rag sync solo si cambio el indexador". Ahora la
    comprueba el codigo: nadie tiene que acordarse de nada.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.md5()
    h.update(NOVUS_RAG_VERSION.encode())
    for name in _STAMP_SOURCES:
        p = os.path.join(here, name)
        try:
            with open(p, 'rb') as f:
                h.update(name.encode())  # un rename tambien es un cambio
                h.update(f.read())
        except OSError:
            # Sin poder leernos, la version sola es una identidad mas debil
            # (no ve una edicion local) pero gira en cada bump.
            pass
    return h.hexdigest()


def load_hashes():
    """Hashes por fichero del ultimo indexado, o {} si no se pueden reutilizar.

    Devuelve {} —forzando un re-index completo— cuando el stamp del indexador
    no coincide: los hashes guardados describen el disco, pero fueron
    producidos por otro extractor y los chunks que hay en LanceDB son suyos.
    """
    if not os.path.exists(HASH_DB_PATH):
        return {}
    global _STAMP_MISMATCH
    _STAMP_MISMATCH = False
    try:
        with open(HASH_DB_PATH, 'r') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    stored = data.pop(_STAMP_KEY, None)
    current = indexer_stamp()
    if stored != current:
        # EL AVISO SOLO ES CIERTO DONDE MANDAN ESTOS HASHES. `--smart-all`
        # (novus-rag update) no los usa: diffea contra get_indexed_hashes(), los
        # hashes guardados en LanceDB. Anunciar ahi "se re-indexa todo" y
        # re-indexar 15 ficheros de 291 es la clase de salida que manda a
        # buscar un bug donde no hay ninguno. Medido en un proyecto de prueba
        # (V11.9.103) al bumpear la version.
        if _smart_all_mode() or (len(sys.argv) > 1 and sys.argv[1] == '--lang'):
            return {}
        _STAMP_MISMATCH = True
        print(f"⚠️  The indexer changed since the last run "
              f"({stored or 'no stamp'} -> {current}): re-indexing everything. "
              f"Per-file hashes are not valid, another extractor produced them.")
        return {}
    return data


# ── Estado de indexación por pilar (P7-A) ─────────────────────────────────────
# Un fichero por proyecto+rama (~/.novus-rag/state/<proyecto>-<rama>.json) que
# `novus-rag sync` progresivo escribe en cada frontera de fase y
# `novus-rag status <proyecto>` lee para mostrar el nivel de indexación y si el
# proceso de segundo plano sigue vivo. La BD (hashes por fichero) sigue siendo
# la fuente de verdad de QUÉ falta; este fichero solo lo describe.

def index_state_path(project: str, branch: str) -> str:
    safe = f"{project}-{branch}".replace("/", "__").replace(os.sep, "__")
    return os.path.join(_cfg.USER_DIR, "state", f"{safe}.json")


def read_index_state(project: str, branch: str) -> dict:
    try:
        with open(index_state_path(project, branch), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def write_index_state(project: str, branch: str, *, phase: str,
                      pillars: dict | None = None, pid: int | None = None,
                      commit_sha: str | None = None) -> None:
    state = read_index_state(project, branch)
    state.update({"project": project, "branch": branch, "phase": phase,
                  "updated_at": datetime.now(UTC).isoformat()})
    if pid is not None:
        state["pid"] = pid
    if commit_sha:
        state["commit_sha"] = commit_sha
    store = state.setdefault("pillars", {})
    for name, data in (pillars or {}).items():
        prev = dict(store.get(name) or {})
        prev.update(data)
        prev["at"] = datetime.now(UTC).isoformat()
        store[name] = prev
    try:
        os.makedirs(os.path.dirname(index_state_path(project, branch)), exist_ok=True)
        with open(index_state_path(project, branch), "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1, ensure_ascii=False)
    except OSError as exc:
        print(f"    ⚠️ Could not write index state: {exc}")


def list_index_states() -> list[dict]:
    """P7 — todos los estados de indexación registrados (proyectos y ramas).

    `novus-rag status` sin repo git los lista: consultar cómo va el índice
    no debe obligar a estar dentro del proyecto."""
    import glob
    out: list[dict] = []
    for p in sorted(glob.glob(os.path.join(_cfg.USER_DIR, "state", "*.json"))):
        try:
            with open(p, encoding="utf-8") as fh:
                out.append(json.load(fh))
        except (OSError, ValueError):
            continue
    return out


def _smart_all_mode() -> bool:
    """True en `index_project.py --smart-all`, el modo incremental."""
    return len(sys.argv) > 1 and sys.argv[1] == '--smart-all'


def _spawn_llm_continuation() -> None:
    """P7 — lanza la continuación (resúmenes pendientes + grafo + conventions)
    desvinculada de este proceso: sobrevive al cierre del sync, escribe su log
    y su estado, y se reanuda sola si se interrumpe (la BD manda qué falta)."""
    import subprocess
    log_path = os.path.join(_cfg.USER_DIR, "state", "continuation.log")
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "ab") as lf:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "--llm-continuation"],
                stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        print("⏳ LLM phases (summaries, graph, conventions) continue in the background.")
        print(f"    Log: {log_path}")
        print("    Check: novus-rag status")
    except OSError as exc:
        print(f"⚠️ Could not start the background continuation ({exc}). Run "
              "`novus-rag update` here to complete the LLM phases in the foreground.")


def save_hashes(hashes):
    data = dict(hashes)
    data[_STAMP_KEY] = indexer_stamp()
    with open(HASH_DB_PATH, 'w') as f:
        json.dump(data, f)

def _refresh_fts_index(table):
    """Actualiza el índice FTS de forma incremental cuando es posible.

    `create_fts_index('text', replace=True)` RECONSTRUYE el índice de TODAS las
    filas (45k+ en una tabla multi-proyecto) — caro y absurdo cuando solo
    cambiaron 1-3 archivos. Si el índice FTS ya existe, `optimize()` solo
    procesa las filas nuevas/sin indexar (num_unindexed_rows). Si no existe
    (primera vez), lo creamos.
    """
    try:
        has_fts = any(getattr(idx, "name", "") == "text_idx" for idx in table.list_indices())
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        has_fts = False  # driver viejo sin list_indices/FTS: compat
    if has_fts:
        table.optimize()  # incremental: solo filas sin indexar
    else:
        table.create_fts_index('text', replace=True)


def _open_or_create_table(db):
    """Abre la tabla code_index, migrando el schema si es de una versión vieja.

    Problema que resuelve: `create_table(schema=CodeIndex, exist_ok=True)` tira
    'Schema Error' si la tabla existe con un schema DISTINTO al pedido (ej. tras
    agregar la columna file_hash). Acá abrimos la tabla existente, le agregamos
    la columna que falte con `add_columns`, y solo creamos desde cero si no
    existe.
    """
    if "code_index" not in db.table_names():
        return db.create_table("code_index", schema=CodeIndex, exist_ok=True)
    table = db.open_table("code_index")
    existing_cols = [f.name for f in table.schema]
    if "file_hash" not in existing_cols:
        print("🔧 [Migration] Adding column 'file_hash' to the existing table...")
        try:
            # add_columns: nuevos chunks tendrán file_hash; los viejos quedan con
            # el default SQL (cadena vacía) → la lógica de diff los trata como
            # 'cambió' y los re-indexa en el próximo sync.
            table.add_columns({"file_hash": "''"})
            print("    ✅ Column 'file_hash' added.")
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
            print(f"    ⚠️ Could not migrate the schema: {e}")
            print("    If it persists, run `novus-rag clean-db` and re-index from scratch.")
    if "commit_sha" not in existing_cols:
        print("🔧 [Migration] Adding column 'commit_sha' to the existing table...")
        try:
            # Los chunks viejos quedan con '' → el MCP no puede comparar commits
            # y cae al chequeo por hash de fichero (el comportamiento anterior).
            # Al proximo sync completo se llenan.
            table.add_columns({"commit_sha": "''"})
            print("    ✅ Column 'commit_sha' added.")
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
            print(f"    ⚠️ Could not migrate the schema: {e}")
            print("    If it persists, run `novus-rag clean-db` and re-index from scratch.")
    return table


def get_indexed_hashes(table, project_name, branch):
    """Lee de LanceDB el file_hash de cada path indexado para (project, branch).

    Fuente de verdad para el re-index incremental: en vez de confiar en el JSON
    de hashes (que puede desincronizarse de la DB real), preguntamos a LanceDB
    qué hash tiene cada archivo actualmente indexado. Un path aparece una vez
    por cada chunk, pero todos los chunks de un mismo archivo comparten file_hash,
    así que tomamos el primero que veamos.

    Devuelve: dict {path: file_hash}. Paths con file_hash vacío (chunks viejos
    pre-migración, o arch/conventions) se incluyen con '' — la lógica de diff
    los tratará como 'cambió' y forzará re-index.
    """
    # Si la columna file_hash no existe en el schema (índice pre-migración),
    # avisamos: el proyecto necesita un novus-rag sync full para poblarla.
    if "file_hash" not in [f.name for f in table.schema]:
        print("⚠️ This project's index predates incremental re-indexing.")
        print("   Run `novus-rag sync` (full) ONCE to fill the hashes in LanceDB.")
        print("   After that, `novus-rag update` is truly incremental.")
        return {}
    try:
        rows = table.search().where(
            f"project = '{project_name}' AND branch = '{branch}'"
        ).limit(1_000_000).select(["path", "file_hash"]).to_list()
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
        print(f"⚠️ Could not read hashes from LanceDB: {e}")
        return {}
    indexed = {}
    for r in rows:
        p = r.get("path")
        if p and p not in indexed:
            indexed[p] = r.get("file_hash", "")
    return indexed

# SHA del commit indexado en esta corrida. Lo fija main() una vez y lo leen los
# constructores de CodeIndex, igual que `stack`.
_COMMIT_SHA = ""
# P7 — fase rápida: True durante la fase estructural de un sync progresivo
# (sin una sola llamada LLM). La fija el orquestador; process_file solo la lee.
_FAST_PHASE = False
# P7 — `--progressive` sobre un proyecto YA indexado: el sync total se sustituye
# por el incremental (smart-all), que salta lo no cambiado.
_PROGRESSIVE_SMART = False
# P7 — el llamador pidió esperar: las fases LLM corren en este proceso.
_PROGRESSIVE_WAIT = False
# Se rellena si Pillar 5 no pudo generar el chunk de conventions, para que el
# resumen final del indexado lo diga en vez de terminar con un exito aparente.
_CONVENTIONS_FALLO: list[str] = []


def current_commit_sha(ref: str = "HEAD") -> str:
    """SHA del commit al que apunta `ref`, o "" si no hay git/repo.

    Vacio NO es un error: un proyecto sin git se indexa igual, y el MCP cae al
    chequeo por hash de fichero cuando no hay SHA que comparar.
    """
    import subprocess
    try:
        r = subprocess.run(['git', 'rev-parse', ref], check=False,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def get_current_branch() -> str:
    import subprocess
    result = subprocess.run(['git', 'branch', '--show-current'], check=False,
                             capture_output=True, text=True, timeout=5)
    branch = result.stdout.strip()
    if not branch:
        raise RuntimeError("No se pudo detectar la rama actual. ¿Estás en un repo git?")
    return branch

def resellar_rama(table, project_name: str, branch: str, sha: str) -> int:
    """Pone `commit_sha = sha` en TODOS los chunks de esta rama. Devuelve filas.

    V11.9.101 — EL INCREMENTAL ROMPIA EL INVARIANTE QUE EL MCP ASUME.
    `commit_sha` se sella por chunk al escribirlo, y el comentario de `main()`
    declara la intencion: "todos los chunks de este indexado describen el mismo
    commit". Eso es cierto en un indexado COMPLETO y falso en `--smart-all`,
    que solo reescribe los ficheros cambiados: los demas chunks se quedaban con
    el sha de cuando se indexaron, para siempre.

    `_rama_se_movio()` en el MCP coge el primer row con sha y lo compara contra
    `git rev-parse <rama>`. Si el mejor hit de la query era un fichero que no
    tocaste —lo normal—, comparaba un sello historico contra HEAD y se negaba a
    responder: "la rama se movio". Tras CUALQUIER commit, y reindexar no lo
    curaba porque el reindexado incremental no re-sellaba esos chunks.

    La frescura es una propiedad del INDICE, no de un chunk. Re-sellar al
    cerrar la corrida la devuelve a serlo, con un update de una columna.
    """
    if not sha:
        return 0
    where = f"project = '{project_name}' AND branch = '{branch}'"
    try:
        res = table.update(where=where, values={"commit_sha": sha})
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as e:
        # Un re-sellado fallido NO se calla: deja el indice con shas mezclados
        # y el MCP volvera a negarse. Mejor decirlo que fingir que cerro bien.
        print(f"⚠️  [Seal] Could not re-seal '{branch}' to {sha[:8]}: {e}\n"
              f"    The MCP may reject queries because the branch moved. "
              f"Run a full index (novus-rag sync).")
        return 0
    n = getattr(res, "rows_updated", None)
    print(f"🔖 [Seal] Branch '{branch}' sealed at {sha[:8]}"
          + (f" ({n} chunks)" if n is not None else ""))
    return n or 0


def branch_hash_key(project_name: str, branch: str) -> str:
    return f"{project_name}::{branch}"

# =============================================================================
# EMBEDDING CACHE — disk-backed, key = md5(text). Sobrevive entre runs.
# =============================================================================
class EmbeddingCache:
    """Cache de embeddings en SQLite. Antes era UN JSON con todo dentro.

    V11.9.77 — EL JSON ERA EL CUELGUE. Medido sobre un proyecto React de prueba (54 ficheros, un
    proyecto minusculo): 682s de indexado, de los que ~680 eran este fichero.
    `~/.novus_indexer_embed_cache.json` habia llegado a **5,8 GB**, y:
      · `_ensure_loaded()` hacia `json.load` de los 5,8 GB en el PRIMER get,
        que ocurre dentro del primer `process_file` — de ahi el "arrancan 16
        ficheros y no avanza en 5 minutos".
      · `flush()` reescribia los 5,8 GB enteros aunque solo hubieran entrado
        700 vectores nuevos. Eso era la fase "embeddings (drain)": 195s.
    Las dos cosas, ademas, bloqueando el event loop: mientras tanto no corre
    ni una callback de red.

    La carga perezosa de la version anterior no arreglaba nada, solo movia el
    coste al primer uso. El problema era el formato: un unico blob que hay que
    leer y reescribir ENTERO para consultar o anadir una fila. SQLite da
    lectura por clave sin cargar nada y escritura incremental, y guardando los
    vectores en float32 binario ocupa ~6 KB por entrada en vez de los ~30 KB
    que costaba un array de floats en JSON.
    """

    def __init__(self, path: str):
        # Fichero propio: el .json viejo se queda donde esta, intacto, para
        # que se pueda borrar a mano cuando se quiera (son 5,8 GB).
        self.path = path.removesuffix(".json") + ".sqlite3"
        self._json_viejo = path
        self._con: sqlite3.Connection | None = None
        self._pend: dict[str, bytes] = {}
        self._vistos: set[str] = set()      # claves tocadas en ESTA corrida
        self.proyecto: str = ""             # lo fija index_project()
        self.inicio: float = time.time()
        self.disabled = False

    def _conectar(self):
        if self._con is not None or self.disabled:
            return
        try:
            self._con = sqlite3.connect(self.path)
            self._con.execute("PRAGMA journal_mode=WAL")
            self._con.execute("PRAGMA synchronous=NORMAL")
            self._con.execute(
                "CREATE TABLE IF NOT EXISTS emb (k TEXT PRIMARY KEY, v BLOB, "
                "proj TEXT, usado REAL)")
            # Tablas de la primera version (solo k, v): se amplian en sitio.
            _cols = {r[1] for r in self._con.execute("PRAGMA table_info(emb)")}
            for _c, _t in (("proj", "TEXT"), ("usado", "REAL")):
                if _c not in _cols:
                    self._con.execute(f"ALTER TABLE emb ADD COLUMN {_c} {_t}")
            self._con.commit()
            self._migrar_modelo(_cols)
            if os.path.exists(self._json_viejo):
                _mb = os.path.getsize(self._json_viejo) / 1e6
                if _mb > 50:
                    print(f"💡 [Embed Cache] the old JSON cache takes "
                          f"{_mb/1000:.1f} GB and is no longer used. It can be deleted: "
                          f"rm {self._json_viejo}")
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] no cache ({e})")
            self.disabled = True

    def _migrar_modelo(self, cols: set):
        """Mete el modelo en la clave primaria, conservando lo ya cacheado.

        LA MINA QUE CIERRA: la clave era `md5(text)` a secas, sin el modelo.
        Un vector de text-embedding-3-small (1536 dims) y uno de
        nomic-embed-text (768) del MISMO texto colisionaban en la misma fila,
        asi que cambiar MODEL_EMBED devolvia vectores del modelo viejo
        mezclados con los nuevos. Sin error, sin aviso: un indice corrupto que
        solo se nota porque las busquedas dejan de acertar.

        No se puede recalcular la clave de lo ya guardado —la tabla guarda el
        hash del texto, no el texto—, asi que las filas existentes se
        adoptan como lo que son: producidas por el modelo actual. Eso preserva
        los vectores ya pagados y a la vez impide la mezcla futura.
        """
        if "modelo" in cols:
            return
        try:
            self._con.execute("ALTER TABLE emb ADD COLUMN modelo TEXT")
            self._con.execute(
                "UPDATE emb SET modelo = ? WHERE modelo IS NULL", (MODEL_EMBED,))
            # La PRIMARY KEY era solo `k`: hay que rehacer la tabla para que
            # sea (k, modelo). SQLite no permite cambiarla con ALTER.
            self._con.execute(
                "CREATE TABLE emb_nueva (k TEXT, v BLOB, proj TEXT, "
                "usado REAL, modelo TEXT, PRIMARY KEY (k, modelo))")
            self._con.execute(
                "INSERT OR REPLACE INTO emb_nueva (k, v, proj, usado, modelo) "
                "SELECT k, v, proj, usado, modelo FROM emb")
            _n = self._con.execute("SELECT count(*) FROM emb_nueva").fetchone()[0]
            self._con.execute("DROP TABLE emb")
            self._con.execute("ALTER TABLE emb_nueva RENAME TO emb")
            self._con.commit()
            print(f"🔧 [Embed Cache] migrated to key (hash, model): "
                  f"{_n} vectores adoptados como {MODEL_EMBED}.")
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not migrate the key ({e})")

    @staticmethod
    def _clave(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def get(self, text: str) -> list[float] | None:
        if self.disabled:
            return None
        self._conectar()
        if self._con is None:
            return None
        k = self._clave(text)
        _p = self._pend.get(k)
        if _p is not None:
            return array.array("f", _p).tolist()
        try:
            row = self._con.execute(
                "SELECT v FROM emb WHERE k = ? AND modelo = ?",
                (k, MODEL_EMBED)).fetchone()
        except sqlite3.Error:
            return None
        if row:
            vec = array.array("f", row[0]).tolist()
            # Segunda linea de defensa: una fila con la dimension de otro
            # modelo se ignora en vez de envenenar el indice.
            if len(vec) != EMBED_DIM:
                return None
            # Un acierto cuenta como uso: es lo que lo salva de la purga.
            self._vistos.add(k)
            return vec
        return None

    def set(self, text: str, vector: list[float]):
        if self.disabled:
            return
        _k = self._clave(text)
        self._pend[_k] = array.array("f", vector).tobytes()
        self._vistos.add(_k)
        # Se vuelca por tandas: ni una transaccion por vector ni un unico
        # volcado gigante al final.
        if len(self._pend) >= 500:
            self.flush()

    def flush(self):
        if self.disabled or not self._pend:
            return
        self._conectar()
        if self._con is None:
            return
        try:
            _ahora = time.time()
            self._con.executemany(
                "INSERT OR REPLACE INTO emb (k, v, proj, usado, modelo) "
                "VALUES (?, ?, ?, ?, ?)",
                [(k, v, self.proyecto, _ahora, MODEL_EMBED)
                 for k, v in self._pend.items()])
            # Los aciertos tambien se marcan: si no, la purga se llevaria
            # justo las entradas que mas valen (las que siguen vigentes).
            if self._vistos:
                self._con.executemany(
                    "UPDATE emb SET usado = ?, proj = COALESCE(proj, ?) "
                    "WHERE k = ? AND modelo = ?",
                    [(_ahora, self.proyecto, k, MODEL_EMBED)
                     for k in self._vistos])
            self._con.commit()
            self._pend.clear()
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not save ({e})")
            self._pend.clear()

    def empezar_corrida(self, proyecto: str):
        """Marca el inicio de un indexado. Limpia lo tocado en la corrida
        anterior: si no, en un mismo proceso las entradas viejas contarian
        como usadas y la purga no borraria nada (lo cazo su propio test)."""
        self.proyecto = proyecto
        self.inicio = time.time()
        self._vistos.clear()

    def purgar_project(self) -> int:
        """Borra las entradas de ESTE proyecto que esta corrida no ha usado.

        Es lo que pedia el usuario —"lo que quedo ahi de ese proyecto ya es
        viejo"— pero sin tirar lo que sigue valiendo. Un sync total embebe
        TODOS los textos vigentes del proyecto, asi que al terminar, lo suyo
        que no se haya tocado es codigo que ya no existe: nadie volvera a
        pedirlo. Borrar el cache entero en cambio costaria re-embeber todo en
        cada sync (medido: 737 textos = 3,5s y $0,0023) y se llevaria por
        delante el cache de los OTROS proyectos.
        """
        if self.disabled or not self.proyecto:
            return 0
        self.flush()
        self._conectar()
        if self._con is None:
            return 0
        try:
            cur = self._con.execute(
                "DELETE FROM emb WHERE proj = ? AND (usado IS NULL OR usado < ?)",
                (self.proyecto, self.inicio))
            n = cur.rowcount or 0
            self._con.commit()
            # SIN VACUUM a proposito: reescribe el fichero ENTERO, que es
            # exactamente el pecado que se acaba de quitar al jubilar el JSON.
            # SQLite reutiliza las paginas libres, asi que el fichero no crece
            # aunque no se compacte — y lo que importaba era que no creciera.
            return n
        except sqlite3.Error as e:
            print(f"⚠️ [Embed Cache] could not purge ({e})")
            return 0

    def __len__(self):
        if self.disabled:
            return 0
        self._conectar()
        if self._con is None:
            return 0
        try:
            return self._con.execute("SELECT COUNT(*) FROM emb").fetchone()[0]
        except sqlite3.Error:
            return 0


_embed_cache = EmbeddingCache(EMBED_CACHE_PATH)

# =============================================================================
# BATCH EMBEDDER — cola async + worker que agrupa hasta EMBED_BATCH_SIZE textos
# Cada llamada agrega un texto a la cola y devuelve un Future. Cuando el worker
# alcanza BATCH_SIZE o el timeout, hace UNA llamada a OpenRouter con todos los
# textos juntos y resuelve los Futures individualmente.
# =============================================================================
class BatchEmbedder:
    def __init__(self):
        self._queue: list[tuple[str, asyncio.Future]] = []
        self._lock = asyncio.Lock()
        self._batch_sem = asyncio.Semaphore(EMBED_MAX_PARALLEL_BATCHES)
        self._stats_cache_hits = 0
        self._stats_api_calls = 0
        self._stats_texts_embedded = 0

    async def embed(self, text: str) -> list[float]:
        cached = _embed_cache.get(text)
        if cached is not None:
            self._stats_cache_hits += 1
            return cached

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        async with self._lock:
            self._queue.append((text, fut))
            should_flush = len(self._queue) >= EMBED_BATCH_SIZE
            batch = None
            if should_flush:
                batch = self._queue
                self._queue = []
        if batch is not None:
            asyncio.create_task(self._dispatch(batch))
        else:
            asyncio.create_task(self._timed_flush())
        return await fut

    async def _timed_flush(self):
        await asyncio.sleep(EMBED_BATCH_TIMEOUT)
        async with self._lock:
            if not self._queue:
                return
            batch = self._queue
            self._queue = []
        await self._dispatch(batch)

    async def _dispatch(self, batch: list[tuple[str, asyncio.Future]]):
        """Embebe un lote. Si falla, lo parte y reintenta hasta aislar al culpable.

        UN texto malo NO puede tumbar a los otros 49. El batcher agrupa hasta
        50 textos de ficheros DISTINTOS en una peticion, asi que un solo chunk
        que pase el limite del modelo devolvia 400 y la excepcion se propagaba
        a todos: en un monorepo grande, una linea generada de 190.588 caracteres se
        llevo por delante a cuatro ficheros ajenos que ni siquiera eran
        grandes, y el error aparecia a nombre de ELLOS, no del culpable.

        El reintento va FUERA del semaforo a proposito: recursar teniendolo
        cogido, con EMBED_MAX_PARALLEL_BATCHES lotes fallando a la vez, es un
        interbloqueo esperando un permiso que nadie suelta.
        """
        fallo = await self._intentar(batch)
        if fallo is None:
            return
        if len(batch) > 1:
            mitad = len(batch) // 2
            await self._dispatch(batch[:mitad])
            await self._dispatch(batch[mitad:])
            return
        # Lote de uno: el culpable esta aislado y solo se pierde el.
        texto, fut = batch[0]
        print(f"    ⚠️ [Embeddings] text of {len(texto)} chars dropped "
              f"({type(fallo).__name__}): {str(fallo)[:120]}")
        if not fut.done():
            fut.set_exception(fallo)

    async def _intentar(self, batch: list[tuple[str, asyncio.Future]]):
        """Un intento. Devuelve None si fue bien, o la excepcion si fallo."""
        async with self._batch_sem:
            texts = [t for t, _ in batch]
            try:
                res = await embed_client.embeddings.create(
                    model=MODEL_EMBED,
                    input=texts,
                    extra_body={"provider": {"order": EMBED_PROVIDERS}},
                )
            except (AttributeError, TypeError, ValueError, RuntimeError, OSError, APIError) as e:
                return e
            self._stats_api_calls += 1
            self._stats_texts_embedded += len(texts)
            for (text, fut), datum in zip(batch, res.data):
                vec = datum.embedding
                _embed_cache.set(text, vec)
                if not fut.done():
                    fut.set_result(vec)
            return None

    async def drain(self):
        """Vacía cualquier cola pendiente. Llamar al final del indexado."""
        async with self._lock:
            if not self._queue:
                return
            batch = self._queue
            self._queue = []
        await self._dispatch(batch)

    def stats(self) -> dict:
        return {
            "cache_hits": self._stats_cache_hits,
            "api_calls": self._stats_api_calls,
            "texts_embedded": self._stats_texts_embedded,
        }


embedder = BatchEmbedder()

async def get_embedding_async(text: str) -> list[float]:
    """Wrapper público — agrupa embeddings en batches via BatchEmbedder."""
    return await embedder.embed(text)

# --- PROCESO DE GRAFO ---
# V11.9.100 — EL GRAFO NUNCA LLEGABA AL RAG. `graphify extract` escribe en
# `graphify-out/graph.json` (lo dice su propia salida: "wrote
# .../graphify-out/graph.json: 534 nodes, 1229 edges, 27 communities") y aqui
# se buscaba `graph.json` en la raiz, que no existe nunca. El `return []` era
# mudo, asi que el resumen imprimia "0 comunidades" como si el proyecto no
# tuviera estructura, y el desglose de tiempos marcaba 0.0s en el pilar del
# grafo. Medido en un proyecto de prueba: 27 comunidades extraidas, 0 indexadas.
_GRAPH_CANDIDATOS = ("graph.json", "graphify-out/graph.json")


def _graph_json_path() -> str | None:
    """El graph.json de este proyecto, lo haya dejado graphify donde lo haya
    dejado. Devuelve None si de verdad no hay ninguno."""
    for _c in _GRAPH_CANDIDATOS:
        if os.path.exists(_c):
            return _c
    return None


async def index_graph_semantically(project_name, table, branch, stack="generic",
                                    symbols_map: dict | None = None):
    """Procesa graph.json y retorna lista de CodeIndex de comunidades.
    Si no hay graph.json devuelve []. NO inserta en tabla — el caller decide.

    symbols_map (P1.1): dict name → (path, line) llenado por process_file en
    el mismo build. Si se pasa, MEMBERS se renderiza con paths reales
    (ej. 'editPlayer [src/admin.controller.ts:29]') en vez de solo nombres.
    """
    _gpath = _graph_json_path()
    if not _gpath:
        # Ruidoso a proposito: el silencio era el bug. Sin esto, "0
        # comunidades" se lee como "este proyecto no tiene estructura".
        print("⚠️  [Graph-Intelligence] No graph.json "
              f"(looked in: {', '.join(_GRAPH_CANDIDATOS)}). "
              "The project is indexed WITHOUT architecture communities. "
              "Build it with `novus-rag graph-build` before indexing.")
        return []
    print(f"🕸️ [Graph-Intelligence] Processing the graph from {_gpath}...")
    with open(_gpath, "r") as f:
        graph_data = json.load(f)
    nodes = {n['id']: n for n in graph_data.get('nodes', [])}
    links = graph_data.get('links', [])
    communities = {}
    comm_modules = {}  # community_id → list of *.module.ts labels in that community
    for n_id, node in nodes.items():
        comm_id = node.get('community', 0)
        if comm_id not in communities: communities[comm_id] = []
        label = node.get('label', n_id)
        communities[comm_id].append(label)
        # Collect NestJS module filenames present in this community
        lbl_low = label.lower()
        if lbl_low.endswith('.module.ts') or (lbl_low.endswith('module') and not '.' in lbl_low):
            comm_modules.setdefault(comm_id, []).append(label)

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    arch_records: list[CodeIndex] = []

    async def process_comm(comm_id, members):
        if len(members) < 3: return
        ext_deps = []
        for link in links:
            s, t = nodes.get(link['source']), nodes.get(link['target'])
            if s and t and s.get('community') == comm_id and t.get('community') != comm_id:
                ext_deps.append(f"{s['label']} -> {t['label']} (community {t.get('community')})")

        members_top = members[:15]
        # Prompt al LLM: solo nombres limpios (paths confunden al summarizer).
        members_str = ', '.join(members_top)
        deps_str = ', '.join(ext_deps[:10])
        prompt = f"Comunidad {comm_id}: {members_str}\nDeps externas: {deps_str}"
        # P1.1 — render enriquecido SOLO para el chunk persistido. Cruza cada
        # label con symbols_map (poblado por process_file en este mismo build).
        # Si el label no tiene path → se emite tal cual (compatibilidad).
        def _enrich_member(label: str) -> str:
            if not symbols_map:
                return label
            # Limpiar paréntesis típicos del label ("editPlayer()" → "editPlayer")
            key = label.rstrip("()").strip()
            entry = symbols_map.get(key)
            if entry:
                spath, sline = entry
                return f"{label} [{spath}:{sline}]"
            return label
        members_enriched = ', '.join(_enrich_member(m) for m in members_top)
        async with semaphore:
            try:
                res = await llm.complete(
                    prompt,
                    system=STACK_GRAPH_PROMPTS.get(stack, STACK_GRAPH_PROMPTS["generic"]) + _language_indexed("graph"),
                    timeout=API_TIMEOUT,
                    openrouter=client,
                    openrouter_model=SYNTH_MODEL_COMMUNITY,
                    # El resumen de comunidad no necesita razonar. Con deepseek se
                    # apagaba del todo; GLM no deja, asi que se baja al minimo que
                    # admite (ver SYNTH_REASONING). Sin provider pinneado:
                    # PROVIDERS=["Alibaba"] es para los modelos de Qwen y no sirve
                    # a este.
                    openrouter_extra={"reasoning": SYNTH_REASONING},
                    openrouter_temperature=0.1,
                )
            except llm.LLMUnavailableError as exc:
                # Sin resumen no hay ARCH MAP que escribir. La comunidad se omite
                # y el siguiente reindex la vuelve a generar: no hay caché de esto.
                print(f"    ⚠️ Community {comm_id} skipped, no LLM: {exc}")
                return
            summary = res.text.strip()
            modules_in_comm = comm_modules.get(comm_id, [])
            module_line = f"NESTJS_MODULE: {', '.join(modules_in_comm)}\n" if modules_in_comm else ""
            arch_text = (
                f"ARCH MAP: community_id={comm_id}\n"
                f"{module_line}"
                f"MEMBERS: {members_enriched}\n"
                f"EXTERNAL_DEPS: {deps_str}\n"
                f"SUMMARY: {summary}"
            )
            vector = await get_embedding_async(arch_text)
            arch_records.append(CodeIndex(
                vector=vector, text=arch_text, path="graph.json",
                project=project_name, branch=branch, type="architecture", indexed_at=now_iso,
                commit_sha=_COMMIT_SHA,
            ))
            print(f"    🕸️ Community {comm_id} indexed ({len(members)} members).")

    await asyncio.gather(*[process_comm(c, m) for c, m in communities.items()])
    return arch_records

# =============================================================================
# SINGLE-WALK AST EXTRACTOR
# Un solo recorrido del árbol que alimenta TODOS los pillars de un archivo.
# Devuelve dict con: chunks, contracts, deps, health, db_impact, flows, error_paths
# =============================================================================
_NOISE_CALLS = {
    'require', 'super', 'parseInt', 'parseFloat', 'String', 'Number',
    'Boolean', 'Array', 'Object', 'JSON.parse', 'JSON.stringify',
    'console.log', 'console.error', 'console.warn', 'setTimeout', 'setInterval',
}

# Imports que activan análisis DB. Se hace match en una sola pasada de regex
# sobre las primeras 4kb del archivo (donde viven los imports en TS/JS).
_DB_IMPORT_RE = re.compile(
    r"from\s+['\"]@?(?:typeorm|@nestjs/typeorm|prisma|@prisma/client|sequelize|"
    r"@sequelize|mongoose|@nestjs/mongoose|drizzle-orm|knex|kysely)['\"]",
    re.IGNORECASE,
)
_ENTITY_DECORATOR_RE = re.compile(r"@(?:Entity|Schema|Table)\s*\(['\"]?(\w+)['\"]?\)?")

# Drivers SQL sin ORM: el acceso es SQL en texto, no metodos de un repositorio.
_SQL_DRIVER_RE = re.compile(
    r"from\s+['\"](?:better-sqlite3|sqlite3|node:sqlite|bun:sqlite|pg|pg-promise|"
    r"mysql|mysql2|postgres|oracledb|mssql|tedious|sql\.js)['\"]|"
    r"\b(?:new\s+PDO|psycopg2|sqlalchemy|mysqli)\b",
    re.IGNORECASE,
)
# Escrituras en SQL crudo. Captura la tabla, que es el dato que el pillar
# promete ("que tabla escribe cada metodo") y lo unico que el agente no puede
# deducir sin abrir el fichero.
#
# V11.9.114 — LA FORMA DEL SQL, NO LA PALABRA. Antes bastaba `update <palabra>`
# en cualquier sitio del cuerpo, y el bloque de esquema —que se presenta como
# "literal del indice"— se llenaba de SQL que no lo era. Medido:
#   un proyecto Python      `update football_prediction: ${upErr.message}`  (mensaje de error)
#              `update live football_games: ...` -> tables=[live]
#              `on conflict ... do update set`   -> tables=[set]
#   un monorepo grande  `"Update current auth profile"`   (ayuda de la CLI)
#              `select ... from the`             -> tables=[the]
# Ahora cada verbo exige la continuacion que tiene en SQL: UPDATE t SET,
# INSERT INTO t ( | VALUES | SELECT, DELETE FROM t seguido de WHERE / fin de
# sentencia. Y una palabra comun nunca es una tabla.
# Con esquema opcional: `public.tg_picks`. Sin el, la tabla se leia como
# `public` y la comprobacion de forma (que exige `(`/VALUES/SET detras) fallaba:
# en una migracion de Postgres ninguna escritura cualificada casaba.
_SQL_TABLA = r"(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)\b[`\"\]]?"
_SQL_WRITE_RE = re.compile(
    r"\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO)\s+" + _SQL_TABLA
    + r"(?=\s*(?:\(|VALUES\b|SELECT\b|DEFAULT\b|\$\{|\{))"
    r"|\b(UPDATE)\s+" + _SQL_TABLA + r"(?=\s+(?:AS\s+\w+\s+|\w+\s+)?SET\b)"
    r"|\b(DELETE\s+FROM)\s+" + _SQL_TABLA
    + r"(?=\s*(?:WHERE\b|USING\b|RETURNING\b|;|`|'|\"|\)|$))",
    re.IGNORECASE | re.MULTILINE,
)
# Palabras que la prosa pone donde iria una tabla ("from the list", "update
# set", "delete from this"). Ninguna es un nombre de tabla razonable.
_NO_ES_TABLA = frozenset(["the", "a", "an", "and", "or", "this", "that", "these", "those", "it", "its", "your", "our", "their", "my", "his", "her", "which", "what", "all", "any", "each", "every", "some", "set", "where", "values", "select", "from", "into", "table", "list", "file", "files", "data", "here", "there", "them", "me", "you", "us", "lateral", "only"])


def _sql_writes(texto: str) -> list[tuple[str, str]]:
    """(verbo, tabla) de cada escritura con forma de SQL; sin falsos amigos."""
    _out = []
    for _m in _SQL_WRITE_RE.finditer(texto):
        _g = _m.groups()
        _verbo, _tabla = next((_g[i], _g[i + 1]) for i in (0, 2, 4) if _g[i])
        if _tabla.lower() not in _NO_ES_TABLA:
            _out.append((_verbo, _tabla))
    return _out
# Lecturas: la tabla de un SELECT y el WHERE que la filtra. En un repositorio
# ese WHERE es el contrato —si una lectura excluye archivadas o no decide si
# un endpoint da 404 o 200— y es lo que no se puede deducir sin abrir el
# fichero.
_SQL_SELECT_RE = re.compile(
    r"\bSELECT\b[\s\S]{0,200}?\bFROM\s+(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)[`\"\]]?",
    re.IGNORECASE,
)


def _sql_selects(texto: str) -> list[str]:
    """Tablas de los SELECT ... FROM t; sin "select ... from the"."""
    return [_t for _t in _SQL_SELECT_RE.findall(texto) if _t.lower() not in _NO_ES_TABLA]
# Condiciones que se arman en runtime: `where.push('n.favorite = 1')` y el
# array inicial `const where: string[] = ['n.deleted_at IS NULL', ...]`. Sin
# esto, un repositorio que construye el query por partes publica un chunk de
# lectura SIN WHERE — y el WHERE es justo lo que hace falta.
_SQL_COND_RE = re.compile(
    r"(?:where|conditions|filters|clauses)\s*\.push\s*\(\s*"
    r"(?:`([^`]{3,120})`|'([^']{3,120})')",
    re.IGNORECASE,
)
# El array inicial completo: `const where: string[] = ['a', 'b']`. Antes se
# compartia regex con el `.push`, y esa solo captura UN literal — asi que de
# `['n.deleted_at IS NULL', 'n.archived = 0']` entraba la primera y se perdia
# la segunda. Media guarda es peor que ninguna: quien lee
# `WHERE=[n.deleted_at IS NULL]` concluye que findAll SI devuelve archivadas.
_SQL_COND_INIT_RE = re.compile(
    r"(?:where|conditions|filters|clauses)\s*(?::\s*\w+\[\])?\s*=\s*"
    r"\[([^\]]{0,400})\]",
    re.IGNORECASE,
)
_SQL_LITERAL_RE = re.compile(r"`([^`]{3,120})`|'([^']{3,120})'")

_SQL_WHERE_RE = re.compile(
    r"\bWHERE\s+([\s\S]{0,200}?)(?:\bORDER\s+BY\b|\bGROUP\s+BY\b|"
    r"\bLIMIT\b|`|'|\"|;|$)",
    re.IGNORECASE,
)

_SQL_READ_RE = re.compile(
    # `\b` tras el nombre: sin el, `JOIN LATERAL (` reculaba a `latera` para
    # esquivar el `(` del lookahead.
    r"\b(?:FROM|JOIN)\s+(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?(\w+)\b[`\"\]]?(?!\s*\()",
    re.IGNORECASE)

# DDL. El esquema es lo que un agente NO puede deducir sin abrir el fichero:
# columnas, tipos, PK compuesta, FKs. Sin esto el agente se va al grep de
# db.ts — medido en una sesion real del CTO.
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\(",
    re.IGNORECASE,
)
# Rutas HTTP: Express/Fastify (`router.post('/x', h)`) y NestJS (`@Post('x')`).
# El literal de la ruta y su ORDEN de declaracion no estaban indexados en
# ningun chunk: el agente leia el fichero entero para verlos.
_ROUTE_CALL_RE = re.compile(
    r"\b(?:router|app|server|fastify|api)\s*\.\s*"
    r"(get|post|put|patch|delete|options|head|all)\s*\(\s*"
    r"[`'\"]([^`'\"]+)[`'\"]",
    re.IGNORECASE,
)
_ROUTE_DECORATOR_RE = re.compile(
    r"@(Get|Post|Put|Patch|Delete|Options|Head|All)\s*\(\s*[`'\"]?([^`'\")]*)[`'\"]?\s*\)",
)
# El prefijo de la CLASE: `@Controller('catalog')`, `@Controller({ path:
# 'catalog' })` o `@Controller()`. V11.9.117 — no se leia, y en NestJS la ruta
# real es prefijo + metodo: `@Controller('catalog')` + `@Post('search-players')`
# se publicaba `POST /search-players`, cuando los otros servicios llaman a
# `/catalog/search-players`. Con eso no habia forma de unir una llamada entre
# microservicios con el endpoint que la atiende (medido en un grupo de servicios NestJS).
_CONTROLLER_PREFIX_RE = re.compile(
    r"@Controller\s*\(\s*(?:\[\s*)?(?:[`'\"]([^`'\"]*)[`'\"]"
    r"|\{[^}]*?\bpath\s*:\s*(?:\[\s*)?[`'\"]([^`'\"]*)[`'\"][^}]*\})?")

# P1.3 — Cross-project HTTP calls.
# Detecta llamadas outbound HTTP con path literal o template-literal:
#   this.http.patch(`/admin/players/${id}`, ...)
#   this.cacheApi.patchPlayer(...)  ← no aplica, no es path literal
#   axios.post('/api/users', ...)
#   httpService.get(`/v1/orders/${id}/items`)
# Captura: verb + path. El path se normaliza reemplazando ${...} y :param por '*'.
_HTTP_CALL_RE = re.compile(
    r"""
    (?:this\.)?                                # optional this.
    (?:[a-zA-Z_$][\w$]*\.)*                    # optional chain: http.client.
    (?P<verb>get|post|patch|put|delete|head)   # HTTP verb
    \s*(?:<[^()]{1,200}?>)?\s*                  # generico TS: apiFetcher.get<Resp>(
    \(\s*                                       # opening paren
    [`'"]                                      # opening quote (string or template)
    (?P<path>/[^`'"\n)]{2,200})                # path literal — must start with /
    [`'"]                                      # closing quote
    """,
    re.VERBOSE,
)
# V11.9.124 — la base de la URL en una constante del modulo:
#   const API_URL = `${envs.baseUrlApiFlow}/customer/api/v1/manage`;
#   apiFetcher.get(`${API_URL}/${clientId}/config`)
# El path no empezaba por `/` en la llamada, asi que un front Remix
# entero tenia CERO cross_calls: ningun frontend se podia unir a su gateway.
_CONST_URL_RE = re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*(?::\s*string\s*)?=\s*[`'\"]([^`'\"\n]{1,200})[`'\"]")


def _bases_url_del_fichero(texto: str) -> dict[str, str]:
    """CONST -> path con `/`, quitando el host (`${env.x}` o `http(s)://h`)."""
    out = {}
    for nombre, valor in _CONST_URL_RE.findall(texto or ""):
        # Una base que usa otra ya conocida (`${API_URL}/info`) se resuelve;
        # solo se quita lo que es HOST: `${envs.x}`, `${process.env.X}` o un
        # nombre de host/base. Antes se quitaba cualquier `${...}` delantero y
        # `const url = `${API_URL}/info`` salia como `/info`.
        v = re.sub(r"^\$\{\s*([A-Za-z_$][\w$]*)\s*\}", lambda m: out.get(m.group(1), m.group(0)), valor)
        v = re.sub(r"^(?:\$\{(?:[^}]*\.[^}]*|[^}]*(?:host|base|origin|domain|server|url)[^}]*)\})+", "", v, flags=re.IGNORECASE)
        v = re.sub(r"^https?://[^/]+", "", v)
        if v.startswith("/") and len(v) > 1 and "${" not in v.split("/")[1]:
            out[nombre] = v.rstrip("/")
    return out


def _sustituir_bases(cuerpo: str, bases: dict[str, str]) -> str:
    if not bases:
        return cuerpo
    return re.sub(r"\$\{\s*([A-Za-z_$][\w$]*)\s*\}(?=/|[`'\"])",
                  lambda m: bases.get(m.group(1), m.group(0)), cuerpo)


_PATH_PARAM_RE = re.compile(r'\$\{[^}]+\}|:[a-zA-Z_$][\w$]*')


# Lenguajes por extension, para decidir que abre un comentario. Un `#` en TS es
# un campo privado (`#count`), no un comentario: equivocarse aqui borra codigo.
_HASH_COMMENT_EXTS = (".py", ".rb", ".sh", ".bash", ".zsh", ".yml", ".yaml",
                      ".toml", ".tf", ".pl", ".r")
_SLASH_COMMENT_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go",
                       ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp",
                       ".cs", ".php", ".rs", ".scala", ".dart", ".sol", ".vue",
                       ".svelte")


def strip_comments_for_scan(text: str, path: str = "") -> str:
    """Blanquea comentarios y docstrings SIN mover ningun offset.

    Cada caracter eliminado se sustituye por un espacio (nunca se borra), asi
    que `m.start()` sobre el resultado sigue cayendo en la misma linea del
    fuente original y los `path:line` que publicamos siguen siendo correctos.
    Los `\\n` se preservan tal cual por el mismo motivo.

    Por que hacia falta: hasta V11.9.65 las regex de rutas y de SQL corrian
    sobre el fuente crudo, asi que el RAG indexaba sus propios comentarios como
    endpoints reales (`POST /x en index_project.py:500`, que era el comentario
    que describe la regex) y los docstrings de `requests`/`httpx` como
    escrituras a tablas inexistentes (`tables=[the]`, de "Update the Host
    header"). Un pillar que inventa no esta a medias: el agente actua sobre el.

    Los strings de UNA linea se dejan intactos a proposito: el literal de la
    ruta vive dentro de uno (`router.post('/x')`), y un `#` dentro de un string
    de Python no abre un comentario. Solo se blanquean los triple-quoted, que
    son docstrings y la fuente principal de falsos positivos.

    No es un parser: no entiende f-strings anidadas ni heredocs. No hace falta
    para las formas que buscamos (`router.post(...)`, `@Post(...)`,
    `INSERT INTO ...`).
    """
    if not text:
        return text
    low = path.lower()
    # Con extension desconocida se aceptan las dos familias: es mas seguro
    # perder una ruta que inventarla.
    known = low.endswith(_SLASH_COMMENT_EXTS) or low.endswith(_HASH_COMMENT_EXTS)
    hash_comments = low.endswith(_HASH_COMMENT_EXTS) or not known
    slash_comments = low.endswith(_SLASH_COMMENT_EXTS) or not known

    out = list(text)
    n = len(text)
    i = 0

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]

        # Triple-quoted: docstring. Se blanquea completo, saltos incluidos.
        if c in ('"', "'") and text[i:i + 3] in ('"""', "'''"):
            quote = text[i:i + 3]
            end = text.find(quote, i + 3)
            end = n if end == -1 else end + 3
            blank(i, end)
            i = end
            continue

        # String de una linea: se SALTA sin tocar su contenido.
        if c in ('"', "'", "`"):
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == c:
                    i += 1
                    break
                if text[i] == "\n" and c != "`":
                    break
                i += 1
            continue

        if slash_comments and c == "/" and i + 1 < n:
            if text[i + 1] == "/":
                end = text.find("\n", i)
                end = n if end == -1 else end
                blank(i, end)
                i = end
                continue
            if text[i + 1] == "*":
                end = text.find("*/", i + 2)
                end = n if end == -1 else end + 2
                blank(i, end)
                i = end
                continue

        if hash_comments and c == "#":
            end = text.find("\n", i)
            end = n if end == -1 else end
            blank(i, end)
            i = end
            continue

        i += 1

    return "".join(out)


def _split_by_lines(text: str, start_line: int) -> list[dict]:
    """Parte un texto que supera CODE_CHUNK_MAX_CHARS en sub-chunks,
    cortando SOLO en saltos de línea completos (nunca a mitad de instrucción).
    Cada sub-chunk lleva un header [parte N/M] para que el lector sepa que
    es continuación. Garantiza que ninguna línea queda partida."""
    lines = text.split('\n')
    chunks_raw: list[tuple[str, int]] = []  # (texto, línea_inicio)
    buf: list[str] = []
    buf_len = 0
    cur_line = start_line
    line_no = start_line
    for ln in lines:
        # +1 por el \n que reañadiremos al unir
        add = len(ln) + 1
        if buf and buf_len + add > CODE_CHUNK_MAX_CHARS:
            chunks_raw.append(('\n'.join(buf), cur_line))
            buf, buf_len = [], 0
            cur_line = line_no
        buf.append(ln)
        buf_len += add
        line_no += 1
    if buf:
        chunks_raw.append(('\n'.join(buf), cur_line))

    total = len(chunks_raw)
    if total == 1:
        return [{"text": chunks_raw[0][0], "line": chunks_raw[0][1]}]
    out: list[dict] = []
    for i, (txt, ln) in enumerate(chunks_raw, 1):
        out.append({"text": f"[parte {i}/{total}]\n{txt}", "line": ln})
    return out


def parse_markdown_sections(md_text: str, etiqueta: str) -> list[dict]:
    """Corta un markdown en chunks por headings, conservando el breadcrumb.

    Era el parser de B-LOGIC.md (Pillar 6) y solo lo usaba ese fichero. Se
    generaliza porque TODO markdown lo necesita: sin el, un .md cae al fallback
    de `extract_all_chunks` —slices ciegos de 3000 caracteres con `line`
    calculado como `i // 80`, o sea inventado— y el RAG devuelve un path:line
    que no apunta a nada.

    `etiqueta` es el prefijo de cada chunk (BUSINESS_RULE, DOC...). Devuelve
    [{"text", "line"}]; `line` es la linea real del heading que abre la
    seccion, para que el path:line del RAG sea cierto.
    """
    current_h1 = current_h2 = current_h3 = current_h4 = ""
    buffer: list[str] = []
    raw_chunks: list[dict] = []
    linea_apertura = 1

    def flush():
        nonlocal linea_apertura
        if not buffer:
            return
        crumb = " > ".join(filter(None, [current_h1, current_h2, current_h3, current_h4]))
        body = "\n".join(buffer).strip()
        buffer.clear()
        if body and crumb:
            raw_chunks.append({"text": f"{etiqueta}: [{crumb}]\n{body}",
                               "line": linea_apertura})

    for nlinea, line in enumerate(md_text.splitlines(), 1):
        # Match headings — exigir espacio despues de # para no confundir con
        # `#` dentro de bloques de codigo o comentarios markdown.
        # Soportamos hasta h4 (####) — algunos docs convertidos de Word usan
        # solo h1 + subtitulos en negrita; h4 da una capa extra de cortes.
        es_heading = True
        if line.startswith("#### "):
            flush()
            current_h4 = line.lstrip("#").strip()
        elif line.startswith("### "):
            flush()
            current_h3 = line.lstrip("#").strip()
            current_h4 = ""
        elif line.startswith("## ") and not line.startswith("### "):
            flush()
            current_h2 = line.lstrip("#").strip()
            current_h3 = current_h4 = ""
        elif line.startswith("# ") and not line.startswith("## "):
            flush()
            current_h1 = line.lstrip("#").strip()
            current_h2 = current_h3 = current_h4 = ""
        else:
            es_heading = False
            buffer.append(line)
        if es_heading:
            linea_apertura = nlinea

    flush()

    # Fallback de tamano: si un chunk excede CODE_CHUNK_MAX_CHARS, se subdivide
    # primero por lineas (preserva instrucciones completas). Si una linea
    # individual tambien excede el limite (caso real: docs convertidos de Word
    # con parrafos gigantes sin saltos), se hace un hard-split por caracteres.
    # Sin este hard-split, el embedding falla con "No embedding data received"
    # porque text-embedding-3-small acepta hasta ~32k chars por input.
    def _hard_split(text: str, max_chars: int) -> list[str]:
        if len(text) <= max_chars:
            return [text]
        return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]

    out: list[dict] = []
    for chunk in raw_chunks:
        if len(chunk["text"]) <= CODE_CHUNK_MAX_CHARS:
            out.append(chunk)
            continue
        header, _, body = chunk["text"].partition("\n")
        sub = _split_by_lines(body, start_line=chunk["line"])
        # El hard-split es solo para el caso patologico: UNA linea que por si
        # sola pasa del tope (docs convertidos de Word, parrafos sin saltos).
        # Aplicarlo a todo partia palabras por la mitad: `_split_by_lines` ya
        # devuelve el texto con su cabecera `[parte N/M]` incorporada, asi que
        # un trozo mide el tope MAS esa cabecera, y el hard-split recortaba ese
        # sobrante en un fragmento de basura. Caso real en doc/DATABASE.md: un
        # chunk de 61 caracteres que empezaba a mitad de la palabra "aborted".
        # El tope es una decision de troceado, no un limite de la API
        # (text-embedding-3-small acepta ~32k chars), asi que rebasarlo por la
        # cabecera es inofensivo; cortar una palabra no.
        for sg in sub:
            if max((len(l) for l in sg["text"].split("\n")), default=0) > CODE_CHUNK_MAX_CHARS:
                piezas = _hard_split(sg["text"], CODE_CHUNK_MAX_CHARS)
            else:
                piezas = [sg["text"]]
            for piece in piezas:
                out.append({"text": f"{header}\n{piece}", "line": sg["line"]})
    return out


def parse_business_rules(md_text: str) -> list[str]:
    """Pillar 6 — B-LOGIC.md. Envoltorio sobre `parse_markdown_sections`.

    Devuelve solo los textos: el formato de sus chunks no cambia
    (`BUSINESS_RULE: [breadcrumb]\n<cuerpo>`) y sus tests siguen valiendo.
    """
    return [c["text"] for c in parse_markdown_sections(md_text, "BUSINESS_RULE")]


async def index_business_rules(
    project_name: str,
    branch: str,
    table,
    project_hashes: dict,
    records_sink: list,
    solo: list[str] | None = None,
) -> int:
    """Pillar 6 — indexa las reglas de negocio (ver `business_logic_files`) por secciones como
    type='business_rule'. `solo` limita a esos ficheros (incremental). Devuelve las secciones
    indexadas; 0 si no hay docs de negocio, que es un caso normal: se salta y listo."""
    ficheros = [f for f in business_logic_files() if solo is None or f in solo]
    print(f"\n🧠 [Pillar 6 — Business Logic] Looking for business rules in {BUSINESS_DOCS_DIR}/ "
          f"(and {BUSINESS_LOGIC_FILENAME})...")
    if not ficheros:
        print("    ℹ️  No business-rule documents: skipped.")
        return 0
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    total = 0
    for ruta in ficheros:
        try:
            with open(ruta, "r", encoding="utf-8", errors="ignore") as _f:
                md_text = _f.read()
        except OSError as e:
            print(f"    ⚠️ Could not read {ruta}: {e}")
            continue
        file_hash = get_file_hash(md_text)
        if project_hashes.get(f"business_rule::{ruta}") == file_hash:
            print(f"    ⏩ {ruta} unchanged — skipped (hash cache hit).")
            continue
        sections = parse_business_rules(md_text)
        if not sections:
            print(f"    ⚠️ {ruta} produced no sections (missing ##/### headings?)")
            continue
        results = await asyncio.gather(*[get_embedding_async(t) for t in sections], return_exceptions=True)
        ok = 0
        for text, vec in zip(sections, results):
            if isinstance(vec, Exception):
                print(f"        ⚠️ Section skipped, embedding error ({type(vec).__name__}): "
                      f"{text.split(chr(10), 1)[0][:120]}")
                continue
            records_sink.append(CodeIndex(
                vector=vec, text=text, path=ruta,
                project=project_name, branch=branch, type="business_rule",
                indexed_at=now_iso, file_hash=file_hash, commit_sha=_COMMIT_SHA,
            ))
            ok += 1
        if ok:
            project_hashes[f"business_rule::{ruta}"] = file_hash
        print(f"    📄 {ruta}: {ok}/{len(sections)} sections")
        total += ok
    print(f"    ✅ {total} business rules indexed as type='business_rule' ({len(ficheros)} documents).")
    return total


# =============================================================================
# PHP / LARAVEL — db_impact y deps
#
# POR QUE EXISTE ESTO. Las regex de db_impact buscaban `.save(` CON PUNTO, o sea
# TypeORM y Mongoose. PHP escribe `->save()` y `Model::create()`, asi que en los
# cuatro proyectos Laravel los pilares db_impact y deps salian
# a CERO — no por no haber nada, sino porque el extractor solo hablaba
# JavaScript. En un proyecto Laravel eran 138 `::create(`, 120 `Schema::table(`, 61
# `Schema::create(`, 60 `DB::table(` y 132 `__construct(` invisibles.
#
# Y el cero MIENTE: se lee como "este codigo no toca la base de datos".
#
# El codigo igualmente se recupera por el pilar de snippets (probado: una query
# por StorePaymentAction devuelve el `Payment::create`, el `->attach` y el
# `->save`). Lo que faltaba es la pregunta INVERSA, que es la que no se puede
# contestar leyendo un fichero: "que de los 1.200 ficheros toca la tabla
# invoices". Eso es un indice, y es justo lo que un RAG debe aportar.
_PHP_SCALARS = frozenset({
    "int", "integer", "float", "double", "string", "bool", "boolean", "array",
    "callable", "iterable", "object", "mixed", "void", "null", "false", "true",
    "self", "static", "parent", "never",
    # Closure y los tipos de coleccion no son dependencias inyectadas.
    "closure", "generator",
})

# Escrituras estaticas de Eloquent: `Payment::create([...])`.
_PHP_MODEL_WRITE_RE = re.compile(
    r'\b([A-Z]\w*)::(create|make|updateOrCreate|firstOrCreate|firstOrNew|insert|'
    r'insertGetId|insertOrIgnore|upsert|updateOrInsert|destroy|truncate|forceDelete)\s*\(')
# Lecturas estaticas: el WHERE de una lectura tambien es contrato (ver V11.9.84).
_PHP_MODEL_READ_RE = re.compile(
    r'\b([A-Z]\w*)::(where|whereIn|whereNull|whereHas|find|findOrFail|findMany|'
    r'query|all|get|first|firstWhere|with|count|sum|exists|pluck|select)\s*\(')
# Query Builder: `DB::table('surgery_types')->insert([...])`. La tabla es
# literal, asi que es mas preciso que el camino Eloquent.
_PHP_DB_TABLE_RE = re.compile(
    r'DB::(?:connection\s*\([^)]*\)\s*->\s*)?table\s*\(\s*[\'"]([\w.]+)[\'"]')
_PHP_DB_WRITE_OPS = re.compile(
    r'->\s*(insert|insertGetId|insertOrIgnore|update|updateOrInsert|upsert|delete|'
    r'truncate|increment|decrement)\s*\(')
# DDL: `Schema::create('invoices', ...)`. Es el esquema, el dato mas duro que
# hay sobre que tablas existen y quien las define.
_PHP_SCHEMA_RE = re.compile(
    r'Schema::(?:connection\s*\([^)]*\)\s*->\s*)?'
    r'(create|table|drop|dropIfExists|rename|dropColumn)\s*\(\s*[\'"]([\w.]+)[\'"]')
# Escrituras sobre una instancia o una relacion: `$invoice->save()`,
# `$payment->invoices()->attach(...)`. El nombre de la relacion se emite tal
# cual: la tabla pivote no se puede deducir sin leer el modelo.
_PHP_INSTANCE_WRITE_RE = re.compile(
    r'->\s*(save|saveMany|update|delete|forceDelete|restore|push|associate|'
    r'dissociate|attach|detach|sync|syncWithoutDetaching|toggle|'
    r'updateExistingPivot|increment|decrement)\s*\(')
_PHP_RELATION_WRITE_RE = re.compile(
    r'->\s*(\w+)\s*\(\s*\)\s*->\s*(attach|detach|sync|syncWithoutDetaching|'
    r'create|createMany|save|saveMany|updateExistingPivot|delete|update)\s*\(')
# Columnas de una migracion: `$table->string('number')`. V11.9.116 — la lista
# era corta (sin char, mediumText, unsignedInteger, time, year, ulid...), y los
# tipos que crean DOS columnas (`morphs('payable')` -> payable_id +
# payable_type) se publicaban como una sola llamada `payable`, que no existe.
_PHP_TIPOS_COLUMNA = (
    "bigIncrements|bigInteger|binary|boolean|char|dateTimeTz|dateTime|date|decimal|"
    "double|enum|float|foreignId|foreignUlid|foreignUuid|geography|geometry|id|"
    "increments|integer|ipAddress|json|jsonb|longText|macAddress|mediumIncrements|"
    "mediumInteger|mediumText|set|smallIncrements|smallInteger|string|text|timeTz|"
    "time|timestampTz|timestamp|tinyIncrements|tinyInteger|tinyText|unsignedBigInteger|"
    "unsignedDecimal|unsignedInteger|unsignedMediumInteger|unsignedSmallInteger|"
    "unsignedTinyInteger|ulid|uuid|year")
_PHP_COLUMN_RE = re.compile(
    r'->\s*(?:' + _PHP_TIPOS_COLUMNA + r')\s*\(\s*[\'"](\w+)[\'"]')
# `morphs('payable')` y familia: dos columnas, `<nombre>_id` y `<nombre>_type`.
_PHP_MORPHS_RE = re.compile(
    r'->\s*(?:nullable)?(?:Ulid|Uuid)?(?:morphs|Morphs)\s*\(\s*[\'"](\w+)[\'"]')
# Columnas implicitas, sin nombre en la llamada.
_PHP_COLUMNAS_IMPLICITAS = (
    (re.compile(r'->\s*(?:nullableTimestamps|timestampsTz|timestamps)\s*\(\s*\)'),
     ["created_at", "updated_at"]),
    (re.compile(r'->\s*softDeletes(?:Tz)?\s*\(\s*\)'), ["deleted_at"]),
    (re.compile(r'->\s*rememberToken\s*\(\s*\)'), ["remember_token"]),
    (re.compile(r'->\s*id\s*\(\s*\)'), ["id"]),
)
# Lo que el up() QUITA o RENOMBRA. Sin esto, una migracion que borra
# `payer_id` y crea `payable_*` se leia como si `payer_id` siguiera alli.
_PHP_DROP_COLUMN_RE = re.compile(r'->\s*dropColumn\s*\(([^;]*?)\)\s*;')
_PHP_DROP_MORPHS_RE = re.compile(r'->\s*dropMorphs\s*\(\s*[\'"](\w+)[\'"]')
_PHP_RENAME_COLUMN_RE = re.compile(
    r'->\s*renameColumn\s*\(\s*[\'"](\w+)[\'"]\s*,\s*[\'"](\w+)[\'"]')
# `protected $table = 'invoices';` dentro de un modelo.
_PHP_TABLE_PROP_RE = re.compile(
    r'(?:protected|public)\s+\$table\s*=\s*[\'"]([\w.]+)[\'"]')
_PHP_CLASS_RE = re.compile(r'\bclass\s+([A-Z]\w*)')
# Los nombres en mayuscula que NO son modelos y colarian como tablas.
_PHP_NO_MODELO = frozenset({
    "DB", "Schema", "Validator", "Rule", "Str", "Arr", "Carbon", "Log", "Cache",
    "Config", "Auth", "Gate", "Hash", "Http", "Mail", "Notification", "Queue",
    "Redis", "Route", "Session", "Storage", "View", "Blade", "Artisan", "App",
    "Bus", "Event", "File", "Lang", "Password", "Request", "Response", "URL",
    "Collection", "Blueprint", "Builder", "Closure", "Exception", "Model",
    "Facade", "Crypt", "Cookie", "Date", "Process", "Vite", "Number", "Context",
})


def _php_plural(palabra: str) -> str:
    """Plural a la inglesa, que es la convencion de Laravel para las tablas."""
    if palabra.endswith("y") and len(palabra) > 1 and palabra[-2] not in "aeiou":
        return palabra[:-1] + "ies"
    if palabra.endswith("s"):
        # Ya esta en plural (`..._managers`): Laravel lo deja igual, y añadir
        # "es" inventaba una tabla que no existe (`dcs_case_managerses`).
        return palabra
    if palabra.endswith(("x", "z", "ch", "sh")):
        return palabra + "es"
    return palabra + "s"


def _php_snake(nombre: str) -> str:
    s1 = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', nombre)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s1).lower()


# V11.9.123 — TypeORM: la tabla de un repositorio INYECTADO. Un servicio NestJS
# escribe por `this.epyManagementRepository.update(...)` y la tabla vive en
# otro fichero (`@Entity('epy_management') class EpyManagement`), asi que su
# DB_IMPACT salia sin tabla. En un microservicio NestJS eran todas las
# escrituras de todos los servicios: "quien escribe en `epy_management`" no
# tenia respuesta. Mismo esquema que el mapa de modelos de Laravel.
_TS_ENTITY_RE = re.compile(
    r"@(Entity|Schema)\s*\(\s*(?:['\"`]([\w.]+)['\"`]"
    r"|\{[^}]*?\b(?:name|tableName|collection)\s*:\s*['\"`]([\w.]+)['\"`][^}]*\})?[^)]*\)"
    r"[\s\S]{0,600}?\bclass\s+(\w+)")
_TS_REPO_INYECTADO_RE = re.compile(
    r"@Inject(?:Repository|Model)\(\s*(\w+)(?:\.name)?\s*(?:,[^)]*)?\)\s*"
    r"(?:(?:private|public|protected|readonly)\s+)*(\w+)\s*[?:]")
_TS_REPO_TIPADO_RE = re.compile(r"\b(\w+)\s*\??\s*:\s*(?:Repository|MongoRepository|"
                                r"TreeRepository)\s*<\s*(\w+)\s*>")
_TS_REPO_HEREDADO_RE = re.compile(r"\bextends\s+\w*Repository\s*<\s*(\w+)\s*>")
_TS_CLASE_RE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)",
                          re.MULTILINE)
_TS_CLASE_REPO_RE = re.compile(r"\bclass\s+(\w+)\s+extends\s+\w*Repository\s*<\s*(\w+)\s*>")
# Un campo o parametro de constructor tipado con una clase del mapa:
# `private readonly appUserRepository: AppUserRepository`.
_TS_CAMPO_TIPADO_RE = re.compile(
    r"\b(?:private|public|protected|readonly)\s+(?:readonly\s+)?(\w+)\s*\??\s*:\s*([A-Z]\w*)\b(?!\s*<)")
_TS_REPO_LOCAL_RE = re.compile(
    r"\b(?:const|let|var)\s+(\w+)\s*=[^;\n]*?getRepository\s*(?:<\s*\w+\s*>)?\(\s*(\w+)\s*\)")
_TS_RECEPTOR_RE = re.compile(
    r"(\bthis\s*\.\s*)?\b(\w+)\s*\.\s*(?:update|save|insert|upsert|create|delete|"
    r"remove|softDelete|softRemove|restore|increment|decrement|createQueryBuilder|"
    r"findOneAndUpdate|findByIdAndUpdate|updateOne|updateMany|insertMany|"
    r"deleteOne|deleteMany|bulkWrite|replaceOne)\s*\(")
_TS_ENTIDAD_ARG_RE = re.compile(
    r"(?:getRepository\s*(?:<\s*\w+\s*>)?|\.(?:save|update|insert|upsert|delete|remove|"
    r"softDelete|increment|decrement|into|from))\s*\(\s*([A-Z]\w*)\s*[,)]")


@functools.lru_cache(maxsize=4)
def _ts_tablas_de_entidades(raiz: str = ".") -> dict[str, str]:
    """Clase de entidad -> tabla, leyendo las `@Entity` del proyecto.

    Sin nombre (`@Entity()`), TypeORM usa el snake_case de la clase
    (DefaultNamingStrategy). Una `@Schema()` de Mongoose sin `collection` se
    deja fuera: su nombre por defecto pasa por un pluralizador que no vale la
    pena imitar, y una tabla inventada es peor que ninguna."""
    mapa: dict[str, str] = {}
    _repos_propios: list[tuple[str, str]] = []
    for dirpath, dirnames, fnames in os.walk(raiz):
        # A source module named `log` can contain TypeORM entities. This
        # metadata scan reads only TS/JS declarations, never runtime log files.
        allowed = set(prune_walk_dirs(dirnames)) | {'log'}
        dirnames[:] = [name for name in dirnames if name in allowed]
        for fn in fnames:
            if not fn.endswith((".ts", ".js", ".mts", ".cts")) or fn.endswith(".d.ts"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read(16384)
            except OSError:
                continue
            if "@Entity" in txt or "@Schema" in txt:
                for _m in _TS_ENTITY_RE.finditer(txt):
                    _tipo, _n1, _n2, _clase = _m.groups()
                    _tabla = _n1 or _n2 or (_php_snake(_clase) if _tipo == "Entity" else None)
                    if _tabla:
                        mapa.setdefault(_clase, _tabla.split(".")[-1])
            if "Repository" in txt:
                _repos_propios += _TS_CLASE_REPO_RE.findall(txt)
                # El envoltorio: una clase propia que no hereda pero inyecta UN
                # repositorio (`class CollectRepository { constructor(
                # @InjectRepository(Collect) ...) }`). Con dos o mas no se sabe
                # cual devuelve, y se deja sin mapear.
                _clases = _TS_CLASE_RE.findall(txt)
                _inyectadas = set(re.findall(r"@InjectRepository\(\s*(\w+)", txt))
                if len(_clases) == 1 and len(_inyectadas) == 1:
                    _repos_propios.append((_clases[0], next(iter(_inyectadas))))
    # Los repositorios propios (`class AppUserRepository extends
    # Repository<AppUser>`), que se inyectan por tipo y sin decorador: asi esta
    # hecho un grupo de servicios NestJS entero. Van al mismo mapa, con la tabla de su entidad.
    for _repo, _ent in _repos_propios:
        if _ent in mapa:
            mapa.setdefault(_repo, mapa[_ent])
    return mapa


def _ts_repos_del_fichero(texto: str, entidades: dict[str, str] | None = None) -> dict[str, str]:
    """Variable (o `this`, si la clase hereda de un repositorio) -> entidad.

    `this` cubre `extends Repository<X>` y tambien la base propia del
    proyecto (`extends BaseRepository<X>`, que expone `this.repository`): en
    un microservicio NestJS es como estan hechos todos los repositorios."""
    _repos: dict[str, str] = {}
    for _ent, _var in _TS_REPO_INYECTADO_RE.findall(texto):
        _repos.setdefault(_var, _ent)
    for _var, _ent in _TS_REPO_TIPADO_RE.findall(texto):
        _repos.setdefault(_var, _ent)
    _her = _TS_REPO_HEREDADO_RE.search(texto)
    if _her:
        _repos.setdefault("this", _her.group(1))
    if entidades:
        for _var, _tipo in _TS_CAMPO_TIPADO_RE.findall(texto):
            if _tipo in entidades:
                _repos.setdefault(_var, _tipo)
    return _repos


def _ts_entidad_del_receptor(con_this: str | None, var: str,
                             repos: dict[str, str], locales: dict[str, str]) -> str | None:
    """La entidad de `var` en `var.save(` o `this.var.save(`. Un miembro sin
    declarar en una clase que hereda de un repositorio (`this.repository`, que
    viene de la base) es el repositorio de la propia clase."""
    if var in locales:
        return locales[var]
    if var in repos:
        return repos[var]
    if (con_this or var == "this") and "this" in repos:
        return repos["this"]
    return None


_OPS_ORM_RE = re.compile(
    r"\.(update|save|insert|upsert|bulkCreate|create|"
    r"findOneAndUpdate|findByIdAndUpdate|findOneAndReplace|findOneAndDelete|"
    r"updateOne|updateMany|insertOne|insertMany|deleteOne|deleteMany|"
    r"replaceOne|bulkWrite|remove|destroy|delete|softDelete|softRemove|restore|"
    r"increment|decrement)\s*\(")
# Receptores que NO son la base de datos: `this.recognitionService.upsert(...)`
# es delegar en otro servicio, cuya escritura ya tiene su propia linea.
_NO_ES_REPO_RE = re.compile(
    r"(?i)(?:service|client|http|httpservice|api|gateway|provider|emitter|queue|"
    r"cache|publisher|logger|bus|controller|helper|utils?)$")
# Nombres que tambien son de Map, Set o de un cliente HTTP: solo cuentan si los
# recibe un repositorio conocido (o cierran una cadena de QueryBuilder).
_OPS_SOLO_DE_REPO = {"delete", "softDelete", "softRemove", "restore",
                     "increment", "decrement"}
_TS_INYECCION_MONGOOSE_RE = re.compile(
    r"@InjectModel\([^)]*\)\s*(?:(?:private|public|protected|readonly)\s+)*(\w+)\s*[?:]")


def _ops_de_escritura(cuerpo: str, repos: dict[str, str],
                      mongoose: frozenset[str] = frozenset()) -> list[str]:
    """Las operaciones de escritura de un metodo ORM, por el receptor de cada
    llamada. Antes era toda `.update(`/`.save(`/`.createQueryBuilder(` del
    cuerpo, de quien fuera."""
    _locales = dict(_TS_REPO_LOCAL_RE.findall(cuerpo))
    _ops: list[str] = []
    for _m in _OPS_ORM_RE.finditer(cuerpo):
        _op = _m.group(1)
        _antes = cuerpo[max(0, _m.start() - 120):_m.start()]
        _rm = re.search(r"(\bthis\s*\.\s*)?\b(\w+)\s*$", _antes)
        _con_this, _rec = (_rm.group(1), _rm.group(2)) if _rm else (None, "")
        _ent = _ts_entidad_del_receptor(_con_this, _rec, repos, _locales) if _rec else None
        if _rec and _ent is None and _NO_ES_REPO_RE.search(_rec):
            continue
        if _rec == "this" and _ent is None:
            # `this.update(id, data)` en una clase que no hereda de un
            # repositorio es un metodo propio, con su propia linea de BD.
            continue
        if _op in _OPS_SOLO_DE_REPO and _ent is None:
            _ini = max(cuerpo.rfind(_c, 0, _m.start()) for _c in ";{}") + 1
            if not ("createQueryBuilder" in cuerpo[_ini:_m.start()]
                    and _op in ("delete", "softDelete")):
                continue
        if _op == "create" and _ent is not None and _rec not in mongoose:
            # TypeORM `repo.create(dto)` arma la entidad, no escribe: lo que
            # escribe es el `save` que la sigue.
            continue
        if _op not in _ops:
            _ops.append(_op)
    return _ops


# Variable local con entidad conocida: `const p = await manager.findOne(TeamPlayer,
# ...)`, `userCredits = manager.create(UserCredits, {...})`, `const t = new
# CreditTransaction()`. Y la escritura que la recibe: `manager.save(p)`.
_TS_VAR_ENTIDAD_RE = re.compile(
    r"\b(\w+)\s*(?::\s*[\w<>\[\]| ]+)?=\s*(?:await\s+)?(?:new\s+([A-Z]\w*)\s*\(|"
    r"[\w.]+\.(?:findOne\w*|create|preload|merge)\s*\(\s*([A-Z]\w*)\s*[,)])")
# `const team = await this.fetchTeamForUser(...)` (metodo propio, por su tipo de
# retorno) y `const players = await this.teamPlayerRepository.findByTeamId(...)`
# (un metodo del repositorio devuelve su entidad).
_TS_VAR_DE_LLAMADA_RE = re.compile(
    r"\b(\w+)\s*(?::\s*[\w<>\[\]| ]+)?=\s*(?:await\s+)?this\s*\.\s*(\w+)"
    r"(?:\s*\.\s*(\w+))?\s*\(")
_TS_RETORNO_RE = re.compile(
    r"\b(\w+)\s*\([^()]*\)\s*:\s*Promise\s*<\s*([A-Z]\w*)\s*(?:\[\s*\])?\s*(?:\|\s*null\s*)?>")
_TS_ESCRITURA_DE_VAR_RE = re.compile(
    r"\.(?:save|remove|softRemove|insert|upsert|recover)\s*\(\s*(\w+)\s*[,)]")


def _ts_tablas_escritas(cuerpo: str, repos: dict[str, str],
                        entidades: dict[str, str],
                        retornos: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(tablas, entidades sin tabla conocida) a las que escribe un metodo: por
    el repositorio que recibe la llamada, por `getRepository(X)`, por la API de
    EntityManager (`manager.save(X, ...)`) y del QueryBuilder (`.update(X)`,
    `.into(X)`), y por la variable que se guarda (`manager.save(p)` con `p`
    sacado de `manager.findOne(TeamPlayer, ...)`).

    Lo segundo es para Mongoose sin `collection`: su tabla no se inventa, pero
    el modelo (`Country`) es un dato y se publica como tal."""
    _locales = dict(_TS_REPO_LOCAL_RE.findall(cuerpo))
    _ents: list[str] = []
    for _m in _TS_RECEPTOR_RE.finditer(cuerpo):
        _e = _ts_entidad_del_receptor(_m.group(1), _m.group(2), repos, _locales)
        if _e:
            _ents.append(_e)
    _ents += _TS_ENTIDAD_ARG_RE.findall(cuerpo)
    _vars: dict[str, str] = {}
    for _v, _e_new, _e_api in _TS_VAR_ENTIDAD_RE.findall(cuerpo):
        _vars.setdefault(_v, _e_new or _e_api)
    for _v, _miembro, _metodo in _TS_VAR_DE_LLAMADA_RE.findall(cuerpo):
        _e = (repos.get(_miembro) if _metodo else (retornos or {}).get(_miembro))
        if _e:
            _vars.setdefault(_v, _e)
    for _v in _TS_ESCRITURA_DE_VAR_RE.findall(cuerpo):
        if _v in _vars:
            _ents.append(_vars[_v])
    _out: list[str] = []
    _sin: list[str] = []
    for _e in _ents:
        _t = entidades.get(_e)
        if _t:
            if _t not in _out:
                _out.append(_t)
        elif _e not in _sin:
            _sin.append(_e)
    return _out, _sin


@functools.lru_cache(maxsize=4)
def _php_tablas_de_modelos(raiz: str = ".") -> dict[str, str]:
    """Modelo -> tabla, leyendo los modelos del proyecto.

    Laravel deriva la tabla del nombre de la clase (snake_case en plural) salvo
    que el modelo declare `protected $table`. Leer esa propiedad es lo unico que
    distingue una suposicion de un dato, asi que se lee: sin esto, un modelo con
    tabla propia se indexaria bajo un nombre que no existe en la base.
    """
    mapa: dict[str, str] = {}
    for sub in ("app/Models", "app"):
        base = os.path.join(raiz, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, fnames in os.walk(base):
            dirnames[:] = prune_walk_dirs(dirnames)
            for fn in fnames:
                if not fn.endswith(".php"):
                    continue
                try:
                    with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as fh:
                        txt = fh.read(8192)
                except OSError:
                    continue
                if "extends Model" not in txt and "extends Authenticatable" not in txt:
                    continue
                clase = _PHP_CLASS_RE.search(txt)
                if not clase:
                    continue
                prop = _PHP_TABLE_PROP_RE.search(txt)
                mapa[clase.group(1)] = (prop.group(1) if prop
                                        else _php_plural(_php_snake(clase.group(1))))
        if mapa:
            break
    return mapa


def _php_tabla(modelo: str, mapa: dict[str, str]) -> str:
    return mapa.get(modelo) or _php_plural(_php_snake(modelo))


def _db_impact_php(method_name: str, body: str, path: str, mapa: dict[str, str]) -> str | None:
    """Una entrada DB_IMPACT para un metodo PHP, en el MISMO formato que el
    camino JS/TS para que el pilar se lea igual venga de donde venga."""
    # V11.9.116 — el `down()` de una migracion es el ROLLBACK, no el esquema.
    # Medido en un proyecto Laravel: `add_payable_fields_to_payments` borra payer_id en su
    # up() y lo recrea en su down(), y el indice publicaba
    # `down ... tables=[payments] columns=[payer_id]` como un dato mas: el
    # agente concluia que payments tiene payer_id, justo lo contrario.
    if method_name == "down" and "/migrations/" in path.replace("\\", "/"):
        return None
    ops: set[str] = set()
    tablas: list[str] = []
    via: list[str] = []
    modelos: list[str] = []

    def _add_tabla(t: str):
        if t and t.lower() not in [x.lower() for x in tablas]:
            tablas.append(t)

    for m in _PHP_MODEL_WRITE_RE.finditer(body):
        modelo, op = m.group(1), m.group(2)
        if modelo in _PHP_NO_MODELO:
            continue
        if not mapa or modelo not in mapa:
            # Sin modelos Eloquent (Symfony) o clase que no es un modelo:
            # `JsonResponse::create()` no es una escritura en `json_responses`.
            continue
        ops.add(op.upper())
        _add_tabla(_php_tabla(modelo, mapa))
        if modelo not in modelos:
            modelos.append(modelo)
        if (lit := f"{modelo}::{op}()") not in via:
            via.append(lit)

    for m in _PHP_DB_TABLE_RE.finditer(body):
        tabla = m.group(1)
        cola = body[m.end():m.end() + 400]
        escrituras = _PHP_DB_WRITE_OPS.findall(cola)
        if escrituras:
            ops.update(o.upper() for o in escrituras)
            _add_tabla(tabla)
            if (lit := f"DB::table('{tabla}')->{escrituras[0]}()") not in via:
                via.append(lit)

    for m in _PHP_SCHEMA_RE.finditer(body):
        op, tabla = m.group(1), m.group(2)
        ops.add(f"SCHEMA_{op.upper()}")
        _add_tabla(tabla)
        if (lit := f"Schema::{op}('{tabla}')") not in via:
            via.append(lit)

    for m in _PHP_RELATION_WRITE_RE.finditer(body):
        rel, op = m.group(1), m.group(2)
        if rel in ("where", "query", "get", "first"):
            continue
        ops.add(op.upper())
        _add_tabla(f"{rel} (relación)")
        if (lit := f"->{rel}()->{op}()") not in via:
            via.append(lit)

    if not ops:
        # Escritura sobre instancia sin relacion nombrada (`$invoice->save()`):
        # la tabla no se puede deducir del cuerpo, pero la OPERACION si, y
        # callarla deja el metodo fuera del indice. Se emite con la tabla del
        # modelo del propio fichero si el nombre del fichero es un modelo.
        sueltas = _PHP_INSTANCE_WRITE_RE.findall(body)
        if not sueltas:
            return None
        ops.update(o.upper() for o in sueltas)
        propio = os.path.splitext(os.path.basename(path))[0]
        if propio in mapa:
            _add_tabla(mapa[propio])
            modelos.append(propio)
        via.append(f"->{sueltas[0]}()")

    lecturas: list[str] = []
    for m in _PHP_MODEL_READ_RE.finditer(body):
        modelo = m.group(1)
        if modelo in _PHP_NO_MODELO:
            continue
        t = _php_tabla(modelo, mapa)
        if t.lower() not in [x.lower() for x in tablas] and t not in lecturas:
            lecturas.append(t)

    columnas = []
    for m in _PHP_COLUMN_RE.finditer(body):
        if m.group(1) not in columnas:
            columnas.append(m.group(1))
    for m in _PHP_MORPHS_RE.finditer(body):
        for _c in (f"{m.group(1)}_id", f"{m.group(1)}_type"):
            if _c not in columnas:
                columnas.append(_c)
    for _rx, _cs in _PHP_COLUMNAS_IMPLICITAS:
        if _rx.search(body):
            columnas.extend(_c for _c in _cs if _c not in columnas)
    quitadas, renombradas = [], []
    for m in _PHP_DROP_COLUMN_RE.finditer(body):
        quitadas.extend(_c for _c in re.findall(r"['\"](\w+)['\"]", m.group(1))
                        if _c not in quitadas)
    for m in _PHP_DROP_MORPHS_RE.finditer(body):
        quitadas.extend(_c for _c in (f"{m.group(1)}_id", f"{m.group(1)}_type")
                        if _c not in quitadas)
    for m in _PHP_RENAME_COLUMN_RE.finditer(body):
        renombradas.append(f"{m.group(1)} -> {m.group(2)}")

    partes = [f"DB_IMPACT: {method_name} ops=[{', '.join(sorted(ops))}]",
              f"tables=[{', '.join(tablas) if tablas else 'no resuelta'}]"]
    if modelos:
        partes.append(f"models=[{', '.join(modelos)}]")
    if via:
        partes.append("via=[" + " | ".join(via[:4]) + "]")
    if lecturas:
        partes.append(f"reads=[{', '.join(lecturas[:5])}]")
    if columnas:
        partes.append(f"columns=[{', '.join(columnas[:16])}]")
    if quitadas:
        partes.append(f"dropped=[{', '.join(quitadas[:12])}]")
    if renombradas:
        partes.append(f"renamed=[{', '.join(renombradas[:8])}]")
    return " ".join(partes) + f" [{path}]"


# V11.9.114 — SUPABASE. Ni supabase-js (`.from('t').update(...)`) ni el cliente
# Python (`sb.table('t').update(...)`) contaban como acceso a BD. un proyecto Python es
# entero Supabase: sus escrituras salian por casualidad (la regex vieja casaba
# palabras sueltas) y SIN tabla. La tabla esta en el `.from('t')`, y los
# filtros encadenados (`.eq('status', x)`, `.is('deleted_at', null)`) son el
# WHERE, que es justo lo que el pilar promete.
_SUPA_CADENA_RE = re.compile(r"\.(?:from|table)\(\s*['\"`](\w+)['\"`]\s*\)")
_SUPA_ESLABON_RE = re.compile(r"\s*\.\s*\w+\s*\(")


def _supa_cadena(texto: str, ini: int) -> str:
    """Los eslabones `.x(...)` que siguen a `.from('t')`, con parentesis
    equilibrados a cualquier profundidad. Una regex no cuenta parentesis: con
    un nivel de anidado se perdia `.update({ s: this.f(p, m.get(id)) })`."""
    _fin = ini
    while True:
        _m = _SUPA_ESLABON_RE.match(texto, _fin)
        if not _m:
            return texto[ini:_fin]
        _i, _prof, _cad = _m.end(), 1, None
        while _i < len(texto) and _prof:
            _c = texto[_i]
            if _cad:
                if _c == "\\":
                    _i += 1
                elif _c == _cad:
                    _cad = None
            elif _c in "'\"`":
                _cad = _c
            elif _c == "(":
                _prof += 1
            elif _c == ")":
                _prof -= 1
            _i += 1
        if _prof:
            return texto[ini:_fin]
        _fin = _i
_SUPA_OP_RE = re.compile(r"\.\s*(select|insert|update|upsert|delete)\s*\(")
_SUPA_FILTRO_RE = re.compile(
    r"\.\s*(eq|neq|gt|gte|lt|lte|is|in|like|ilike|not|contains|filter|match)\s*\(")


def _args_equilibrados(texto: str, ini: int,
                       comentarios: bool = False) -> tuple[list[str], int]:
    """Argumentos de nivel superior desde `ini` (justo tras el `(`) hasta su
    `)`, respetando parentesis, corchetes, llaves y cadenas.

    `comentarios=True` salta `// ...` y `/* ... */` (lenguajes con sintaxis C).
    No es el defecto porque en Python `//` es la division entera."""
    _args, _buf, _prof, _cad, _i = [], [], 0, None, ini
    while _i < len(texto):
        _c = texto[_i]
        if _cad:
            _buf.append(_c)
            if _c == "\\" and _i + 1 < len(texto):
                _buf.append(texto[_i + 1]); _i += 1
            elif _c == _cad:
                _cad = None
        elif comentarios and _c == "/" and texto[_i + 1:_i + 2] in ("/", "*"):
            # Un `// it's` dentro de un objeto abria una cadena que no se
            # cerraba nunca, y una coma comentada partia una propiedad.
            _fin_c = (texto.find("\n", _i) if texto[_i + 1] == "/"
                      else texto.find("*/", _i + 2))
            _i = len(texto) if _fin_c == -1 else (
                _fin_c if texto[_i + 1] == "/" else _fin_c + 2)
            continue
        elif _c in "'\"`":
            _cad = _c; _buf.append(_c)
        elif _c in "([{":
            _prof += 1; _buf.append(_c)
        elif _c in ")]}":
            if _prof == 0:
                _args.append("".join(_buf).strip())
                return [a for a in _args if a], _i + 1
            _prof -= 1; _buf.append(_c)
        elif _c == "," and _prof == 0:
            _args.append("".join(_buf).strip()); _buf = []
        else:
            _buf.append(_c)
        _i += 1
    return [], len(texto)


# V11.9.123 — las claves de un literal de objeto, leidas como objeto. Se
# sacaban con `(\w+)\s*:` sobre el texto hasta la primera `}`, y en
# un microservicio NestJS salian columnas que no existen:
# `exemptIva: data.exemptIva ? 1 : 0` publicaba la columna `1` (el `1 :` del
# ternario), el string `'a:0:{}'` cerraba el objeto antes de tiempo y daba las
# columnas `a` y `0`, y una propiedad abreviada (`{ clientId, ... }`) no salia
# nunca. Ahora se trocea por comas de nivel superior, fuera de cadenas.
_CLAVE_OBJ_RE = re.compile(r"""^(?:(['"])([\w$]+)\1|([\w$]+))\s*:(?!:)""")
_IDENT_SUELTO_RE = re.compile(r"[A-Za-z_$][\w$]*")


def _claves_de_objeto(arg: str, comentarios: bool = False, _prof: int = 0) -> list[str]:
    """Claves de nivel superior de `{...}` (o del primer objeto de `[{...}]`).
    Un argumento que no es un literal de objeto no tiene claves que leer."""
    _a = arg.strip()
    if _a.startswith("["):  # insertMany([{...}, {...}]): las del primero
        _a = _a[1:].lstrip()
    if not _a.startswith("{") or _prof > 2:
        return []
    _partes, _ = _args_equilibrados(_a, 1, comentarios)
    _out = []
    for _p in _partes:
        if _p.startswith("..."):
            continue
        _m = _CLAVE_OBJ_RE.match(_p)
        if _m:
            _k = _m.group(2) or _m.group(3)
            if _k.startswith("$"):
                # Mongo: `{ $set: {...}, $inc: {...} }` -> las del operador.
                _out.extend(_claves_de_objeto(_p[_m.end():], comentarios, _prof + 1))
            elif not _k.isdigit():
                _out.append(_k)
        elif _IDENT_SUELTO_RE.fullmatch(_p):
            _out.append(_p)  # abreviada: `{ clientId }`
    return _out


_ESCRITURA_ORM_RE = re.compile(
    r"\.(update|save|insert|upsert|bulkCreate|create|findOneAndUpdate|"
    r"findByIdAndUpdate|findOneAndReplace|updateOne|updateMany|insertOne|"
    r"insertMany|replaceOne|set|values)\s*\(")
# Lenguajes donde `//` y `/* */` son comentario (en Python `//` divide).
_EXT_COMENTARIO_C = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
                     ".vue", ".php", ".java", ".go", ".rs", ".cs", ".kt", ".swift",
                     ".dart", ".scala"}
# Los que llevan el filtro delante y los valores en el segundo argumento.
_VALORES_EN_SEGUNDO = {"findOneAndUpdate", "findByIdAndUpdate", "findOneAndReplace",
                       "updateOne", "updateMany", "replaceOne"}


def _columnas_escritas(texto: str, comentarios: bool = False,
                       ops: tuple[str, ...] | None = None) -> list[str]:
    """Columnas que escriben las llamadas de ORM del texto, en orden y sin
    repetir. `update(criterio, valores)` es TypeORM; `update(valores, { where })`
    es Sequelize; `update(valores)` es Knex o el QueryBuilder."""
    _cols: list[str] = []
    for _m in _ESCRITURA_ORM_RE.finditer(texto):
        _op = _m.group(1)
        if ops and _op not in ops:
            continue
        _args, _ = _args_equilibrados(texto, _m.end(), comentarios)
        if len(_args) >= 2 and re.fullmatch(r"[A-Z]\w*", _args[0]):
            # EntityManager: `manager.update(User, criterio, valores)`, con la
            # entidad delante de los mismos argumentos que el repositorio.
            _args = _args[1:]
        if not _args:
            continue
        if _op == "update":
            _val = (_args[1] if len(_args) >= 2
                    and "where" not in _claves_de_objeto(_args[1], comentarios)
                    else _args[0])
        elif _op in _VALORES_EN_SEGUNDO:
            if len(_args) < 2:
                continue
            _val = _args[1]
        else:
            _val = _args[0]
        for _k in _claves_de_objeto(_val, comentarios):
            if _k not in _cols:
                _cols.append(_k)
    return _cols


def _hasta_parentesis_sin_abrir(texto: str) -> str:
    """Corta en el primer `)` que no abrio el propio texto. Un WHERE de una
    subconsulta (`ca.id = (SELECT MIN(id) FROM t WHERE client_id = c.Id)`) se
    publicaba como `client_id = c.Id)`, con el parentesis de fuera."""
    _p = 0
    for _i, _c in enumerate(texto):
        if _c == "(":
            _p += 1
        elif _c == ")":
            if _p == 0:
                return texto[:_i].rstrip()
            _p -= 1
    return texto
# `.rpc('fn')`: la llamada a una funcion de Postgres. Es donde vive buena parte
# de la logica de un proyecto Supabase (un proyecto Python: 142 llamadas a 499 funciones), y
# sin esto `consensusFor` no dejaba rastro de BD: el summarizer se invento que
# hacia un SELECT de una tabla.
_SUPA_RPC_RE = re.compile(r"\.rpc\(\s*['\"`](\w+)['\"`]")
_SUPA_OPS_SQL = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=",
                 "is": "IS", "in": "IN", "like": "LIKE", "ilike": "ILIKE",
                 "contains": "@>", "not": "NOT", "filter": "", "match": "MATCH"}


def _supabase_accesos(texto: str) -> list[tuple[str, str, list[str], list[str]]]:
    """[(op, tabla, columnas, filtros)] de cada cadena `.from('t')...`."""
    _out = []
    for _m in _SUPA_CADENA_RE.finditer(texto):
        _tabla, _cadena = _m.group(1), _supa_cadena(texto, _m.end())
        _ops = _SUPA_OP_RE.findall(_cadena)
        if not _ops:
            continue
        _op = next((o for o in ("delete", "upsert", "update", "insert") if o in _ops), "select")
        # Claves con o sin comillas: `{ a: 1 }` (JS) y `{"a": 1}` (Python).
        _cols = _columnas_escritas(_cadena, ops=("update", "insert", "upsert"))[:10]
        _filtros = []
        for _f in _SUPA_FILTRO_RE.finditer(_cadena):
            _a, _ = _args_equilibrados(_cadena, _f.end())
            if not _a or not re.fullmatch(r"['\"`][\w.]+['\"`]", _a[0]):
                continue
            _col = _a[0].strip("'\"`")
            _op_f = _SUPA_OPS_SQL.get(_f.group(1), _f.group(1))
            _resto = _a[1:]
            if _f.group(1) in ("not", "filter") and len(_resto) >= 2:
                _sub = _resto[0].strip("'\"`").lower()
                if _f.group(1) == "not":
                    # `.not('graded_at', 'is', null)` -> `graded_at IS NOT null`:
                    # SQL que se lee como SQL. "NOT IS" no existe.
                    _op_f = {"is": "IS NOT", "in": "NOT IN", "eq": "<>",
                             "like": "NOT LIKE", "ilike": "NOT ILIKE"}.get(
                                 _sub, "NOT " + _SUPA_OPS_SQL.get(_sub, _sub.upper()))
                else:
                    _op_f = _SUPA_OPS_SQL.get(_sub, _sub.upper())
                _resto = _resto[1:]
            _v = " ".join(", ".join(_resto).split())[:80]
            _filtros.append(f"{_col} {_op_f} {_v}".strip())
        _out.append((_op, _tabla, _cols, _filtros))
    return _out



# Los tests no se indexan (should_ignore los
# excluye a proposito: su cuerpo es ruido para entender el codigo), y por eso la
# guia de implementacion decia siempre "no hay tests" aunque existieran. Cada
# fichero fuente registra sus tests HERMANOS y los casos que declaran, leidos
# del disco: suficiente para saber que actualizar, sin meter su cuerpo.
_TEST_CASO_RE = re.compile(r"""\b(?:describe|it|test)\s*(?:\.\w+\s*)?\(\s*[`'"]([^`'"\n]{2,120})[`'"]""")
_PY_TEST_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)", re.MULTILINE)


def _tests_hermanos(path: str) -> list[str]:
    """Rutas de test que acompañan a `path`, por convencion de nombre."""
    d, f = os.path.split(path)
    base, ext = os.path.splitext(f)
    if re.search(r"\.(spec|test)$", base) or f.startswith("test_"):
        return []
    cands = []
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts", ".vue"):
        for e in (".ts", ".tsx", ".js", ".jsx") if ext != ".vue" else (".ts", ".js"):
            for suf in (".spec", ".test"):
                cands += [os.path.join(d, base + suf + e), os.path.join(d, "__tests__", base + suf + e),
                          os.path.join(d, "__tests__", base + e)]
        _rel = path.split("src/", 1)
        if len(_rel) == 2:
            _r = os.path.splitext(_rel[1])[0]
            cands += [os.path.join(_rel[0], "test", _r + s2) for s2 in (".spec.ts", ".e2e-spec.ts", ".test.ts")]
    elif ext == ".py":
        cands += [os.path.join(d, "test_" + f), os.path.join(d, "tests", "test_" + f),
                  os.path.join("tests", "test_" + f), os.path.join("test", "test_" + f)]
    elif ext == ".php":
        cands += [os.path.join("tests", "Unit", base + "Test.php"), os.path.join("tests", "Feature", base + "Test.php")]
    return [c for c in dict.fromkeys(cands) if os.path.isfile(c)]


def _contrato_de_tests(path: str) -> str | None:
    tests = _tests_hermanos(path)
    if not tests:
        return None
    partes = []
    for tp in tests[:3]:
        try:
            with open(tp, encoding="utf-8", errors="ignore") as fh:
                txt = fh.read(200_000)
        except OSError:
            continue
        casos = _PY_TEST_RE.findall(txt) if tp.endswith(".py") else _TEST_CASO_RE.findall(txt)
        if tp.endswith(".php"):
            casos = re.findall(r"function\s+(test\w+)", txt)
        partes.append(f"{tp} ({len(casos)} casos): " + " | ".join(dict.fromkeys(casos[:25])))
    return (f"TESTS: {path} cubierto por " + " ;; ".join(partes)) if partes else None



# ── COLAS Y EVENTOS (V11.9.125) ─────────────────────────────────────────────
# Quién DESPACHA un mensaje/job/evento, por qué COLA va y quién lo PROCESA.
# Sin esto el RAG no podía contestar "qué pasa cuando se crea una factura en
# un monolito Symfony": el dispatch (100 ficheros), la cola SQS (messenger.yaml) y el
# handler (65 ficheros) vivían en tres sitios y ninguno estaba unido.
# Formato (contrato): `QUEUE: DISPATCH|HANDLE|JOB|ENQUEUE ...`, `EVENT: EMIT|LISTEN|BROADCAST ...`.
_PHP_DISPATCH_NEW_RE = re.compile(r"(?:->|\b)dispatch(?:Sync|Now)?\(\s*new\s+\\?([A-Z]\w*)")
_PHP_STATIC_DISPATCH_RE = re.compile(r"\b([A-Z]\w*)::dispatch(?:Sync|Now|After\w*)?\(")
_PHP_EVENT_NEW_RE = re.compile(r"\b(?:event|Event::dispatch)\(\s*new\s+\\?([A-Z]\w*)")
_PHP_BROADCAST_NEW_RE = re.compile(r"\bbroadcast\(\s*new\s+\\?([A-Z]\w*)")
_PHP_ONQUEUE_RE = re.compile(r"->onQueue\(\s*['\"]([\w.\-]+)['\"]")
_TS_EMIT_RE = re.compile(r"\b(\w*(?:[Ee]mitter|[Cc]lient|[Pp]roxy|[Bb]us|[Ee]vents?))\s*\.\s*(emit|emitAsync|send|publish)\(\s*['\"`]([\w.:\-/]+)['\"`]")
_TS_QUEUE_ADD_RE = re.compile(r"\b(\w*[Qq]ueue\w*)\s*\.\s*add(?:Bulk)?\(\s*['\"`]([\w.:\-]+)['\"`]")
_TS_CONSUMER_DEC_RE = re.compile(r"@(EventPattern|MessagePattern|OnEvent|Process|SqsMessageHandler)\(\s*['\"`]([\w.:\-/*]+)['\"`]")
_TS_PROCESSOR_RE = re.compile(r"@Processor\(\s*['\"`]([\w.:\-]+)['\"`]")


@functools.lru_cache(maxsize=4)
def _rutas_messenger(raiz: str = ".") -> dict[str, str]:
    """Symfony Messenger: clase corta del mensaje -> 'transporte (cola)'.
    Lee config/packages/**/messenger.yaml sin depender de PyYAML."""
    rutas: dict[str, str] = {}
    transportes: dict[str, str] = {}
    base = os.path.join(raiz, "config", "packages")
    if not os.path.isdir(base):
        return rutas
    for dirpath, _d, fnames in os.walk(base):
        for fn in fnames:
            if fn not in ("messenger.yaml", "messenger.yml"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as _f:
                    txt = _f.read()
            except OSError:
                continue
            for linea in txt.splitlines():
                if linea.lstrip().startswith("#"):
                    continue
                m = re.match(r"\s+([\w\-]+):\s*['\"]?([a-z]+://[^'\"\s]+)", linea)
                if m:
                    cola = re.search(r"queue\[name\]=([^&\s]+)", m.group(2))
                    transportes[m.group(1)] = (cola.group(1) if cola else m.group(2).split("?")[0])
                m = re.match(r"\s+['\"]?\\?([A-Z][\w\\]+)['\"]?:\s*['\"]?([\w\-]+)['\"]?\s*$", linea)
                if m and "\\" in m.group(1):
                    rutas[m.group(1).rsplit("\\", 1)[-1]] = m.group(2)
    return {c: (f"{t} (cola {transportes[t]})" if t in transportes else t) for c, t in rutas.items()}


def _colas_de_metodo(metodo: str, cuerpo: str, lang: str | None, path: str) -> list[str]:
    out: list[str] = []
    if lang == "php":
        ruta = _rutas_messenger()
        cola = _PHP_ONQUEUE_RE.search(cuerpo)
        sufijo_cola = f" en cola '{cola.group(1)}'" if cola else ""
        vistos = set()
        for c in _PHP_EVENT_NEW_RE.findall(cuerpo):
            out.append(f"EVENT: EMIT {c} FROM {metodo} [{path}]"); vistos.add(c)
        for c in _PHP_BROADCAST_NEW_RE.findall(cuerpo):
            out.append(f"EVENT: BROADCAST {c} FROM {metodo} [{path}]"); vistos.add(c)
        for c in _PHP_DISPATCH_NEW_RE.findall(cuerpo) + _PHP_STATIC_DISPATCH_RE.findall(cuerpo):
            if c in vistos or c in ("Event", "Bus", "Queue"):
                continue
            vistos.add(c)
            via = f" via {ruta[c]}" if c in ruta else sufijo_cola
            out.append(f"QUEUE: DISPATCH {c} FROM {metodo}{via} [{path}]")
    elif lang in ("typescript", "tsx", "javascript"):
        for rec, verbo, topic in _TS_EMIT_RE.findall(cuerpo):
            out.append(f"EVENT: EMIT '{topic}' FROM {metodo} via {rec}.{verbo} [{path}]")
        for rec, job in _TS_QUEUE_ADD_RE.findall(cuerpo):
            out.append(f"QUEUE: ENQUEUE '{job}' FROM {metodo} via {rec}.add [{path}]")
    return list(dict.fromkeys(out))


def _colas_de_fichero(texto: str, lang: str | None, path: str) -> list[str]:
    """Consumidores declarados a nivel de clase/fichero."""
    out: list[str] = []
    if lang == "php":
        ruta = _rutas_messenger()
        clase = re.search(r"\bclass\s+(\w+)", texto)
        nombre = clase.group(1) if clase else os.path.splitext(os.path.basename(path))[0]
        if re.search(r"MessageHandlerInterface|#\[AsMessageHandler", texto):
            for msg in re.findall(r"function\s+__invoke\(\s*\\?([A-Z]\w*)\s+\$", texto):
                via = f" desde {ruta[msg]}" if msg in ruta else ""
                out.append(f"QUEUE: HANDLE {msg} BY {nombre}.__invoke{via} [{path}]")
        if clase and re.search(r"\bclass\s+\w+[^{]*\bimplements\b[^{]*\bShouldQueue\b", texto):
            out.append(f"QUEUE: JOB {nombre} (ShouldQueue; se procesa en handle()) [{path}]")
        if clase and re.search(r"\bclass\s+\w+[^{]*\bimplements\b[^{]*\bShouldBroadcast(?:Now)?\b", texto):
            canales = re.findall(r"new\s+(?:Private|Presence)?Channel\(\s*['\"]([^'\"]+)", texto)
            on = f" ON {', '.join(dict.fromkeys(canales))}" if canales else ""
            out.append(f"EVENT: BROADCAST-EVENT {nombre}{on} [{path}]")
        if "/Listeners/" in path.replace("\\", "/") or re.search(r"implements[^{]*ShouldHandleEvents", texto):
            for ev in re.findall(r"function\s+handle\(\s*\\?([A-Z]\w*)\s+\$", texto):
                out.append(f"EVENT: LISTEN {ev} BY {nombre}.handle [{path}]")
        bloque = re.search(r"protected\s+\$listen\s*=\s*\[(.*?)\n\s*\];", texto, re.DOTALL)
        if bloque:
            limpio = "\n".join(l for l in bloque.group(1).splitlines() if not l.strip().startswith("//"))
            for ev, lst in re.findall(r"\\?([A-Z]\w*)::class\s*=>\s*\[(.*?)\]", limpio, re.DOTALL):
                for listener in re.findall(r"\\?([A-Z]\w*)::class", lst):
                    out.append(f"EVENT: LISTEN {ev} BY {listener} (EventServiceProvider) [{path}]")
    elif lang in ("typescript", "tsx", "javascript"):
        proc = _TS_PROCESSOR_RE.search(texto)
        for dec, topic in _TS_CONSUMER_DEC_RE.findall(texto):
            pos = texto.find(f"@{dec}(")
            m = re.search(r"\n\s*(?:async\s+)?([A-Za-z_]\w*)\s*\(", texto[pos:]) if pos >= 0 else None
            quien = m.group(1) if m else "?"
            tipo = "QUEUE: PROCESS" if dec == "Process" else "EVENT: CONSUME"
            cola = f" en cola '{proc.group(1)}'" if dec == "Process" and proc else ""
            out.append(f"{tipo} '{topic}' BY {quien}{cola} [{path}]")
    return list(dict.fromkeys(out))



# V11.9.125 — H7: el esquema de cada entidad TypeORM / Mongoose, aunque nadie la
# escriba todavía. "Tabla ORACLE ranking" o "nueva columna Partidos suspendidos"
# necesitan ver las columnas reales; antes solo salían tablas con DB_IMPACT.
_TS_PROP_DEC_RE = re.compile(
    r"@(PrimaryGeneratedColumn|PrimaryColumn|Column|CreateDateColumn|UpdateDateColumn|"
    r"DeleteDateColumn|VersionColumn|ManyToOne|OneToOne|OneToMany|ManyToMany|JoinColumn|Prop|Index)"
    r"\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)\s*(?:@\w+\s*\([^)]*\)\s*)*"
    r"(?:(?:public|private|readonly|declare)\s+)*(\w+)\s*[!?]?\s*:\s*([^;=\n]+)")


def _esquema_de_entidades(texto: str, path: str) -> list[str]:
    out = []
    for m in _TS_ENTITY_RE.finditer(texto):
        tipo, n1, n2, clase = m.groups()
        tabla = n1 or n2 or (_php_snake(clase) if tipo == "Entity" else clase)
        ini = texto.find("{", m.end())
        if ini < 0:
            continue
        prof, fin = 0, len(texto)
        for i in range(ini, len(texto)):
            if texto[i] == "{":
                prof += 1
            elif texto[i] == "}":
                prof -= 1
                if prof == 0:
                    fin = i
                    break
        cuerpo = texto[ini:fin]
        cols = []
        for d in _TS_PROP_DEC_RE.finditer(cuerpo):
            dec, args, prop, tipo_ts = d.group(1), " ".join(d.group(2).split()), d.group(3), d.group(4).strip()
            if dec in ("JoinColumn", "Index"):
                continue
            extra = []
            nombre_col = re.search(r"name\s*:\s*['\"](\w+)", args)
            if nombre_col and nombre_col.group(1) != prop:
                extra.append(f"col={nombre_col.group(1)}")
            for clave in ("type", "nullable", "default", "unique", "length", "precision", "scale", "enum"):
                mm = re.search(clave + r"\s*:\s*([^,}]+)", args)
                if mm:
                    extra.append(f"{clave}={mm.group(1).strip()[:30]}")
            if dec.startswith("Primary"):
                extra.insert(0, "PK")
            if dec in ("ManyToOne", "OneToOne", "OneToMany", "ManyToMany"):
                extra.insert(0, dec)
            # Un tipo union ('pending' | 'paid' | ...) es el dominio de la columna: no se corta a media
            # palabra; si de verdad es enorme, se recorta y se marca.
            tipo = tipo_ts if len(tipo_ts) <= 120 else tipo_ts[:117] + "…"
            cols.append(f"{prop}: {tipo}" + (f" ({', '.join(extra)})" if extra else ""))
        if cols:
            linea_ent = texto[:m.start()].count("\n") + 1
            out.append(f"DB_SCHEMA: table '{tabla.split('.')[-1]}' | ENTITY {clase} ({path}:{linea_ent}) | "
                       f"COLUMNS: {'; '.join(cols[:40])} [{path}]")
    return out



# ── SYMFONY / DOCTRINE (V11.9.126) ─────────────────────────────────────────
# un monolito Symfony declara rutas y esquema en DOCBLOCKS (`@Route`, `@ORM\Column`) y el
# indexador buscaba sobre `scan`, que tiene los comentarios blanqueados: 0 de
# 885 rutas y ninguna tabla. Aquí se lee el contenido original.
_SF_ROUTE_RE = re.compile(
    r"(?:@Route\(|#\[Route\()[\s*]*(?:path\s*[:=]\s*)?[\"']([^\"']*)[\"']([\s\S]{0,800}?)\)\]?[ \t]*(?:\r?\n|$)")
_SF_METHODS_RE = re.compile(r"methods\s*[:=]\s*[\[{]\s*([^\]}]*)[\]}]")


_LARAVEL_RUTA_RE = re.compile(
    r"(?:\$router\s*->|Route::|\$route\s*->)\s*(get|post|put|patch|delete|options|any)\s*\(\s*"
    r"['\"]([^'\"]*)['\"]\s*,\s*(?:\[\s*([\w\\]+)::class\s*,\s*['\"](\w+)['\"]\s*\]|['\"]([\w\\]+)@(\w+)['\"]"
    # Controlador invocable: `Route::get('invoices', InvoicesController::class)` -> __invoke
    r"|([\w\\]+)::class)",
    re.IGNORECASE)
# `Route::resource('/addresses', AddressController::class)`: las 7 rutas REST de Laravel.
_LARAVEL_RESOURCE_RE = re.compile(
    r"Route::(resource|apiResource)\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*([\w\\]+)::class", re.IGNORECASE)
_LARAVEL_REST = (("GET", "", "index"), ("GET", "/create", "create"), ("POST", "", "store"),
                 ("GET", "/{id}", "show"), ("GET", "/{id}/edit", "edit"), ("PUT", "/{id}", "update"),
                 ("DELETE", "/{id}", "destroy"))
_LARAVEL_GRUPO_RE = re.compile(
    r"(?:prefix\(\s*['\"]([^'\"]*)['\"]\s*\)[^{;]*?->\s*group\s*\(|"
    r"group\s*\(\s*\[[^\]]*['\"]prefix['\"]\s*=>\s*['\"]([^'\"]*)['\"][^\]]*\]\s*,)", re.IGNORECASE)


@functools.lru_cache(maxsize=8)
def _prefijos_laravel_por_fichero(raiz: str) -> tuple:
    """`Route::prefix('api/v1')->group(base_path('routes/api/v1/api.php'))` en
    RouteServiceProvider: el prefijo que Laravel antepone a TODO un fichero de rutas."""
    out = []
    try:
        with open(os.path.join(raiz, "app/Providers/RouteServiceProvider.php"), encoding="utf-8", errors="ignore") as _f:
            txt = _f.read()
    except OSError:
        return ()
    for m in re.finditer(r"prefix\(\s*['\"]([^'\"]*)['\"]\s*\)[\s\S]{0,200}?base_path\(\s*['\"]([^'\"]+)['\"]", txt):
        out.append((m.group(2).strip("/"), m.group(1).strip("/")))
    return tuple(out)


def _rutas_laravel(content: str, path: str) -> list[tuple[int, str, str, str]]:
    """Rutas de Laravel (`routes/*.php`): `$router->post('/x', [Ctrl::class, 'm'])`,
    `Route::get('/x', 'Ctrl@m')`, dentro de grupos con `prefix`. Sin esto, un Laravel
    salía "sin rutas indexadas" (un microservicio Laravel heredado, 27-nov) y no se podía unir con el
    gateway ni comparar con su sucesor."""
    if "Route::" not in content and "$router" not in content:
        return []
    pref_fich = next((pf for f, pf in _prefijos_laravel_por_fichero(os.getcwd()) if path.endswith(f) or f.endswith(path)), "")
    # Pila de prefijos por profundidad de llaves: cada `->group(function () {` abre uno.
    eventos = []
    for m in _LARAVEL_GRUPO_RE.finditer(content):
        eventos.append((m.end(), "grupo", (m.group(1) if m.group(1) is not None else m.group(2) or "").strip("/")))
    for m in _LARAVEL_RUTA_RE.finditer(content):
        eventos.append((m.start(), "ruta", m))
    for m in _LARAVEL_RESOURCE_RE.finditer(content):
        eventos.append((m.start(), "recurso", m))
    eventos.sort(key=lambda e: e[0])
    out, pila, prof, cursor = [], [], 0, 0
    pendientes = []
    for pos, tipo, dato in eventos:
        # avanzar profundidad de llaves hasta pos, cerrando grupos
        for ch in content[cursor:pos]:
            if ch == "{":
                prof += 1
                if pendientes:
                    pila.append((pendientes.pop(0), prof))
            elif ch == "}":
                while pila and pila[-1][1] == prof:
                    pila.pop()
                prof -= 1
        cursor = pos
        if tipo == "grupo":
            pendientes.append(dato)
            continue
        m = dato
        if tipo == "recurso":
            segs = [pref_fich] + [p for p, _ in pila] + [m.group(2).strip("/")]
            base_r = "/" + "/".join(x for x in segs if x)
            ctrl = m.group(3).split("\\")[-1]
            linea = content[:m.start()].count("\n") + 1
            for verbo, suf, meth in _LARAVEL_REST:
                if m.group(1).lower() == "apiresource" and meth in ("create", "edit"):
                    continue
                out.append((linea, verbo, base_r + suf, f"{ctrl}.{meth}"))
            continue
        ctrl = (m.group(3) or m.group(5) or m.group(7) or "").split("\\")[-1]
        meth = m.group(4) or m.group(6) or ("__invoke" if m.group(7) else "")
        segs = [pref_fich] + [p for p, _ in pila] + [m.group(2).strip("/")]
        ruta = "/" + "/".join(x for x in segs if x)
        linea = content[:m.start()].count("\n") + 1
        out.append((linea, m.group(1).upper(), ruta, f"{ctrl}.{meth}" if ctrl else meth))
    return out


def _rutas_symfony(content: str, path: str) -> list[tuple[int, str, str, str]]:
    """[(línea, VERBO, ruta, handler)] de un controller Symfony (anotación o atributo)."""
    out = []
    clase = re.search(r"^\s*(?:final\s+|abstract\s+)?class\s+\w+", content, re.MULTILINE)
    prefijo = ""
    if clase:
        cab = content[:clase.start()]
        mp = list(_SF_ROUTE_RE.finditer(cab))
        if mp:
            prefijo = mp[-1].group(1).rstrip("/")
    cuerpo_ini = clase.end() if clase else 0
    for m in _SF_ROUTE_RE.finditer(content, cuerpo_ini):
        resto = content[m.end():m.end() + 1500]
        fn = re.search(r"function\s+(\w+)\s*\(", resto)
        if not fn:
            continue
        mm = _SF_METHODS_RE.search(m.group(2))
        verbos = [v.strip(" \"'").upper() for v in mm.group(1).split(",")] if mm else ["ANY"]
        ruta = "/" + "/".join(x for x in (prefijo.strip("/"), m.group(1).strip("/")) if x)
        linea = content[:m.start()].count("\n") + 1
        for v in verbos:
            if v:
                out.append((linea, v, ruta, fn.group(1)))
    return out


_DOC_TABLE_RE = re.compile(r"@ORM\\Table\(\s*name\s*=\s*\"(\w+)\"|#\[ORM\\Table\(\s*name\s*:\s*['\"](\w+)")
_DOC_PROP_RE = re.compile(
    r"((?:@ORM\\\w+\([^)]*\)\s*(?:\*\s*)?)+|(?:#\[ORM\\\w+\([^\]]*\)\]\s*)+)"
    r"[\s*/]*(?:(?:private|protected|public)\s+)(?:\??[\w\\]+\s+)?\$(\w+)", re.DOTALL)


def _esquema_doctrine(content: str, path: str) -> str | None:
    mt = _DOC_TABLE_RE.search(content)
    clase = re.search(r"^\s*(?:final\s+)?class\s+(\w+)", content, re.MULTILINE)
    if not (mt and clase):
        return None
    tabla = mt.group(1) or mt.group(2)
    cols = []
    for d in _DOC_PROP_RE.finditer(content):
        anot, prop = d.group(1), d.group(2)
        extra = []
        nombre = re.search(r"Column\(\s*[^)]*?name\s*[=:]\s*[\"'](\w+)", anot)
        if nombre and nombre.group(1) != prop:
            extra.append(f"col={nombre.group(1)}")
        tipo = re.search(r"type\s*[=:]\s*[\"'](\w+)", anot)
        if tipo:
            extra.append(f"type={tipo.group(1)}")
        if re.search(r"nullable\s*[=:]\s*true", anot):
            extra.append("nullable")
        if "\\Id" in anot:
            extra.insert(0, "PK")
        rel = re.search(r"(ManyToOne|OneToMany|OneToOne|ManyToMany)\(\s*[^)]*?targetEntity\s*[=:]\s*[\"']?([\w\\]+)", anot)
        if rel:
            extra.insert(0, f"{rel.group(1)} {rel.group(2).split(chr(92))[-1]}")
            jc = re.search(r"JoinColumn\(\s*[^)]*?name\s*[=:]\s*[\"'](\w+)", anot)
            if jc:
                extra.append(f"fk={jc.group(1)}")
        if "Column" in anot or rel or "\\Id" in anot:
            cols.append(f"{prop}" + (f" ({', '.join(extra)})" if extra else ""))
    if not cols:
        return None
    linea = content[:clase.start()].count("\n") + 1
    return (f"DB_SCHEMA: table '{tabla}' | ENTITY {clase.group(1)} ({path}:{linea}) | "
            f"COLUMNS: {'; '.join(cols[:50])} [{path}]")


@functools.lru_cache(maxsize=4)
def _doctrine_entidades(raiz: str = ".") -> dict[str, str]:
    """Clase de entidad (y su repositorio) -> tabla, leyendo src/Entity."""
    mapa: dict[str, str] = {}
    repos: list[tuple[str, str]] = []
    base = os.path.join(raiz, "src", "Entity")
    if not os.path.isdir(base):
        return mapa
    for dirpath, _d, fnames in os.walk(base):
        for fn in fnames:
            if not fn.endswith(".php"):
                continue
            try:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="ignore") as _f:
                    txt = _f.read(12000)
            except OSError:
                continue
            mt, cl = _DOC_TABLE_RE.search(txt), re.search(r"class\s+(\w+)", txt)
            if mt and cl:
                mapa[cl.group(1)] = mt.group(1) or mt.group(2)
                rc = re.search(r"repositoryClass\s*[=:]\s*[\"']?(?:App\\\\?Repository\\\\?)?([\w\\]+?)(?:::class)?[\"')]", txt)
                if rc:
                    repos.append((rc.group(1).split("\\")[-1], cl.group(1)))
    for repo, ent in repos:
        mapa.setdefault(repo, mapa[ent])
    return mapa


def _repos_inyectados_php(content: str) -> dict[str, str]:
    """`PaymentMethodClientsRepository $repo` (parámetro o propiedad) -> {repo: clase}."""
    out = {}
    for clase, var in re.findall(r"\b(\w+Repository)\s+\$(\w+)", content):
        out[var] = clase
    for var, clase in re.findall(r"\$this->(\w+)\s*=\s*\$(?:\w+)\s*;\s*//?\s*(\w+Repository)?", content):
        if clase:
            out[var] = clase
    return out


def _db_impact_doctrine(metodo: str, cuerpo: str, path: str, mapa: dict[str, str],
                        clase_repo: str | None, repos_php: dict[str, str] | None = None) -> list[str]:
    """Escrituras/lecturas Doctrine de un método: `new X(); $em->persist($x)`,
    `getRepository(X::class)->find…`, `$this->createQueryBuilder()` en un repositorio."""
    if not mapa:
        return []
    out = []
    escritas, leidas = [], []
    vars_ent = dict(re.findall(r"\$(\w+)\s*=\s*new\s+\\?(?:App\\Entity\\)?(\w+)\s*\(", cuerpo))
    for v in re.findall(r"->\s*(?:persist|remove)\s*\(\s*\$(\w+)", cuerpo):
        e = vars_ent.get(v)
        if e and e in mapa:
            escritas.append(mapa[e])
    for e in re.findall(r"getRepository\(\s*\\?(?:App\\Entity\\)?(\w+)::class", cuerpo):
        if e in mapa:
            leidas.append(mapa[e])
    _repos = {**(repos_php or {}), **_repos_inyectados_php(cuerpo)}  # la firma del método manda
    for var in re.findall(r"\$(?:this->)?(\w+)\s*->\s*(?:find\w*|createQueryBuilder|count)\s*\(", cuerpo):
        rc = _repos.get(var)
        if rc and rc in mapa:
            leidas.append(mapa[rc])
    if clase_repo and clase_repo in mapa and re.search(r"createQueryBuilder|->find\w*\(", cuerpo):
        (escritas if re.search(r"->(?:update|delete)\(\)|->execute\(\)", cuerpo) else leidas).append(mapa[clase_repo])
    for e, t in mapa.items():
        if re.search(r"(?:FROM|JOIN|UPDATE|INTO)\s+App\\Entity\\" + re.escape(e) + r"\b", cuerpo):
            leidas.append(t)
    ops = sorted({o.upper() for o in re.findall(r"->\s*(persist|remove|flush)\s*\(", cuerpo)})
    # find() + setX() + flush(): la forma más común de actualizar en Doctrine.
    if not escritas and leidas and "FLUSH" in ops and re.search(r"->set[A-Z]\w*\(", cuerpo):
        escritas = list(leidas)
    if escritas or (ops and leidas and "PERSIST" in ops):
        out.append(f"DB_IMPACT: {metodo} ops=[{', '.join(ops) or 'WRITE'}] "
                   f"tables=[{', '.join(dict.fromkeys(escritas or leidas))}] [{path}]")
    elif leidas:
        out.append(f"DB_READ: {metodo} ops=[SELECT] tables=[{', '.join(dict.fromkeys(leidas))}] [{path}]")
    return out



# PHP -> HTTP (V11.9.126): `$endpoint = sprintf(self::ENDPOINT, $id)` +
# `$this->apiGatewayConnect->request($endpoint, $body, Requests::PATCH)`. Sin esto
# un monolito Symfony no tenía ninguna arista hacia el gateway/microservicios por su cliente.
_PHP_CONST_RE = re.compile(r"\bconst\s+(\w+)\s*=\s*['\"]([^'\"]{3,200})['\"]")
_PHP_VERBO_RE = re.compile(r"\b(?:Requests::|Request::METHOD_|['\"])(GET|POST|PUT|PATCH|DELETE)\b['\"]?")


def _cross_calls_php(metodo: str, cuerpo: str, consts: dict[str, str], path: str) -> list[str]:
    out = []
    vars_url: dict[str, str] = {}
    for var, expr in re.findall(r"\$(\w+)\s*=\s*([^;]{3,300});", cuerpo):
        url = None
        mc = re.search(r"(?:self|static)::(\w+)", expr)
        if mc and mc.group(1) in consts:
            url = consts[mc.group(1)]
        ml = re.search(r"['\"]((?:https?://[^/'\"]+)?/?[\w\-]+/[\w\-/{}%$]+)['\"]", expr)
        if not url and ml and "/" in ml.group(1):
            url = ml.group(1)
        if url:
            vars_url[var] = url
    for m in re.finditer(r"->\s*(?:request|send|call|get|post|put|patch|delete)\s*\(\s*([^;]{1,400})\)\s*;", cuerpo):
        args = m.group(1)
        verbo = _PHP_VERBO_RE.search(args)
        url = None
        mv = re.search(r"\$(\w+)", args)
        if mv and mv.group(1) in vars_url:
            url = vars_url[mv.group(1)]
        mc = re.search(r"(?:self|static)::(\w+)", args)
        if not url and mc and mc.group(1) in consts:
            url = consts[mc.group(1)]
        if not url or not verbo:
            continue
        ruta = re.sub(r"^https?://[^/]+", "", url)
        ruta = "/" + re.sub(r"%[sd]|\{\$?\w+\}|\$\w+", "{id}", ruta).lstrip("/")
        out.append(f"CROSS_CALL: {verbo.group(1)} {ruta} FROM {metodo} [{path}]")
    # Cliente propio con ruta y verbo como argumentos sueltos (un monolito Symfony -> un microservicio Laravel heredado):
    #   $this->msService->consult($this->baseMsOrders . self::API_V1, "orders/list", 'POST', [...])
    # La base es una variable de entorno; lo que se puede afirmar es el prefijo de las
    # constantes (`self::API_V1` = 'api/v1/') y la ruta literal. Sin esto el RAG no veía
    # que un monolito Symfony llama a esas rutas y el impacto de tocarlas no lo nombraba.
    for m in re.finditer(r"->\s*(\w+)\s*\(\s*([^,;()]{1,200}?)\s*,\s*[\"']([^\"']*/?[^\"']*)[\"']\s*,\s*"
                         r"[\"'](GET|POST|PUT|PATCH|DELETE)[\"']", cuerpo, re.DOTALL | re.IGNORECASE):
        base, ruta_l, verbo_l = m.group(2), m.group(3), m.group(4).upper()
        if not ruta_l or " " in ruta_l or ruta_l.startswith(("http", "SELECT", "select")):
            continue
        # `"{$media->id}/{$media->file_name}"` es una ruta de fichero (S3), no un endpoint:
        # se exige al menos un segmento literal con letras.
        if not any(re.fullmatch(r"[A-Za-z][\w\-]*", seg) for seg in ruta_l.strip("/").split("/")):
            continue
        pref = "".join(consts.get(c, "") for c in re.findall(r"(?:self|static)::(\w+)", base))
        ruta = (pref.strip("/") + "/" + ruta_l.strip("/")).strip("/")
        ruta = "/" + re.sub(r"%[sd]|\{\$?[\w\->]+\}|\$[\w\->]+", "{id}", ruta)
        out.append(f"CROSS_CALL: {verbo_l} {ruta} FROM {metodo} [{path}]")
    return list(dict.fromkeys(out))


def _file_uses_db(content: str) -> tuple[bool, str | None]:
    """Detecta si el archivo realmente accede a DB y devuelve nombre de tabla si hay @Entity."""
    header = content[:4096]
    uses_db = bool(_DB_IMPORT_RE.search(header))
    if not uses_db and re.search(r"\b(?:extends\s+(?:Repository|Model|EloquentBuilder)|use\s+Eloquent)", header):
        # PHP/Python: detecta extends Repository, Model, etc. en cabecera
        uses_db = True
    if not uses_db:
        # PHP/Laravel. Mirar solo la CABECERA no sirve: una Action no extiende
        # Model ni importa un driver, hace `Payment::create(...)` en el cuerpo
        # y punto. Por eso se busca en todo el contenido, igual que ya se hace
        # con el SQL crudo mas abajo.
        uses_db = bool(_PHP_MODEL_WRITE_RE.search(content)
                       or _PHP_DB_TABLE_RE.search(content)
                       or _PHP_SCHEMA_RE.search(content)
                       or _PHP_RELATION_WRITE_RE.search(content)
                       or _PHP_MODEL_READ_RE.search(content))
    if not uses_db:
        # Sin ORM: driver SQL en la cabecera, o SQL crudo en el cuerpo. Lo
        # segundo es imprescindible porque el repositorio suele importar su
        # propio modulo de conexion (`import db from './db.js'`) y no el
        # driver: exigir el import dejaba el pillar a CERO en todo proyecto
        # que use SQL a mano (better-sqlite3, pg, PDO...).
        # V11.9.86 — tambien un SELECT. Exigir una ESCRITURA dejaba fuera el
        # fichero entero cuando el repositorio solo lee, y con el las lecturas
        # de los que si escriben pero cuyo SELECT vive en otro modulo. El
        # pillar de lectura no puede depender de que ademas haya un INSERT.
        uses_db = bool(_SQL_DRIVER_RE.search(header)
                       or _sql_writes(content)
                       or _sql_selects(content)
                       or _SUPA_CADENA_RE.search(content)
                       or _SUPA_RPC_RE.search(content))
    entity_match = _ENTITY_DECORATOR_RE.search(content)
    return uses_db, (entity_match.group(1) if entity_match else None)


_SQL_DDL_RE = re.compile(
    r'\b(CREATE|ALTER|DROP)\s+(?:UNIQUE\s+)?(TABLE|INDEX|TYPE|VIEW|SCHEMA)'
    r'(?:\s+IF\s+(?:NOT\s+)?EXISTS)?\s+"?([A-Za-z0-9_.]+)"?',
    re.IGNORECASE)


def _chunks_sql(content: str) -> list[dict]:
    """Trocea un .sql por sentencias completas, con la linea real de cada una.

    No es un parser de SQL: corta en `;` a final de linea, que es como estan
    escritas las migraciones generadas. Agrupa sentencias hasta el tope para no
    emitir un chunk por cada ALTER de una linea.
    """
    chunks: list[dict] = []
    buf: list[str] = []
    linea_inicio = 1
    for n, linea in enumerate(content.splitlines(), 1):
        if not buf:
            linea_inicio = n
        buf.append(linea)
        fin_sentencia = linea.rstrip().endswith(";")
        largo = sum(len(x) + 1 for x in buf)
        if fin_sentencia and largo >= CODE_CHUNK_MAX_CHARS // 2:
            texto = "\n".join(buf).strip()
            if texto:
                chunks.append({"text": texto, "line": linea_inicio})
            buf = []
    if buf:
        texto = "\n".join(buf).strip()
        if texto:
            chunks.append({"text": texto, "line": linea_inicio})
    # Una sola sentencia gigante (un INSERT de datos semilla) se parte por lineas.
    salida: list[dict] = []
    for c in chunks:
        if len(c["text"]) <= CODE_CHUNK_MAX_CHARS:
            salida.append(c)
        else:
            salida.extend(_split_by_lines(c["text"], c["line"]))
    return salida


_SQL_FUNCION_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:public\.)?\"?(\w+)\"?\s*\(",
    re.IGNORECASE)


def _funciones_sql(path: str, content: str) -> list[str]:
    """`DB_FUNCTION:` por cada CREATE FUNCTION: firma, retorno y tablas.

    V11.9.115 — en un proyecto Supabase la logica vive en funciones de
    Postgres que el codigo llama por `.rpc('fn')`. un proyecto Python tiene 499 en sus
    migraciones y el pilar de BD solo conocia CREATE/ALTER TABLE, asi que
    `football_community_consensus` no tenia ni firma ni tablas en el indice:
    el agente que veia `.rpc('football_community_consensus')` tenia que abrir
    la migracion. Se publica la firma, el RETURNS y lo que el cuerpo escribe y
    lee, con el path: la migracion mas reciente es la que vale.
    """
    _out = []
    for _m in _SQL_FUNCION_RE.finditer(content):
        _nombre = _m.group(1)
        # argumentos: parentesis equilibrados desde el `(`
        _prof, _i = 1, _m.end()
        while _i < len(content) and _prof:
            _prof += {"(": 1, ")": -1}.get(content[_i], 0)
            _i += 1
        _args = " ".join(content[_m.end():_i - 1].split())
        _resto = content[_i:_i + 600]
        _rm = re.search(r"\bRETURNS\s+(.+?)(?=\s+(?:LANGUAGE|AS|SECURITY|STABLE|IMMUTABLE|VOLATILE|SET)\b|\s*\$)",
                        _resto, re.IGNORECASE | re.DOTALL)
        _ret = " ".join(_rm.group(1).split())[:160] if _rm else ""
        # el cuerpo: entre el primer $tag$ y su cierre
        _bm = re.search(r"(\$\w*\$)", content[_i:_i + 2000])
        _cuerpo = ""
        if _bm:
            _tag = _bm.group(1)
            _a = _i + _bm.end()
            _b = content.find(_tag, _a)
            _cuerpo = content[_a:_b if _b != -1 else _a + 20000]
        _esc = list(dict.fromkeys(t for _, t in _sql_writes(_cuerpo)))
        # Las CTE (`WITH pick_rows AS (`, `, scored AS (`) no son tablas: son
        # nombres que el propio cuerpo define. Medido en
        # football_community_consensus: reads=[tg_picks, pick_rows, strings,
        # scored, agg], y solo la primera existe.
        _ctes = {c.lower() for c in re.findall(
            r"(?:\bWITH(?:\s+RECURSIVE)?|,)\s*(\w+)\s+AS\s+(?:(?:NOT\s+)?MATERIALIZED\s+)?\(",
            _cuerpo, re.IGNORECASE)}
        _lec = [t for t in dict.fromkeys(_SQL_READ_RE.findall(_cuerpo))
                if t.lower() not in _NO_ES_TABLA and t.lower() not in _ctes
                and t not in _esc]
        _linea = f"DB_FUNCTION: {_nombre}({_args[:200]})"
        if _ret:
            _linea += f" RETURNS {_ret}"
        if _esc:
            _linea += f" writes=[{', '.join(_esc[:8])}]"
        if _lec:
            _linea += f" reads=[{', '.join(_lec[:8])}]"
        _out.append(_linea + f" [{path}]")
    return _out


def _rutas_krakend(path: str, content: str) -> tuple[list[str], list[str]] | None:
    """Las rutas de un fichero de settings de KrakenD (flexible config).

    V11.9.117 — un gateway KrakenD no tiene codigo: su comportamiento ENTERO
    son estos JSON, uno por microservicio de destino, con la ruta publica, el
    metodo, la ruta interna (`backend_path`) y los permisos. Es el mapa de
    comunicacion de todo el ecosistema (medido en un gateway KrakenD: 32
    ficheros, ni uno indexado). Se publican como:
      - ROUTES del gateway (lo que el gateway SIRVE), con su destino y permisos;
      - CROSS_CALL al microservicio (lo que el gateway LLAMA), con `TO <servicio>`
        para que el MCP lo una con la ruta del servicio.
    Devuelve None si el JSON no tiene esa forma.
    """
    try:
        _d = json.loads(content)
    except (ValueError, TypeError):
        return None
    if not isinstance(_d, dict) or not isinstance(_d.get("endpoints"), list):
        return None
    _eps = [e for e in _d["endpoints"]
            if isinstance(e, dict) and e.get("path") and e.get("backend_path") is not None]
    if not _eps:
        return None
    _servicio = str(_d.get("name") or os.path.splitext(os.path.basename(path))[0])
    _lineas = content.split("\n")

    def _linea_de(_ruta: str) -> int:
        _clave = f'"path": "{_ruta}"'
        for _i, _l in enumerate(_lineas, 1):
            if _clave in _l.replace('"path":"', '"path": "'):
                return _i
        return 1

    _rutas, _llamadas = [], []
    for _e in _eps:
        _verbo = str(_e.get("method") or "GET").upper()
        _pub = "/" + str(_e["path"]).strip("/")
        _int = "/" + str(_e["backend_path"]).strip("/")
        _perm = ", ".join(map(str, _e.get("allowed_permissions") or []))
        _item = (f"{_verbo} {_pub} en {path}:{_linea_de(str(_e['path']))}  ::  "
                 f"-> {_servicio} {_verbo} {_int}")
        if _e.get("auth_required"):
            _item += f"  // auth{': ' + _perm if _perm else ''}"
        _rutas.append(_item)
        _norm = _PATH_PARAM_RE.sub('{id}', re.sub(r"\{[^}]*\}", "{id}", _int))
        _llamadas.append(f"CROSS_CALL: {_verbo} {_norm} FROM gateway:{_pub.lstrip('/')} "
                         f"TO {_servicio} [{path}]")
    _contrato = ("ROUTES: {n} endpoints DEL GATEWAY hacia {s} (KrakenD: ruta publica -> "
                 "servicio y ruta interna) | {lista} [{p}]").format(
                     n=len(_rutas), s=_servicio, lista="; ".join(_rutas[:120]), p=path)
    return [_contrato], _llamadas


def _db_impact_sql(path: str, content: str) -> list[str]:
    """Las tablas y objetos que toca una migracion, para el pilar db_impact."""
    por_op: dict[str, set] = {}
    for op, objeto, nombre in _SQL_DDL_RE.findall(content):
        if objeto.upper() != "TABLE":
            continue
        por_op.setdefault(op.upper(), set()).add(nombre.strip('"'))
    fname = os.path.basename(path)
    return [
        f"DB_IMPACT: {fname} ops=[{op} TABLE] tables=[{', '.join(sorted(tablas))}] [{path}]"
        for op, tablas in sorted(por_op.items())
    ] + _funciones_sql(path, content)


_RE_VUE_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.DOTALL | re.IGNORECASE)


def _vue_a_script(content: str) -> tuple[str, str | None, int, int]:
    """El SFC con todo lo que no es <script> blanqueado, mismos offsets y lineas.

    tree-sitter-languages no trae gramatica de Vue, y sin parser los 336 .vue
    del indice (252 de un proyecto Laravel, 84 de un proyecto Python) caian al troceo ciego: ni un
    contrato, path:line inventados. Blanquear en vez de recortar es lo que
    mantiene ciertos los numeros de linea — la misma idea que
    strip_comments_for_scan.

    Devuelve (contenido_blanqueado, lang_del_script, ini, fin) donde ini/fin
    delimitan el <template> en `content` (o -1, -1).
    """
    _keep = [False] * len(content)
    _lang = None
    for _m in _RE_VUE_SCRIPT.finditer(content):
        _attrs = _m.group(1).lower()
        _l = ('tsx' if re.search(r'lang\s*=\s*["\']tsx', _attrs) else
              'typescript' if re.search(r'lang\s*=\s*["\']ts', _attrs) else
              'javascript')
        # Si hay dos bloques (<script> y <script setup>) y uno es TS, manda TS:
        # el parser de TS lee JS, al reves no.
        if _lang is None or _l != 'javascript':
            _lang = _l
        for _i in range(_m.start(2), _m.end(2)):
            _keep[_i] = True
    if _lang is None:
        return content, None, -1, -1
    # Fuera del <script> se BORRA todo salvo los saltos de linea. Con espacios
    # (como strip_comments_for_scan) un SFC de 300 lineas de plantilla quedaba
    # en un bloque enorme de blancos que el fallback partia en [parte N/M], y
    # los numeros de linea de las partes caian en la plantilla. Las filas, que
    # es de donde sale la linea, no cambian: solo se quitan columnas.
    _blanco = "".join(c for c, k in zip(content, _keep) if k or c == "\n")
    _ini = content.find("<template")
    _fin = content.rfind("</template>")
    if _ini == -1 or _fin == -1 or _fin < _ini:
        _ini = _fin = -1
    else:
        _fin += len("</template>")
    return _blanco, _lang, _ini, _fin


def _vue_api_publica(script: str, lang: str, componente: str, path: str) -> list[str]:
    """Las props y los emits de un componente Vue, como contratos.

    V11.9.113 — la superficie de un componente ES su API: que props recibe y
    que eventos emite. Sin esto, `surface of InvoiceModal.vue` no traia nada
    (Options API sin metodos = cero contratos) y el agente abria el fichero
    para ver `props: { invoice: Object, loading: Boolean }`. Mismo agujero que
    tuvieron las props desestructuradas de React (V11.9.74).

    Tres formas: Options API (`props: {...}` / `props: [...]` en el
    `export default`), `defineProps<{...}>()` y `defineProps({...})`.
    """
    try:
        _b = bytes(script, "utf8")
        _arbol = get_parser(lang).parse(_b)
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        return []

    def _t(n) -> str:
        return " ".join(_b[n.start_byte:n.end_byte].decode("utf8", "replace").split())

    def _miembros(n) -> list[str]:
        # objeto {a: X, b: {type: Y, required: true}} | array ['a','b'] |
        # tipo literal { a: number; b?: string }
        _out = []
        for _c in n.named_children:
            if _c.type in ('pair',):
                _k = _c.child_by_field_name('key')
                _v = _c.child_by_field_name('value')
                if _k is None:
                    continue
                _kt = _t(_k).strip("'\"")
                _vt = _t(_v) if _v is not None else ""
                if _v is not None and _v.type == 'object':
                    _tipo = next((_t(_p.child_by_field_name('value'))
                                  for _p in _v.named_children
                                  if _p.type == 'pair' and _p.child_by_field_name('key') is not None
                                  and _t(_p.child_by_field_name('key')) == 'type'), None)
                    _req = 'required: true' in _vt
                    _vt = (_tipo or "") + (" (required)" if _req else "")
                _out.append(f"{_kt}: {_vt}" if _vt else _kt)
            elif _c.type in ('string',):
                _out.append(_t(_c).strip("'\""))
            elif _c.type in ('property_signature', 'shorthand_property_identifier'):
                _out.append(_t(_c).rstrip(";,"))
        return _out

    _props: list[str] = []
    _emits: list[str] = []

    def _walk(n):
        if n.type == 'pair':
            _k = n.child_by_field_name('key')
            _v = n.child_by_field_name('value')
            _kt = _t(_k) if _k is not None else ""
            # Solo el objeto del `export default`: un `props:` anidado en
            # otro sitio no es la API del componente.
            _dueno = n.parent.parent if n.parent is not None else None
            if _v is not None and _dueno is not None and _dueno.type == 'export_statement':
                if _kt == 'props' and _v.type in ('object', 'array'):
                    _props.extend(_miembros(_v))
                elif _kt == 'emits' and _v.type in ('object', 'array'):
                    _emits.extend(_miembros(_v))
        if n.type == 'call_expression':
            _f = n.child_by_field_name('function')
            _fn = _t(_f) if _f is not None else ""
            if _fn in ('defineProps', 'defineEmits'):
                _dest = _props if _fn == 'defineProps' else _emits
                _ta = n.child_by_field_name('type_arguments')
                _args = n.child_by_field_name('arguments')
                _src = None
                if _ta is not None and _ta.named_children:
                    _src = _ta.named_children[0]
                elif _args is not None and _args.named_children:
                    _src = _args.named_children[0]
                if _src is not None:
                    if _src.type in ('object', 'array', 'object_type'):
                        _dest.extend(_miembros(_src))
                    else:
                        # `defineProps<Props>()`: la interfaz ya es contrato.
                        _dest.append(f"ver {_t(_src)}")
        for _c in n.children:
            _walk(_c)

    _walk(_arbol.root_node)
    _out = []
    if _props:
        _out.append(f"CONTRACT: Interface {componente}Props {{ {'; '.join(_props[:24])} }} [{path}]")
    if _emits:
        _out.append(f"CONTRACT: Interface {componente}Emits {{ {'; '.join(_emits[:24])} }} [{path}]")
    return _out


def extract_all_chunks(path: str, content: str, lang: str | None) -> dict:
    if lang != 'vue':
        return _extract_all_chunks_impl(path, content, lang)
    _blanco, _lang_script, _ini, _fin = _vue_a_script(content)
    if _lang_script is None:
        # Un SFC sin <script> es solo plantilla: por lineas.
        return _extract_all_chunks_impl(path, content, None)
    result = _extract_all_chunks_impl(path, _blanco, _lang_script)
    _comp = re.sub(r"\W", "", os.path.splitext(os.path.basename(path))[0]) or "Componente"
    result["contracts"].extend(_vue_api_publica(_blanco, _lang_script, _comp, path))
    # El blanqueo deja lineas de espacios donde estaban la etiqueta <script>,
    # la plantilla y el estilo. Un chunk de "fichero entero" las arrastraria:
    # se recortan, y la linea se corre lo que se haya quitado por arriba.
    _limpios = []
    for _ch in result["chunks"]:
        _ls = _ch["text"].split("\n")
        _corte = 0
        while _corte < len(_ls) and not _ls[_corte].strip():
            _corte += 1
        _txt = "\n".join(_ls[_corte:]).rstrip()
        if _txt:
            _limpios.append({**_ch, "text": _txt, "line": _ch["line"] + _corte})
    result["chunks"] = _limpios
    # Los chunks del script salen de `_blanco`; el texto es el mismo que el
    # original dentro del <script>. La plantilla se anade por lineas, con su
    # linea real: es donde se ve que componentes usa y que props les pasa.
    if _ini != -1:
        _linea = content.count("\n", 0, _ini) + 1
        result["chunks"].extend(_split_by_lines(content[_ini:_fin], _linea))
    return result


def _extract_all_chunks_impl(path: str, content: str, lang: str | None) -> dict:
    """
    Un solo walk del AST que rellena TODOS los pillars del archivo.

    Returns:
        {
            "chunks":      list[{"text": str, "line": int}],
            "contracts":   list[str],
            "deps":        list[str],
            "health":      str,        # 1 chunk
            "db_impact":   list[str],
            "flows":       list[str],
            "error_paths": list[str],
        }
    """
    result = {
        "chunks": [],
        "contracts": [],
        "deps": [],
        "health": "",
        "db_impact": [],
        "flows": [],
        "error_paths": [],
        "cross_calls": [],  # P1.3 — HTTP outbound con path literal
        "symbols": {},      # P1.1 — name → line (clase/interface/función/método)
    }
    fname = os.path.basename(path)
    total_lines = content.count('\n') + 1

    # Markdown: por headings, no por el fallback ciego. Un .md no tiene lang
    # (no esta en lang_map y tree-sitter no lo parsea aqui), asi que ANTES caia
    # al slice de 3000 chars con `line` = i // 80 —o sea un path:line falso— y
    # ademas se inventaba una entrada de deuda tecnica por cada documento
    # ("DEBT: X has N lines and 0 public methods"), que es verdad y es
    # irrelevante: un documento no tiene metodos publicos. Con 1241 docs eso
    # eran 1241 falsos positivos ahogando el pilar de salud.
    if os.path.splitext(path)[1].lower() in _MARKDOWN_EXTS:
        result["chunks"] = parse_markdown_sections(content, "DOC")
        if not result["chunks"]:
            # Sin headings no hay secciones: se parte por lineas, que al menos
            # da un numero de linea cierto (el fallback ciego no lo daba).
            result["chunks"] = _split_by_lines(content, start_line=1)
        result["tipo_chunk"] = "documentation"
        # Nada de health: el pilar de deuda es sobre codigo.
        return result

    if os.path.splitext(path)[1].lower() == ".json":
        _kd = _rutas_krakend(path, content)
        if _kd:
            result["chunks"] = _split_by_lines(content, start_line=1)
            result["contracts"], result["cross_calls"] = _kd
            return result

    if os.path.splitext(path)[1].lower() in _SQL_EXTS:
        result["chunks"] = _chunks_sql(content)
        result["db_impact"] = _db_impact_sql(path, content)
        # Nada de health: una migracion no tiene metodos publicos que medir.
        return result

    if not lang:
        # Sin parser: por LINEAS. Antes era un slice de 3000 chars con
        # `line = i // 80`, o sea un path:line INVENTADO que el agente seguia
        # para editar (en un JSON de lineas largas, la "linea 38" podia ser la
        # 4). Y sin health: "0 public methods" de un .json o un .css es verdad
        # e irrelevante, y ahogaba el pilar de deuda — lo mismo que ya se
        # arreglo para los .md.
        result["chunks"] = _split_by_lines(content, start_line=1)
        return result

    try:
        parser = get_parser(lang)
        tree = parser.parse(bytes(content, "utf8"))
        content_bytes = bytes(content, "utf8")
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
        result["chunks"] = [{"text": content, "line": 1}]
        result["health"] = f"DEBT: {fname} has {total_lines} lines and 0 public methods. [{path}]"
        return result

    # `scan` es `content` con los comentarios y docstrings blanqueados a
    # espacios, mismos offsets y mismas lineas. TODA regex que busque rutas o
    # SQL corre sobre `scan`; `content` se sigue usando para el texto de los
    # chunks, donde el comentario SI aporta. Ver strip_comments_for_scan.
    scan = strip_comments_for_scan(content, path)

    uses_db, entity_table = _file_uses_db(scan)
    # Mapa modelo->tabla del proyecto. lru_cache: se lee una vez por corrida,
    # no una por fichero.
    _php_modelos = _php_tablas_de_modelos() if lang == 'php' else {}
    _doctrine_mapa = _doctrine_entidades() if lang == 'php' else {}
    _m_repo = re.search(r"class\s+(\w+Repository)\b", content) if lang == 'php' else None
    _doctrine_repo = _m_repo.group(1) if _m_repo else None
    _repos_php = _repos_inyectados_php(content) if lang == 'php' else {}
    _php_consts = dict(_PHP_CONST_RE.findall(content)) if lang == 'php' else None
    # Lo mismo para TypeORM/Mongoose: entidad -> tabla del proyecto, y que
    # repositorio de este fichero apunta a que entidad.
    _ts_entidades = (_ts_tablas_de_entidades()
                     if lang in ('typescript', 'tsx', 'javascript') else {})
    _ts_repos = _ts_repos_del_fichero(scan, _ts_entidades) if _ts_entidades or uses_db else {}
    if _ts_repos and not uses_db:
        # Un servicio que solo usa repositorios propios no importa nada de
        # typeorm, y por el import se quedaba sin una sola linea de BD.
        uses_db = True
    _bases_url = _bases_url_del_fichero(scan)
    try:
        result["contracts"].extend(_colas_de_fichero(scan, lang, path))
    except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
        print(f"    ⚠️ auxiliary queues extraction failed on {path}: {_e}", file=sys.stderr)
    if lang == "php":
        try:
            _sf = _rutas_symfony(content, path)
            if _sf:
                _partes_sf = [f"{v} {r} en {path}:{ln}  ::  @Route -> {h}" for ln, v, r, h in _sf[:80]]
                if len(_sf) > 80:
                    _partes_sf.append(f"… +{len(_sf) - 80} endpoints mas en {path}")
                result["contracts"].append(
                    f"ROUTES: {len(_sf)} endpoints EN ORDEN DE DECLARACION (Symfony) | " + "; ".join(_partes_sf))
            _lv = _rutas_laravel(content, path)
            if _lv:
                _partes_lv = [f"{v} {r} en {path}:{ln}  ::  Route -> {h}" for ln, v, r, h in _lv[:80]]
                result["contracts"].append(
                    f"ROUTES: {len(_lv)} endpoints EN ORDEN DE DECLARACION (Laravel) | " + "; ".join(_partes_lv))
            _esq = _esquema_doctrine(content, path)
            if _esq:
                result["db_impact"].append(_esq)
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
            print(f"    ⚠️ doctrine schema extraction failed on {path}: {_e}", file=sys.stderr)
    if lang in ("typescript", "tsx", "javascript") and ("@Entity" in scan or "@Schema" in scan):
        try:
            result["db_impact"].extend(_esquema_de_entidades(scan, path))
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
            print(f"    ⚠️ entity metadata extraction failed on {path}: {_e}", file=sys.stderr)
    try:
        _ct = _contrato_de_tests(path)
    except (OSError, ValueError):
        _ct = None
    if _ct:
        result["contracts"].append(_ct)
    _ts_mongoose = frozenset(_TS_INYECCION_MONGOOSE_RE.findall(scan)) if _ts_repos else frozenset()
    # Metodos de este fichero que devuelven una entidad conocida.
    _ts_retornos = ({_m: _t for _m, _t in _TS_RETORNO_RE.findall(scan) if _t in _ts_entidades}
                    if _ts_repos else {})

    def _real_start_byte(node_start: int) -> int:
        i = node_start
        while i > 0 and content_bytes[i - 1:i] not in (b'\n', b' ', b'\t', b'{', b'}'):
            i -= 1
        return i

    def get_text(node) -> str:
        return content_bytes[node.start_byte:node.end_byte].decode("utf8", errors="replace").strip()

    def get_text_raw(node) -> str:
        return content_bytes[node.start_byte:node.end_byte].decode("utf8", errors="replace")

    # State shared across walks
    seen_ranges: set[tuple[int, int]] = set()
    method_count = 0
    arrow_field_count = 0  # B2 fix: cuenta arrow functions a nivel de clase (onClick = () => {})

    # Stack de nombre de clase actual durante el walk
    class_stack: list[str] = []

    # ----- Helpers para cada extractor -----

    def _extract_contract(node, nombre: str | None = None) -> str | None:
        method_name = nombre
        return_type = None
        params: list[str] = []
        # PHP no tiene 'type_annotation' ni 'required_parameter': el nombre va en
        # 'name', los parametros en 'simple_parameter'/'property_promotion_parameter'
        # con el tipo en 'union_type', y el retorno detras de los ':' como un
        # 'union_type' hermano. Sin esta rama la SUPERFICIE DE LOS FICHEROS
        # —que es lo que evita que el agente haga grep "^export"— estaba vacia
        # para todo PHP.
        if lang == 'php':
            vistos_tipos: list[str] = []
            for child in node.children:
                if child.type == 'name' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'formal_parameters':
                    for param in child.children:
                        if param.type not in ('simple_parameter',
                                              'property_promotion_parameter',
                                              'variadic_parameter'):
                            continue
                        # V11.9.116 — el parametro con su PROPIO texto, que es la
                        # firma nativa: `array $input`, `int $id = null`,
                        # `...$args`, `private readonly Foo $foo`. Antes se
                        # publicaba `$input: array` (notacion de TypeScript) y
                        # SIN el valor por defecto: `rules($id: int)` cuando la
                        # real es `rules(int $id = null)`, o sea un parametro
                        # opcional publicado como obligatorio. Y la notacion
                        # hibrida hacia que la reconciliacion marcase
                        # "FIRMA INCOMPLETA" en cada metodo PHP con tipos.
                        _pt = " ".join(get_text(param).split())
                        if _pt:
                            params.append(_pt)
                elif child.type in ('union_type', 'named_type', 'optional_type',
                                    'intersection_type', 'primitive_type'):
                    # Tras 'formal_parameters' solo puede ser el tipo de retorno.
                    vistos_tipos.append(get_text(child))
            if vistos_tipos:
                return_type = vistos_tipos[-1]
            if not method_name:
                return None
            firma = f"{method_name}({', '.join(params)})"
            if return_type:
                firma += f": {return_type}"
            return f"CONTRACT: {firma} [{path}]"
        # Python tampoco tiene 'formal_parameters' ni 'type_annotation': los
        # parametros van en 'parameters' y cada uno es 'identifier',
        # 'typed_parameter', 'default_parameter', 'typed_default_parameter' o
        # un splat. El retorno va detras de '->' como hermano suelto.
        # Sin esta rama los 306 contratos de este propio repo salian
        # PARAMLESS: `CONTRACT: Method _resolve_intent() in novus_mcp.py`,
        # medido 0 de 306 con parametros. La superficie publicaba una lista de
        # nombres, que es justo lo que NO sirve: el agente que va a llamar a
        # algo necesita la firma, y sin ella vuelve al fichero. Mismo fallo que
        # el de PHP, en otro lenguaje — ver `_db_impact_php` y el nodo 'name'.
        if lang == 'python':
            _tras_flecha = False
            for child in node.children:
                if child.type == 'identifier' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'parameters':
                    for param in child.children:
                        if param.type in ('(', ')', ','):
                            continue
                        if param.type == 'identifier':
                            params.append(get_text(param))
                            continue
                        if param.type in ('list_splat_pattern',
                                          'dictionary_splat_pattern'):
                            params.append(get_text(param))
                            continue
                        if param.type in ('typed_parameter',
                                          'default_parameter',
                                          'typed_default_parameter'):
                            pname, ptype, pdef = None, None, None
                            for pc in param.children:
                                if pc.type in ('identifier',
                                               'list_splat_pattern',
                                               'dictionary_splat_pattern') \
                                        and pname is None:
                                    pname = get_text(pc)
                                elif pc.type == 'type' and ptype is None:
                                    ptype = get_text(pc)
                                elif pc.type == '=':
                                    pdef = ''
                                elif pdef == '' and pdef is not None:
                                    pdef = get_text(pc)
                            if not pname:
                                continue
                            _p = f"{pname}: {ptype}" if ptype else pname
                            # El valor por defecto es parte del contrato: dice
                            # que el parametro es opcional. Sin el, el agente
                            # cree que debe pasarlo siempre.
                            if pdef:
                                _p += f" = {pdef}"
                            params.append(_p)
                            continue
                        # Cualquier otra forma del parser: el texto literal
                        # antes que perderlo en silencio.
                        _t = get_text(param).strip()
                        if _t:
                            params.append(_t)
                elif child.type == '->':
                    _tras_flecha = True
                elif _tras_flecha and return_type is None and child.type != ':':
                    return_type = get_text(child)
        elif lang == 'rust':
            # Rust: `fn nombre<T>(&self, x: u32) -> Result<T>`. El nombre es
            # `identifier`, los parametros van en `parameters` como
            # `self_parameter` / `parameter` (cuyo texto ya es "x: u32") y el
            # retorno es el hermano detras de `->`. Sin rama, los 59 ficheros
            # Rust de un monorepo grande no tenian NI UN contrato: ni siquiera se
            # parseaban (no estaban en lang_map).
            _tras_flecha = False
            for child in node.children:
                if child.type == 'identifier' and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'parameters':
                    for param in child.children:
                        if param.type in ('(', ')', ','):
                            continue
                        _t = " ".join(get_text(param).split())
                        if _t:
                            params.append(_t)
                elif child.type == '->':
                    _tras_flecha = True
                elif _tras_flecha and return_type is None \
                        and child.type not in ('block', 'where_clause'):
                    return_type = get_text(child)
        else:
            for child in node.children:
                if child.type in ('property_identifier', 'identifier') and method_name is None:
                    method_name = get_text(child)
                elif child.type == 'type_annotation':
                    for tc in child.children:
                        if tc.type not in (':', ','):
                            return_type = get_text(tc)
                            break
                elif child.type == 'formal_parameters':
                    for param in child.children:
                        # V11.9.116 — JAVASCRIPT. La gramatica de JS no tiene
                        # `required_parameter`: el parametro es un `identifier`
                        # a secas, `assignment_pattern` si lleva defecto,
                        # `rest_pattern` si es `...args`. Esta rama solo conocia
                        # los nodos de TypeScript, y medido en un proyecto Laravel, un proyecto de prueba
                        # y un proyecto JS: 893 de 894 contratos de metodos JS salian
                        # SIN parametros (`totalPayment()` siendo
                        # `totalPayment(state)`), incluidos los .vue en JS.
                        if param.type in ('identifier', 'rest_pattern',
                                          'assignment_pattern'):
                            _pt = " ".join(get_text(param).split())
                            if _pt:
                                params.append(_pt)
                            continue
                        if param.type in ('object_pattern', 'array_pattern'):
                            # `{ id: userId }` (pair_pattern): lo que el llamante
                            # pasa es la CLAVE, `id`, no el alias local.
                            _nombres = [get_text(_c.child_by_field_name('key'))
                                        if _c.type == 'pair_pattern' and _c.child_by_field_name('key') is not None
                                        else get_text(_c)
                                        for _c in param.children
                                        if _c.type in ('shorthand_property_identifier_pattern',
                                                       'property_identifier', 'identifier',
                                                       'pair_pattern')]
                            if _nombres:
                                _ab, _ce = ("[ ", " ]") if param.type == 'array_pattern' else ("{ ", " }")
                                params.append(_ab + ", ".join(_nombres) + _ce)
                            continue
                        if param.type in ('required_parameter', 'optional_parameter'):
                            pname, ptype = None, None
                            for pc in param.children:
                                if pc.type == 'identifier' and pname is None:
                                    pname = get_text(pc)
                                elif pc.type in ('object_pattern', 'array_pattern') \
                                        and pname is None:
                                    # Props desestructuradas. Solo se miraba
                                    # `identifier`, asi que TODO componente React
                                    # —`function NoteList({ notes, onUpdate, … })`—
                                    # se publicaba como `NoteList()`, sin props. La
                                    # superficie decia que no recibe nada y el
                                    # cuerpo recibia siete cosas.
                                    _nombres = [get_text(_c) for _c in pc.children
                                                if _c.type in ('shorthand_property_identifier_pattern',
                                                               'property_identifier',
                                                               'identifier')]
                                    if _nombres:
                                        pname = "{ " + ", ".join(_nombres) + " }"
                                elif pc.type == 'type_annotation':
                                    for tc in pc.children:
                                        if tc.type not in (':', ','):
                                            ptype = get_text(tc)
                                            break
                            if pname:
                                # `b?: string`: el `?` es lo que dice que es opcional.
                                if param.type == 'optional_parameter' and not pname.endswith("?"):
                                    pname += "?"
                                _p = f"{pname}: {ptype}" if ptype else pname
                                # El defecto dice que es opcional (`opts = {}`).
                                _hijos = list(param.children)
                                _ig = next((i for i, _c in enumerate(_hijos) if _c.type == '='), None)
                                if _ig is not None and _ig + 1 < len(_hijos):
                                    _p += " = " + " ".join(get_text(_hijos[_ig + 1]).split())[:60]
                                params.append(_p)
        if not method_name:
            return None
        class_name = class_stack[-1] if class_stack else None
        # V11.9.74 — era `params[:5]`, y recortaba la firma SIN MARCA: findAll
        # tiene 6 parametros y el CONTRACT publicaba 5, perdiendo justo el
        # ultimo (`hasReminder`). Una firma a medias que parece entera es peor
        # que no publicarla: el agente planifica una llamada que no compila, y
        # nada en la respuesta lo desmiente — el cuerpo literal, que si trae el
        # parametro, vive en otra seccion. El tope sube y, si se alcanza, se
        # DICE, que es la diferencia entre un dato incompleto y uno falso.
        _TOPE_PARAMS = 12
        param_str = ', '.join(params[:_TOPE_PARAMS])
        if len(params) > _TOPE_PARAMS:
            param_str += f", …(+{len(params) - _TOPE_PARAMS} params)"
        ret_str = f" -> {return_type}" if return_type else ""
        scope = f"in {class_name}" if class_name else f"in {fname}"
        return f"CONTRACT: Method {method_name}({param_str}){ret_str} {scope} [{path}]"

    def _extract_constructor_deps(node) -> str | None:
        """B3 FIX: ahora captura predefined_type, union_type y @Inject('TOKEN') params."""
        if not class_stack:
            return None
        is_ctor = any(
            c.type in ('property_identifier', 'identifier', 'name')
            and get_text(c) in ('constructor', '__construct')
            for c in node.children
        )
        if not is_ctor:
            return None
        # PHP: el parser da `simple_parameter` / `property_promotion_parameter`
        # con el tipo en un `union_type`, no `required_parameter` con
        # `type_annotation`. Sin esta rama, los 132 `__construct(` de un proyecto Laravel
        # daban DEPS = 0. Se descartan los escalares: `int $n` no es una
        # dependencia inyectada, y colarlos convierte el pilar en ruido.
        if lang == 'php':
            php_inj: list[str] = []
            for child in node.children:
                if child.type != 'formal_parameters':
                    continue
                for param in child.children:
                    if param.type not in ('simple_parameter',
                                          'property_promotion_parameter',
                                          'variadic_parameter'):
                        continue
                    for pc in param.children:
                        if pc.type not in ('union_type', 'named_type',
                                           'optional_type', 'intersection_type'):
                            continue
                        tipo = get_text(pc).lstrip('?').lstrip('\\').split('\\')[-1]
                        if tipo and tipo.lower() not in _PHP_SCALARS:
                            php_inj.append(tipo)
                        break
            if not php_inj:
                return None
            return f"DEPS: {class_stack[-1]} depends on [{', '.join(php_inj)}] [{path}]"
        injected: list[str] = []
        for child in node.children:
            if child.type != 'formal_parameters':
                continue
            for param in child.children:
                if param.type not in ('required_parameter', 'optional_parameter'):
                    continue
                ptype = None
                for pc in param.children:
                    if pc.type == 'type_annotation':
                        for tc in pc.children:
                            if tc.type in (
                                'type_identifier', 'generic_type',
                                'predefined_type', 'union_type', 'intersection_type',
                                'nested_type_identifier',
                            ):
                                ptype = get_text(tc)
                                break
                        break
                if ptype:
                    injected.append(ptype)
        if not injected:
            return None
        return f"DEPS: {class_stack[-1]} depends on [{', '.join(injected)}] [{path}]"

    def _extract_db_impact_for_method(method_name: str, body_text: str):
        """Cubre TypeORM (.save/.update/.insert/.createQueryBuilder/.upsert) Y
        Mongoose (.findOneAndUpdate/.updateOne/.updateMany/.bulkWrite/.deleteOne/...)."""
        # V11.9.118 — el ROLLBACK de una migracion no es esquema, en ningun
        # ORM. Se arreglo para Laravel en .116 y seguia en TypeORM: un grupo de servicios NestJS
        # publicaba `down ops=[DELETE] tables=[fantasy_scoring_rule]` como un
        # dato mas del bloque literal. Knex, Sequelize y Alembic, igual.
        if method_name.lower() in ("down", "downgrade", "rollback") and \
                re.search(r"(?i)/migrations?/|/versions/", "/" + path.replace("\\", "/")):
            return
        _rpcs = list(dict.fromkeys(_SUPA_RPC_RE.findall(body_text)))
        if _rpcs:
            result["db_impact"].append(
                f"DB_IMPACT: {method_name} ops=[RPC] rpc=[{', '.join(_rpcs[:8])}] [{path}]")
        _supa = _supabase_accesos(body_text)
        if _supa:
            _esc = [a for a in _supa if a[0] != "select"]
            _lec = [a for a in _supa if a[0] == "select"]
            if _esc:
                _ops = sorted({a[0].upper() for a in _esc})
                _tabs = list(dict.fromkeys(a[1] for a in _esc))
                _cols = list(dict.fromkeys(c for a in _esc for c in a[2]))[:10]
                _wh = list(dict.fromkeys(f for a in _esc for f in a[3]))[:8]
                _p = [f"DB_IMPACT: {method_name} ops=[{', '.join(_ops)}]",
                      f"tables=[{', '.join(_tabs)}]"]
                if _cols:
                    _p.append(f"columns=[{', '.join(_cols)}]")
                if _wh:
                    _p.append("WHERE=[" + " | ".join(_wh) + "]")
                result["db_impact"].append(" ".join(_p) + f" [{path}]")
            if _lec:
                _tabs = list(dict.fromkeys(a[1] for a in _lec))[:5]
                _wh = list(dict.fromkeys(f for a in _lec for f in a[3]))[:12]
                _p = [f"DB_READ: {method_name} ops=[SELECT]", f"tables=[{', '.join(_tabs)}]"]
                if _wh:
                    _p.append("WHERE=[" + " | ".join(_wh) + "]")
                result["db_impact"].append(" ".join(_p) + f" [{path}]")
            return
        writes = re.findall(
            r'\.(update|save|insert|createQueryBuilder|upsert|bulkCreate|create|'
            r'findOneAndUpdate|findByIdAndUpdate|findOneAndReplace|findOneAndDelete|'
            r'updateOne|updateMany|insertOne|insertMany|deleteOne|deleteMany|'
            r'replaceOne|bulkWrite|remove|destroy)\s*\(',
            body_text,
        )
        # SQL crudo: `db.prepare("INSERT INTO notes (...)")`. Aqui la tabla
        # esta en el propio texto, asi que es mas preciso que el camino ORM
        # (que solo sabe de @Entity). Se emite por separado y se corta aqui.
        sql_writes = _sql_writes(body_text)
        if sql_writes:
            ops, tables = set(), []
            for verb, table in sql_writes:
                ops.add(verb.split()[0].upper())
                if table.lower() not in [t.lower() for t in tables]:
                    tables.append(table)
            reads = [t for t in _SQL_READ_RE.findall(body_text)
                     if t.lower() not in [w.lower() for w in tables]
                     and t.lower() not in _NO_ES_TABLA]
            seen_reads = []
            for t in reads:
                if t.lower() not in [x.lower() for x in seen_reads]:
                    seen_reads.append(t)
            cols_sql = re.findall(r'INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\w+\s*\(([^)]{0,400})\)',
                                  body_text, re.IGNORECASE)
            # Lista armada en runtime (`({', '.join(cols)})`, `(${cols})`): sus
            # "columnas" serian `join` y `cols`. Mejor ninguna que inventadas.
            cols_sql = [c for c in cols_sql if not re.search(r"[{}$'\"`]", c)]
            if not cols_sql:
                # Del SET solo lo que va antes de un `=`: antes se tomaba toda
                # palabra del tramo, y en un f-string de Python entraba el
                # `print` de la linea siguiente (`= now()") print(" where`).
                _sets = re.findall(r'UPDATE\s+\w+\s+SET\s+([^;]{0,400}?)(?:\bWHERE\b|;|$)',
                                   body_text, re.IGNORECASE | re.DOTALL)
                cols_sql = [", ".join(re.findall(r'(\w+)\s*=(?!=)', _sets[0]))] if _sets else []
            # Filtra lo que no es una columna: palabras clave y literales que
            # aparecen en el SET (`deleted_at = NULL`, `updated_at = datetime('now')`).
            _NOT_A_COLUMN = {"null", "current_timestamp", "datetime", "now", "true",
                             "false", "default", "and", "or", "set", "values", "where"}
            col_names_sql = [c for c in re.findall(r'(\w+)', cols_sql[0])
                             if c.lower() not in _NOT_A_COLUMN and not c.isdigit()][:10] if cols_sql else []
            # Sentencias literales: el agente las copia para escribir la
            # suya. Sin ellas volvia a abrir el repositorio.
            _stmts = []
            for _m in re.finditer(
                    # El verbo debe ir seguido de un identificador: sin el
                    # \s+\w, `UPDATE` casaba con el nombre del metodo
                    # `update(` y la sentencia salia con la firma pegada.
                    r"(?:INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\w|REPLACE\s+INTO\s+\w|"
                    r"UPDATE\s+\w|DELETE\s+FROM\s+\w)",
                    body_text, re.IGNORECASE):
                # V11.9.115 — se corta en el delimitador REAL de la cadena que
                # contiene la sentencia, el primero que se abre por la izquierda
                # en la misma linea. Antes se cortaba en ` o ' o ;, y en un
                # f-string de Python (comillas dobles) la sentencia se salia de
                # la cadena: `values") rows = [ f" (`. En una plantilla JS el
                # delimitador es el backtick, asi que un `"col"` de Postgres
                # dentro no corta nada.
                _ini_l = body_text.rfind("\n", 0, _m.start()) + 1
                _delim = next((_c for _c in reversed(body_text[_ini_l:_m.start()])
                               if _c in "`'\""), None)
                _fin_rx = re.escape(_delim) if _delim else r";|$"
                _mf = re.search(_fin_rx + r"|;", body_text[_m.start():_m.start() + 400],
                                re.MULTILINE)
                _cuerpo_st = body_text[_m.start():_m.start() + (_mf.start() if _mf else 160)]
                # Solo las que tienen forma de SQL: las mismas que dieron tabla.
                if not _sql_writes(_cuerpo_st + " ;"):
                    continue
                _st = " ".join(_cuerpo_st.split())[:200]
                if _st not in _stmts:
                    _stmts.append(_st)
            parts = [f"DB_IMPACT: {method_name} ops=[{', '.join(sorted(ops))}]",
                     f"tables=[{', '.join(tables)}]"]
            if _stmts:
                parts.append("SQL=[" + " | ".join(_stmts[:3]) + "]")
            if seen_reads:
                parts.append(f"reads=[{', '.join(seen_reads[:5])}]")
            if col_names_sql:
                parts.append(f"columns=[{', '.join(col_names_sql)}]")
            result["db_impact"].append(" ".join(parts) + f" [{path}]")
            return

        # V11.9.84 — LECTURAS. Hasta aqui el pillar solo emitia chunks cuando
        # habia una ESCRITURA: un metodo que solo hace SELECT no dejaba rastro
        # en el indice. Medido en un proyecto React de prueba — la lista entera de DB_IMPACT eran
        # create/update/remove/moveToTrash/restore/setPinned/duplicate, ni un
        # SELECT, y la respuesta repetia cinco veces "sin chunk DB_IMPACT, no
        # hay SELECT que filtre por remind_at a la vista".
        #
        # En un repositorio el WHERE de una lectura ES el contrato: `findAll`
        # excluye `deleted_at IS NULL AND archived = 0`, `findById` tambien,
        # `findByIdIncludingTrash` no. Eso decide si un endpoint devuelve 404
        # o 200, que suele ser justo la pregunta. Se emite simetrico al de
        # escritura, con el WHERE, que es el dato que no se puede deducir.
        _selects = _sql_selects(body_text)
        if _selects:
            _tablas_r, _wheres = [], []
            for _tb in _selects:
                if _tb.lower() not in [x.lower() for x in _tablas_r]:
                    _tablas_r.append(_tb)
            for _m in _SQL_WHERE_RE.finditer(body_text):
                _w = _hasta_parentesis_sin_abrir(" ".join(_m.group(1).split())[:160])
                if _w and _w not in _wheres:
                    _wheres.append(_w)
            # V11.9.86 — WHERE ARMADO EN RUNTIME. Medio repo real no escribe
            # el WHERE en el literal: lo monta por partes
            # (`const where = ['n.deleted_at IS NULL']` + `where.push(...)`) y
            # lo une al final. Ahi el chunk salia SIN WHERE, que es justo
            # donde mas falta hace: `findAll` de un proyecto React de prueba filtra
            # `n.remind_at IS NOT NULL` por esa via, y el chunk no decia nada.
            # Se recogen los literales que entran al array de condiciones.
            for _m in _SQL_COND_INIT_RE.finditer(body_text):
                for _lm in _SQL_LITERAL_RE.finditer(_m.group(1)):
                    _w = " ".join((_lm.group(1) or _lm.group(2) or "").split())[:120]
                    if _w and _w not in _wheres:
                        _wheres.append(_w)
            for _m in _SQL_COND_RE.finditer(body_text):
                _w = " ".join((_m.group(1) or _m.group(2) or "").split())[:120]
                if _w and _w not in _wheres:
                    _wheres.append(_w)
            _p = [f"DB_READ: {method_name} ops=[SELECT]",
                  f"tables=[{', '.join(_tablas_r[:5])}]"]
            if _wheres:
                # El tope era 3 y `findAll` tiene seis condiciones: salian
                # `deleted_at IS NULL` y `tag_id = ?` y se caia
                # `archived = 0`, con lo que la linea afirmaba que findAll SI
                # devuelve archivadas. En un contrato de lectura —cuyo valor
                # entero es que filas NO devuelve— recortar en silencio es
                # peor que no emitirlo. Sube el tope, y si aun asi sobra, se
                # DICE cuantas faltan.
                _TOPE_W = 12
                _txt_w = " | ".join(_wheres[:_TOPE_W])
                if len(_wheres) > _TOPE_W:
                    _txt_w += f" | …(+{len(_wheres) - _TOPE_W} condiciones)"
                _p.append("WHERE=[" + _txt_w + "]")
            result["db_impact"].append(" ".join(_p) + f" [{path}]")
            return

        if not writes and not re.search(r"\.\s*(?:delete|softDelete)\s*\(", body_text):
            return
        # V11.9.123 — las operaciones, por quien las recibe. Antes era toda
        # `.update(`/`.save(` del cuerpo: `this.recognitionService.upsert()`
        # (delegar en otro servicio) salia como escritura sin tabla, y
        # `createQueryBuilder` contaba como operacion, asi que un SELECT
        # (`listClients`) se publicaba como escritura.
        writes = _ops_de_escritura(body_text, _ts_repos, _ts_mongoose)
        if not writes:
            return
        # Todas las escrituras del metodo, no solo la primera, y leidas como
        # objeto (ver `_claves_de_objeto`).
        col_names = _columnas_escritas(
            body_text, comentarios=os.path.splitext(path)[1].lower() in _EXT_COMENTARIO_C)
        ops_str = ', '.join(sorted(set(writes)))
        _TOPE_COLS = 16
        col_str = (f" columns=[{', '.join(col_names[:_TOPE_COLS])}"
                   + (f", …(+{len(col_names) - _TOPE_COLS} columnas)"
                      if len(col_names) > _TOPE_COLS else "")
                   + "]") if col_names else ""
        # `tables=[...]` como el camino SQL: es lo que lee el servidor para
        # poner primero las lineas de las tablas de la respuesta. Con
        # `table='x'` (el formato de antes) esa prioridad no las veia.
        _tablas_orm, _modelos_orm = _ts_tablas_escritas(body_text, _ts_repos, _ts_entidades,
                                                        _ts_retornos)
        if not _tablas_orm and entity_table:
            _tablas_orm = [entity_table]
        table_str = (f" tables=[{', '.join(_tablas_orm)}]" if _tablas_orm
                     else f" models=[{', '.join(_modelos_orm[:6])}]" if _modelos_orm else "")
        result["db_impact"].append(
            f"DB_IMPACT: {method_name} ops=[{ops_str}]{table_str}{col_str} [{path}]"
        )

    def _extract_cross_calls(method_name: str, node):
        """P1.3 — Detecta HTTP outbound con path literal/template y emite
        chunks `cross_call` para que el multi-proyecto cruce los proyectos.

        Captura DOS patrones reales:
          1. this.http.patch(`/admin/players/${id}`, dto)   — directo
          2. this.patch(`/admin/players/${id}`, dto)         — wrapper
             (CacheApiService.patch/get/post/delete que internamente
              hacen this.http.<verb>(url) con url ya construida)

        El guard barato es 'hay un literal que empieza con / en el cuerpo'.
        La regex _HTTP_CALL_RE ya exige verbo http (get|post|patch|put|
        delete|head) + primer arg path-literal que empieza con '/', así
        que descarta array.map(), repo.get(id), etc. (no empiezan con /).
        El path se normaliza (${...} y :param → '*') para matching laxo
        contra endpoints `@Patch('players/:playerId')` del receptor.
        """
        # Sin comentarios: un `// axios.post('/old/path')` comentado no es
        # una llamada cross-project. Offsets preservados.
        body = strip_comments_for_scan(get_text(node), path)
        if not body or '/' not in body:
            return
        # Las bases se leen del fichero ENTERO (la constante vive fuera del metodo).
        body = _sustituir_bases(body, _bases_url)
        seen_calls: set[str] = set()
        for m in _HTTP_CALL_RE.finditer(body):
            verb = m.group('verb').upper()
            raw_path = m.group('path')
            # Normalizar params al estilo Swagger: ${id}/:param → {id}.
            # Antes usábamos '*', pero el LLM summarizer (Haiku) tomaba la
            # secuencia /*/ como bloque de comentario JS y la comía,
            # dejando '//' al renderizar. {id} es estándar OpenAPI/Swagger
            # y ningún parser lo malinterpreta.
            norm_path = _PATH_PARAM_RE.sub('{id}', raw_path)
            key = f"{verb} {norm_path}"
            if key in seen_calls:
                continue
            seen_calls.add(key)
            result["cross_calls"].append(
                f"CROSS_CALL: {verb} {norm_path} FROM {method_name} [{path}]"
            )

    def _extract_flow(method_name: str, node):
        """Llamadas internas del método: A → B → C."""
        calls: list[str] = []
        def collect(n):
            # PHP: tres tipos de nodo distintos y NINGUNO tiene campo
            # 'function' salvo function_call_expression. `$this->foo()` es
            # member_call_expression con campos object/name, y `Model::find()`
            # es scoped_call_expression con scope/name. Mirando solo
            # 'call_expression' el pilar de flujos estaba a cero en PHP.
            if n.type in ('member_call_expression', 'nullsafe_member_call_expression',
                          'scoped_call_expression'):
                obj = n.child_by_field_name('object') or n.child_by_field_name('scope')
                nom = n.child_by_field_name('name')
                if nom:
                    sep = '::' if n.type == 'scoped_call_expression' else '->'
                    # Solo la punta, y solo el identificador: el `object` de
                    # `Validator::make($input, [...])->validate()` es la
                    # llamada entera, y sin recortarla salia
                    # `make($input, [->validate`.
                    izq = get_text(obj).split('\n')[0].strip() if obj else ''
                    izq = izq.split('->')[-1].split('::')[-1].lstrip('$')
                    _m_id = re.match(r'(\w+)', izq)
                    izq = _m_id.group(1) if _m_id else ''
                    if izq and '(' in get_text(obj or node):
                        # Era una llamada, no un objeto: `make(...)->validate`
                        # no aporta el `make`.
                        izq = izq if izq.isidentifier() else '' 
                    cleaned = f"{izq}{sep}{get_text(nom)}" if izq else get_text(nom)
                    if len(cleaned) > 2 and get_text(nom) not in _NOISE_CALLS:
                        calls.append(cleaned)
                for c in n.children:
                    collect(c)
                return
            if n.type in ('call_expression', 'function_call_expression'):
                fn = n.child_by_field_name('function')
                if fn:
                    raw = get_text(fn)
                    cleaned = raw.strip()
                    if '=>' in cleaned or cleaned.startswith('('):
                        return
                    parts = cleaned.split('.')
                    if len(parts) > 3:
                        parts = parts[:3]
                    cleaned = '.'.join(parts).split('(')[0].strip()
                    if (len(cleaned) > 2 and cleaned not in _NOISE_CALLS
                            and ('.' in cleaned or len(cleaned) > 4)):
                        calls.append(cleaned)
            for c in n.children:
                collect(c)
        collect(node)
        seen: set[str] = set()
        unique: list[str] = []
        for c in calls:
            if c not in seen:
                seen.add(c)
                unique.append(c)
        if len(unique) >= 2:
            seq = " → ".join(unique[:15])
            result["flows"].append(f"FLOW: {method_name} [{path}]\nCALLS: {seq}")

    def _extract_error_paths(method_name: str, node):
        """Recorre el subárbol del método buscando try_statement."""
        def collect(n):
            if n.type == 'try_statement':
                try_body = ""
                catch_text = ""
                for child in n.children:
                    # 'compound_statement' es el cuerpo del try en PHP: sin
                    # el, el chunk salia con "TRY:" vacio y solo el catch.
                    if child.type in ('statement_block', 'block', 'compound_statement'):
                        if not try_body:
                            try_body = get_text(child)[:400]
                    elif child.type in ('catch_clause', 'except_clause'):
                        catch_text = get_text(child)[:600]
                if catch_text:
                    result["error_paths"].append(
                        f"ERROR_PATH: {method_name} [{path}]\n"
                        f"TRY: {try_body}\n"
                        f"CATCH: {catch_text}"
                    )
            for c in n.children:
                collect(c)
        collect(node)

    # ----- Walk principal -----

    def walk(node):
        nonlocal method_count, arrow_field_count

        # Class boundary: push/pop nombre
        if node.type in ('class_declaration', 'class_definition',
                         'impl_item', 'trait_item'):
            cname = None
            # Rust `impl Trait for Foo`: el primer type_identifier es el
            # TRAIT; el tipo que se implementa va en el campo `type`.
            if node.type == 'impl_item':
                _tn = node.child_by_field_name('type')
                if _tn is not None:
                    cname = get_text(_tn).split('<', 1)[0].strip() or None
            for child in ([] if cname else node.children):
                # 'name' es PHP. Sin el, class_stack quedaba en "<anon>" y el
                # pilar DEPS no podia nombrar la clase.
                if child.type in ('type_identifier', 'identifier', 'name'):
                    cname = get_text(child)
                    break
            class_stack.append(cname or "<anon>")
            try:
                start_line = node.start_point[0] + 1
                if cname and cname not in result["symbols"]:
                    result["symbols"][cname] = start_line
                real_start = _real_start_byte(node.start_byte)
                text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
                key = (node.start_byte, node.end_byte)
                # Solo indexar la CLASE COMPLETA si entra entera en un chunk.
                # Si no entra, NO se trunca: se omite el chunk de clase y se
                # indexan los métodos individuales completos (al recursar abajo).
                if 50 < len(text) <= CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                    seen_ranges.add(key)
                    result["chunks"].append({"text": text, "line": start_line})
                for child in node.children:
                    walk(child)
            finally:
                class_stack.pop()
            return

        # Interface: solo si entra completa (igual criterio que clase)
        if node.type in ('interface_declaration', 'struct_item', 'enum_item'):
            start_line = node.start_point[0] + 1
            iname = None
            for child in node.children:
                if child.type in ('type_identifier', 'identifier'):
                    iname = get_text(child)
                    break
            if iname and iname not in result["symbols"]:
                result["symbols"][iname] = start_line
            real_start = _real_start_byte(node.start_byte)
            # Rust: los campos salen del AST, no del regex de interfaces TS.
            if node.type in ('struct_item', 'enum_item') and iname:
                _fields_rs = []
                for _lst in node.children:
                    if _lst.type in ('field_declaration_list',
                                     'enum_variant_list',
                                     'ordered_field_declaration_list'):
                        for _f in _lst.children:
                            if _f.type in ('field_declaration', 'enum_variant'):
                                _fields_rs.append(" ".join(get_text(_f).split()))
                _kind = "Struct" if node.type == 'struct_item' else "Enum"
                result["contracts"].append(
                    f"CONTRACT: {_kind} {iname} {{ {'; '.join(_fields_rs[:18])} }} [{path}]")
                iname_contrato_hecho = True
            else:
                iname_contrato_hecho = False
            # CONTRACT para la interfaz. El cuerpo ya se indexa como chunk de
            # codigo, pero el bloque de superficie del MCP se construye con
            # contratos: sin esto, un componente salia como `NoteList()` sin
            # sus props, y para meter un checkbox lo que hace falta es la
            # firma. Medido: el agente abria el .tsx justo para verla.
            if iname and not iname_contrato_hecho:
                _itxt = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace")
                _fields = _fields_de_interfaz(_itxt)
                if _fields:
                    result["contracts"].append(
                        f"CONTRACT: Interface {iname} {{ {'; '.join(_fields[:18])} }} [{path}]"
                    )
            text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
            key = (node.start_byte, node.end_byte)
            if 50 < len(text) <= CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                seen_ranges.add(key)
                result["chunks"].append({"text": text, "line": start_line})
            elif len(text) > CODE_CHUNK_MAX_CHARS and key not in seen_ranges:
                # Interface gigante: partir por líneas completas, nunca a mitad
                seen_ranges.add(key)
                for part in _split_by_lines(text, start_line):
                    result["chunks"].append(part)
            for child in node.children:
                walk(child)
            return

        def _procesar_funcion(node, _nombre_forzado=None, _fn=None):
            nonlocal method_count
            method_count += 1
            start_line = node.start_point[0] + 1
            real_start = _real_start_byte(node.start_byte)
            text = content_bytes[real_start:node.end_byte].decode("utf8", errors="replace").strip()
            # PHP: las anotaciones del docblock (@Route, @Security, @IsGranted)
            # dicen QUIÉN puede usar el método y por qué ruta. En un monolito Symfony lo único
            # que ata ClientPaymentController a "Venta Presente" es
            # ROLE_..._EDIT_SALE_PRESENT en @Security (una tarea real). Se anteponen solo
            # esas líneas, no la prosa del comentario.
            if path.endswith(".php"):
                _prev = node.prev_named_sibling
                if _prev is not None and _prev.type == "comment":
                    _doc = get_text(_prev)
                    _anot, _cur, _prof = [], None, 0
                    for l in _doc.splitlines():
                        l = l.strip(" *\t/")
                        if _cur is None and re.match(r"@(Route|Security|IsGranted|Method|ParamConverter)\b", l):
                            _cur, _prof = l, l.count("(") - l.count(")")
                        elif _cur is not None:
                            _cur += " " + l
                            _prof += l.count("(") - l.count(")")
                        if _cur is not None and _prof <= 0:
                            _anot.append(re.sub(r"\s+", " ", _cur))
                            _cur = None
                    if _anot:
                        text = "/** " + " | ".join(_anot)[:600] + " */\n" + text
            key = (node.start_byte, node.end_byte)
            # Umbral 15 (no 50): un método con nombre aunque corto es código
            # útil. Si la clase contenedora se omitió por tamaño, perder
            # métodos cortos significaría perderlos del índice del todo.
            if len(text) > 15 and key not in seen_ranges:
                seen_ranges.add(key)
                if len(text) <= CODE_CHUNK_MAX_CHARS:
                    result["chunks"].append({"text": text, "line": start_line})
                else:
                    # Método más grande que el límite: partir por LÍNEAS completas,
                    # nunca a mitad de instrucción. Header marca [parte N/M].
                    for part in _split_by_lines(text, start_line):
                        result["chunks"].append(part)

            contract = (_extract_contract(_fn, _nombre_forzado) if _fn is not None
                        else _extract_contract(node))
            if contract:
                result["contracts"].append(contract)

            dep = _extract_constructor_deps(node)
            if dep:
                result["deps"].append(dep)

            mname = _nombre_forzado
            for child in (node.children if not mname else ()):
                # EL NODO DEL NOMBRE EN PHP SE LLAMA 'name'.
                #
                # Esta tupla conocia TypeScript ('property_identifier') y
                # Python ('identifier'), y nada mas. En PHP `mname` se quedaba
                # en None y con ella se caia TODO lo que cuelga de este
                # bloque: contracts, deps, db_impact, flows, error_paths y
                # symbols. SEIS pilares de doce a cero en los cuatro proyectos
                # Laravel, y en silencio: chunks y health si se llenaban, asi
                # que el fichero aparecia indexado.
                #
                # Medido en app/Models/Invoice.php antes del arreglo: 18
                # chunks, 79 de health y 0 de todo lo demas.
                if child.type in ('property_identifier', 'identifier', 'name'):
                    mname = get_text(child)
                    break
            if mname and mname != 'constructor':
                if mname not in result["symbols"]:
                    result["symbols"][mname] = start_line
                body_text = get_text_raw(node)
                _extract_flow(mname, node)
                _extract_error_paths(mname, node)
                _extract_cross_calls(mname, node)  # P1.3
                if lang == 'php' and _php_consts is not None:
                    result["cross_calls"].extend(_cross_calls_php(mname, get_text_raw(node), _php_consts, path))
                for _q in _colas_de_metodo(mname, strip_comments_for_scan(body_text, path), lang, path):
                    result["contracts"].append(_q)
                if uses_db:
                    if lang == 'php':
                        _php = _db_impact_php(
                            mname, strip_comments_for_scan(body_text, path),
                            path, _php_modelos)
                        if _php and not (_doctrine_mapa and "tables=[no resuelta]" in _php):
                            result["db_impact"].append(_php)
                        result["db_impact"].extend(_db_impact_doctrine(
                            mname, body_text, path, _doctrine_mapa, _doctrine_repo, _repos_php))
                    else:
                        _extract_db_impact_for_method(
                            mname, strip_comments_for_scan(body_text, path))

        # Method / function: extrae chunk + contract + deps + flow + error_paths + db_impact
        if node.type in ('method_definition', 'function_declaration', 'method_declaration',
                         'function_definition', 'function_item'):
            _procesar_funcion(node)
            return

        # V11.9.124 — `export const listClients = async (...) => {...}` a nivel
        # de modulo: el estilo entero de un frontend Remix/Node. No era un
        # metodo para el walk, asi que ni chunk, ni contrato, ni llamadas HTTP:
        # de customers.api.server.ts (403 lineas) solo quedaba `API_URL`.
        if node.type == 'variable_declarator' and node.parent is not None and \
                node.parent.type in ('lexical_declaration', 'variable_declaration') and \
                node.parent.parent is not None and \
                node.parent.parent.type in ('program', 'export_statement'):
            _val = node.child_by_field_name('value')
            _nom = node.child_by_field_name('name')
            if _val is not None and _nom is not None and _nom.type == 'identifier' and \
                    _val.type in ('arrow_function', 'function_expression', 'function'):
                _decl = node.parent.parent if node.parent.parent.type == 'export_statement' else node.parent
                _procesar_funcion(_decl, get_text(_nom), _val)
                return

        # B2 FIX: public_field_definition con arrow function (onClick = () => {})
        if node.type == 'public_field_definition':
            for child in node.children:
                if child.type == 'arrow_function':
                    arrow_field_count += 1
                    break

        for child in node.children:
            walk(child)

    walk(tree.root_node)

    # Module-level values govern runtime rules too (for example transition
    # whitelists). Methods alone are insufficient to prepare a safe edit.
    if lang in ('typescript', 'tsx', 'javascript'):
        for top in tree.root_node.named_children:
            declaration = top
            if top.type == 'export_statement':
                declaration = next((c for c in top.named_children
                                    if c.type in ('lexical_declaration', 'variable_declaration')), top)
            if declaration.type not in ('lexical_declaration', 'variable_declaration'):
                continue
            declarations = [c for c in declaration.named_children if c.type == 'variable_declarator']
            # Arrow/function values already have their own method extractor.
            values = [(c.child_by_field_name('name'), c.child_by_field_name('value')) for c in declarations]
            values = [(name, value) for name, value in values if name is not None and
                      name.type == 'identifier' and value is not None and
                      value.type not in ('arrow_function', 'function_expression')]
            if not values:
                continue
            text = get_text_raw(declaration)
            key = (declaration.start_byte, declaration.end_byte)
            if key not in seen_ranges and len(text) <= CODE_CHUNK_MAX_CHARS:
                seen_ranges.add(key)
                result['chunks'].append({'text': text, 'line': declaration.start_point[0] + 1})
                for name, _ in values:
                    symbol = get_text(name)
                    result['symbols'][symbol] = declaration.start_point[0] + 1
                    result['contracts'].append(f'CONTRACT: Constant {symbol} [{path}]')

        # Top-level calls (`onMounted(async () => ...)`, `watch(...)`, `app.use(...)`,
        # `router.get(...)`): they are where a Vue/React view or a module wires its
        # behaviour, and they are not functions, so the walk above skipped them. A view
        # that loads its data in onMounted was invisible as a caller of the API function
        # (measured: PedidoDetalle.vue never showed up as a user of obtenerPedido).
        for top in tree.root_node.named_children:
            if top.type != 'expression_statement':
                continue
            text = get_text_raw(top).strip()
            key = (top.start_byte, top.end_byte)
            if len(text) <= 15 or key in seen_ranges:
                continue
            seen_ranges.add(key)
            if len(text) <= CODE_CHUNK_MAX_CHARS:
                result['chunks'].append({'text': text, 'line': top.start_point[0] + 1})
            else:
                result['chunks'].extend(_split_by_lines(text, top.start_point[0] + 1))

    # Health: total_lines + method_count (incluyendo arrow fields)
    public_methods = method_count + arrow_field_count
    verdict = " Violates Regla 500 (God Service)." if total_lines > 500 else ""
    result["health"] = f"DEBT: {fname} has {total_lines} lines and {public_methods} public methods.{verdict} [{path}]"

    # Fallback: si el walk no produjo chunks (archivo sin clases/métodos
    # reconocibles), indexar el contenido completo partido por líneas.
    if not result["chunks"]:
        if len(content) <= CODE_CHUNK_MAX_CHARS:
            result["chunks"] = [{"text": content, "line": 1}]
        else:
            result["chunks"] = _split_by_lines(content, 1)

    # P1.4 — DTOs forzados como chunk completo.
    # Los DTOs son clases sin métodos (solo props + decoradores class-validator
    # /class-transformer). El walk los emite como chunk de clase solo si la
    # clase entera está dentro de CODE_CHUNK_MAX_CHARS y supera 50 chars.
    # Para DTOs pequeños con decoradores únicamente (sin cuerpo de métodos),
    # el agente recurría a Read local porque el RAG no los traía.
    # Forzamos: para *.dto.ts (y .request.ts/.response.ts en algunos stacks),
    # si el archivo cabe entero y aún no hay un chunk de archivo completo,
    # se añade uno. Sin alterar el resto del pipeline.
    _is_dto_file = (
        fname.endswith(('.dto.ts', '.request.ts', '.response.ts'))
    )
    if _is_dto_file and len(content) <= CODE_CHUNK_MAX_CHARS:
        # ¿Ya tenemos un chunk que cubra TODO el archivo (línea 1)?
        already_full = any(
            c.get("line", 0) == 1 and len(c.get("text", "")) >= int(len(content) * 0.9)
            for c in result["chunks"]
        )
        if not already_full:
            result["chunks"].append({"text": content.strip(), "line": 1})

    # --- PASE A NIVEL DE FICHERO -------------------------------------------
    # Lo que no vive dentro de un metodo y el walk del AST por tanto no ve:
    # el DDL del esquema y la tabla de rutas. Son los dos motivos por los que
    # un agente con RAG seguia abriendo ficheros (medido: grep de db.ts y
    # sed de notes.routes.ts en una sesion real).

    # 1) Esquema: CREATE TABLE con columnas, PK y FKs.
    #    Las migraciones van aparte: el DDL original de 'notes' declara 6
    #    columnas y la tabla real tiene 10 — las 4 que faltan entraron por
    #    ALTER TABLE ... ADD COLUMN, y una de ellas (deleted_at) es la
    #    columna de la que iba la feature. Un esquema a medias presentado
    #    como literal es peor que no darlo: el agente va a comprobarlo.
    _alters: dict[str, list[str]] = {}
    for _am in re.finditer(
        r"ALTER\s+TABLE\s+[`\"\[]?(\w+)[`\"\]]?\s+ADD\s+(?:COLUMN\s+)?"
        r"[`\"\[]?(\w+)[`\"\]]?\s+([\w()]+)",
        scan, re.IGNORECASE,
    ):
        _alters.setdefault(_am.group(1), []).append(
            f"{_am.group(2)} {_am.group(3)} [migración]")

    for m in _CREATE_TABLE_RE.finditer(scan):
        table = m.group(1)
        # Cuerpo entre parentesis, contando anidamiento (hay ")" en los tipos).
        i, depth, start = m.end() - 1, 0, m.end()
        while i < len(content):
            if content[i] == '(':
                depth += 1
            elif content[i] == ')':
                depth -= 1
                if depth == 0:
                    break
            i += 1
        body = content[start:i]
        cols, pk, fks = [], None, []
        for raw in re.split(r",(?![^(]*\))", body):
            line = " ".join(raw.split())
            if not line:
                continue
            up = line.upper()
            if up.startswith("PRIMARY KEY"):
                pk = line[line.find("(") + 1:line.rfind(")")].strip() if "(" in line else line
                continue
            if up.startswith(("FOREIGN KEY", "CONSTRAINT")):
                fks.append(line)
                continue
            if up.startswith(("UNIQUE", "CHECK", "INDEX", "KEY ")):
                continue
            parts = line.split()
            if len(parts) >= 2:
                col = parts[0].strip('`"[]')
                flags = []
                if "PRIMARY KEY" in up:
                    flags.append("PK")
                    pk = pk or col
                if "NOT NULL" in up:
                    flags.append("NOT NULL")
                if "REFERENCES" in up:
                    ref = re.search(r"REFERENCES\s+(\w+)\s*\(?(\w+)?", line, re.IGNORECASE)
                    if ref:
                        flags.append(f"-> {ref.group(1)}({ref.group(2) or ''})")
                cols.append(f"{col} {parts[1]}" + (f" [{', '.join(flags)}]" if flags else ""))
        if not cols:
            continue
        for _ac in _alters.pop(table, []):
            if _ac.split()[0] not in [c.split()[0] for c in cols]:
                cols.append(_ac)
        parts_out = [f"DB_SCHEMA: table '{table}'", f"COLUMNS: {'; '.join(cols[:25])}"]
        if pk:
            parts_out.append(f"PRIMARY KEY: {pk}")
        for fk in fks[:5]:
            parts_out.append(f"FK: {fk}")
        result["db_impact"].append(" | ".join(parts_out) + f" [{path}]")

    # Migraciones de tablas cuyo CREATE TABLE vive en otro fichero: se
    # emiten sueltas y el MCP las fusiona en la linea DB_SCHEMA de la tabla.
    for _tb, _acs in _alters.items():
        result["db_impact"].append(
            f"DB_SCHEMA_ALTER: table '{_tb}' | ADD COLUMNS: {'; '.join(_acs[:25])}"
            f" [{path}]")

    # 2) Rutas HTTP, EN ORDEN DE DECLARACION — el orden importa en Express
    #    (una ruta literal declarada despues de una parametrica no se alcanza).
    lineas_src = content.split("\n")

    def _anotar(ini: int) -> tuple[str, str]:
        """Comentario inmediatamente anterior a la ruta y a que llama su handler.

        El comentario importa: ahi es donde se documentan restricciones que no
        se deducen del codigo, como "estas rutas deben ir ANTES de /:id para
        que no las capture como parametro". Y la llamada dice que hace el
        endpoint sin tener que leerlo. Sin las dos cosas el agente abria el
        fichero igual, aunque tuviera la lista de rutas.
        """
        literal = lineas_src[ini - 1].strip() if 0 <= ini - 1 < len(lineas_src) else ""
        comentario = ""
        j = ini - 2
        while j >= 0 and not lineas_src[j].strip():
            j -= 1
        if j >= 0:
            prev = lineas_src[j].strip()
            if prev.startswith(("//", "*", "/*", "#")):
                comentario = prev.lstrip("/*# ").strip()
        llamadas = []
        _desde = ini
        if literal.startswith("@"):
            # V11.9.124 — NestJS: entre `@Get('teams')` y el metodo puede haber
            # 30 lineas de `@ApiResponse({...})`. La ventana de 14 no llegaba
            # al handler y la ruta salia sin el: `GET /catalog/teams ::
            # @Get('teams')`, imposible de unir con `getTeams`. Se salta hasta
            # la firma (primera linea fuera de los parentesis de decoradores).
            _prof = 0
            _ls = scan.split("\n")  # sin comentarios: un `/** @param */` no es la firma
            for k in range(ini - 1, min(ini + 120, len(_ls))):
                _l = _ls[k]
                _st = _l.strip()
                if _prof == 0 and k > ini - 1 and not _st.startswith("@") and _st:
                    _mf = re.match(r"(?:(?:public|private|protected|async|static)\s+)*([A-Za-z_$][\w$]*)\s*[(<]", _st)
                    if _mf:
                        llamadas.append(_mf.group(1))
                        _desde = k + 1
                    break
                _prof += _l.count("(") + _l.count("{") + _l.count("[") \
                    - _l.count(")") - _l.count("}") - _l.count("]")
        for k in range(_desde, min(_desde + 14, len(lineas_src))):
            for c in re.findall(r"\b((?:repo|tagsRepo|service|svc|\w+Repo|\w+Service)\.\w+)\s*\(",
                                lineas_src[k]):
                if c not in llamadas:
                    llamadas.append(c)
            if lineas_src[k].startswith("});") or lineas_src[k].startswith("}"):
                break
        return comentario, ", ".join(llamadas[:4]), literal

    rutas = []
    for m in _ROUTE_CALL_RE.finditer(scan):
        linea = scan[:m.start()].count("\n") + 1
        rutas.append((linea, m.group(1).upper(), m.group(2)) + _anotar(linea))
    _prefijos = [(m.start(), (m.group(1) or m.group(2) or "").strip("/"))
                 for m in _CONTROLLER_PREFIX_RE.finditer(scan)]
    for m in _ROUTE_DECORATOR_RE.finditer(scan):
        linea = scan[:m.start()].count("\n") + 1
        # El @Controller que la contiene es el ultimo declarado antes que ella.
        _pref = next((p for pos, p in reversed(_prefijos) if pos < m.start()), "")
        _ruta = "/" + "/".join(x for x in (_pref, m.group(2).strip("/")) if x)
        rutas.append((linea, m.group(1).upper(), _ruta) + _anotar(linea))
    if rutas:
        rutas.sort()
        # Dedup por (linea, verbo, ruta): las dos regex (llamada y decorador)
        # pueden casar sobre el mismo punto del fichero, y el agente veia el
        # mismo endpoint repetido gastando contexto. Se queda el primero, que
        # tras el sort es el de anotacion mas completa.
        vistas, unicas = set(), []
        for r in rutas:
            k = (r[0], r[1], r[2])
            if k in vistas:
                continue
            vistas.add(k)
            unicas.append(r)
        rutas = unicas
        partes = []
        # El tope de 30 cortaba EN SILENCIO: la cabecera decia "45 endpoints" y
        # listaba 30, y la ausencia de una ruta se lee como que no existe.
        _TOPE_RUTAS = 60
        for ln, verbo, ruta, comentario, llamadas, literal in rutas[:_TOPE_RUTAS]:
            # `line=N` y no `(LN)`: con el formato corto el summarizer
            # devolvia sistematicamente N+1 (probablemente alineando con la
            # primera linea del handler). Un numero de linea desplazado manda
            # el Edit del agente a un sitio equivocado.
            item = f"{verbo} {ruta} en {path}:{ln}"
            # La linea LITERAL (`router.post('/:id/tags', (req, res) => {`):
            # quien va a insertar un endpoint necesita la forma exacta, no
            # solo verbo y path. Medido — cuando esa cadena desaparecio de la
            # respuesta, el agente volvio a abrir el fichero de rutas.
            if literal:
                item += f"  ::  {literal[:150]}"
            if llamadas:
                item += f" -> {llamadas}"
            if comentario:
                item += f"  // {comentario[:120]}"
            partes.append(item)
        if len(rutas) > _TOPE_RUTAS:
            partes.append(f"… +{len(rutas) - _TOPE_RUTAS} endpoints mas en {path} "
                          f"(Lanzar: search_novus_knowledge(\"paths of "
                          f"{os.path.basename(path)}\", type_filter=\"routes\"))")
        result["contracts"].append(
            "ROUTES: {n} endpoints EN ORDEN DE DECLARACION (el orden es "
            "significativo: una ruta literal declarada despues de una "
            "parametrica no se alcanza) | {lista} [{p}]".format(
                n=len(rutas), lista="; ".join(partes), p=path)
        )

    return result


# V11.9.117 — EL LLM CAIDO NO PUEDE SUSTITUIR UN INDICE BUENO POR UNO PEOR.
# Medido en un monorepo grande: con el proxy de suscripción devolviendo 401 (token revocado)
# el sync siguio adelante, 7.471 intents omitidos de 7.467 ficheros, una hora de
# corrida; de haber terminado, el indice bueno se habria sustituido por uno SIN
# un solo resumen de fichero (los `summary` que usa la recuperacion), en
# silencio. El sync atomico (.115) protege de un corte a mitad, no de terminar
# "bien" con datos peores. Ahora: cortacircuitos temprano, y umbral final.
_INTENTS_PEDIDOS = 0
_INTENTS_SIN_LLM = 0
_CORTE_TEMPRANO_MIN = 25      # intentos antes de juzgar
_CORTE_TEMPRANO_FRAC = 0.9    # si casi todo falla desde el principio, se para
_UMBRAL_FINAL_FRAC = 0.2      # mas de esto sin resumen: no se sustituye el indice


class LLMCaidoError(RuntimeError):
    """El proveedor del LLM no responde a casi nada: indexar ahora degrada el indice."""


def _llm_caido_ahora() -> bool:
    # En el demo no hay LLM: no se aborta por "LLM caido", se indexa solo AST.
    if os.environ.get("NOVUS_DEMO") == "1":
        return False
    return (_INTENTS_PEDIDOS >= _CORTE_TEMPRANO_MIN
            and _INTENTS_SIN_LLM / _INTENTS_PEDIDOS > _CORTE_TEMPRANO_FRAC)


# --- PROCESO DE ARCHIVO ---
class _Progreso:
    """Porcentaje y ETA de la fase de ficheros, que es el 80% del indexado.

    Sin esto un sync de un monorepo son 90 minutos de nombres de fichero
    pasando sin que nadie sepa si va por el 10% o por el 90%, ni si merece la
    pena esperar o cortar. El total lo sabe el caller (`len(file_tasks)`), asi
    que solo hay que contar. asyncio es monohilo: no hace falta lock.
    """
    total = 0
    hechos = 0
    inicio = 0.0

    @classmethod
    def empezar(cls, total: int):
        cls.total, cls.hechos, cls.inicio = total, 0, time.time()

    @classmethod
    def marcar(cls) -> str:
        """Devuelve el prefijo '[1234/7980 15% · faltan 12m]'. Vacio si no hay
        total fijado (modos que no pasan por `empezar`)."""
        if not cls.total:
            return ""
        cls.hechos += 1
        pct = 100 * cls.hechos // cls.total
        transcurrido = time.time() - cls.inicio
        if cls.hechos >= 8 and transcurrido > 5 and cls.hechos < cls.total:
            resto = transcurrido / cls.hechos * (cls.total - cls.hechos)
            eta = f" · faltan {int(resto // 60)}m" if resto >= 60 else f" · faltan {int(resto)}s"
        else:
            eta = ""
        return f"[{cls.hechos}/{cls.total} {pct}%{eta}] "


def _frontend_http_calls(path: str, content: str) -> list[dict[str, str | int]]:
    """Extract literal API-client routes from frontend/server TypeScript modules."""
    if "apiFetcher" not in content:
        return []

    base_urls: dict[str, str] = {}
    for match in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*`([^`]+)`",
        content,
    ):
        value = re.sub(r"\$\{[^}]+\}", "", match.group(2))
        value = re.sub(r"^https?://[^/]+", "", value).split("?", 1)[0].rstrip("/")
        if value.startswith("/"):
            base_urls[match.group(1)] = value

    call_pattern = re.compile(
        r"\bapiFetcher\s*\.\s*(GET|POST|PUT|PATCH|DELETE|get|post|put|patch|delete)"
        r"\s*(?:<[^;]*>)?\s*\(\s*`([^`]+)`",
        re.DOTALL,
    )
    calls: list[dict[str, str | int]] = []
    for match in call_pattern.finditer(content):
        expression = match.group(2)
        alias = re.search(r"\$\{([A-Za-z_$][\w$]*)\}", expression)
        if alias and alias.group(1) in base_urls:
            path_value = base_urls[alias.group(1)] + expression[alias.end():]
        elif expression.startswith("/"):
            path_value = expression
        else:
            continue

        path_value = re.sub(r"\$\{[^}]+\}", "{id}", path_value)
        path_value = re.sub(r"/:[A-Za-z_$][\w$]*", "/{id}", path_value)
        path_value = path_value.split("?", 1)[0].rstrip("/") or "/"
        declarations = list(re.finditer(
            r"\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(",
            content[:match.start()],
        ))
        caller = declarations[-1].group(1) if declarations else os.path.basename(path)
        line = content.count("\n", 0, match.start()) + 1
        calls.append({
            "method": match.group(1).upper(),
            "path": path_value,
            "caller": caller,
            "line": line,
        })
    return calls


def _php_http_calls(path: str, content: str) -> list[dict[str, str | int]]:
    """Extract PHP service-client calls when verb/path are statically recoverable."""
    if not path.lower().endswith(".php"):
        return []

    constants = {
        match.group(1): match.group(3)
        for match in re.finditer(
            r"\b(?:public\s+|protected\s+|private\s+)?const\s+"
            r"([A-Za-z_]\w*)\s*=\s*(['\"])(.*?)\2\s*;",
            content,
            re.DOTALL,
        )
    }
    call_pattern = re.compile(
        r"(?P<receiver>\$this(?:->[A-Za-z_]\w+)?|\$[A-Za-z_]\w+)"
        r"\s*->\s*(?P<client>consultV2|consult)\s*\("
    )
    calls: list[dict[str, str | int]] = []
    for match in call_pattern.finditer(content):
        args, _ = _args_equilibrados(content, match.end(), comentarios=True)
        client = match.group("client")
        match.group("receiver")
        if client == "consultV2":
            if len(args) < 2:
                continue
            base_arg, route_arg = args[0], args[1]
            verb_arg = args[2] if len(args) > 2 else ""
        else:
            if not args:
                continue
            base_arg = ""
            route_arg = args[0]
            verb_arg = args[1] if len(args) > 1 else ""

        route_literal = re.match(r"\s*(['\"])(.*?)\1(?P<tail>.*)$", route_arg, re.DOTALL)
        if route_literal:
            route = route_literal.group(2)
            route_tail = route_literal.group("tail")
        else:
            variable = re.fullmatch(r"\s*\$([A-Za-z_]\w*)\s*", route_arg)
            if not variable:
                continue
            function_declarations = list(re.finditer(
                r"\bfunction\s+([A-Za-z_]\w*)\s*\(",
                content[:match.start()],
            ))
            scope_start = function_declarations[-1].start() if function_declarations else 0
            assignment_pattern = re.compile(
                rf"\${re.escape(variable.group(1))}\s*=\s*(['\"])(.*?)\1([^;]*);",
                re.DOTALL,
            )
            assignments = list(assignment_pattern.finditer(content[scope_start:match.start()]))
            if not assignments:
                continue
            assignment = assignments[-1]
            route = assignment.group(2)
            route_tail = assignment.group(3)

        if re.search(r"\.\s*\$[A-Za-z_]\w*", route_tail):
            route = route.rstrip("/") + "/{id}"

        prefix = ""
        base_constant = re.search(r"(?:self|static)::([A-Za-z_]\w*)", base_arg)
        if base_constant:
            prefix = constants.get(base_constant.group(1), "")
        route = re.sub(r"^https?://[^/]+", "", route)
        route = re.sub(r"\{\$?[A-Za-z_]\w*\}|\$[A-Za-z_]\w*", "{id}", route)
        route = re.sub(r"/+", "/", f"{prefix.rstrip('/')}/{route.lstrip('/')}")
        route = route.split("?", 1)[0].rstrip("/") or "/"

        verb_match = re.fullmatch(r"\s*(['\"])(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\1\s*", verb_arg, re.IGNORECASE)
        verb = verb_match.group(2).upper() if verb_match else "ALL"
        base_service = re.search(r"\$this->baseMs([A-Z][A-Za-z0-9]*)", base_arg)
        destination = ""
        if base_service:
            service_name = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", base_service.group(1)).lower()
            destination = f"ms-{service_name}"

        declarations = list(re.finditer(
            r"\bfunction\s+([A-Za-z_]\w*)\s*\(",
            content[:match.start()],
        ))
        caller = declarations[-1].group(1) if declarations else os.path.basename(path)
        calls.append({
            "method": verb,
            "path": route if route.startswith("/") else f"/{route}",
            "caller": caller,
            "destination": destination,
            "line": content.count("\n", 0, match.start()) + 1,
        })
    return calls


async def process_file(path, content, project_name, branch, table, hashes, stack="generic",
                       file_hash: str | None = None, records_sink: list | None = None,
                       symbols_sink: dict | None = None):
    """Procesa un archivo: 1 sola pasada AST + embeddings batcheados.

    Parámetros opcionales para sync total optimizado:
      file_hash: hash precalculado (evita re-leer disco si el caller ya lo tiene).
      records_sink: si se pasa, agrega los CodeIndex aquí en vez de hacer table.add().
                    El caller hace UN solo table.add(all_records) al final (bulk insert).
      symbols_sink: P1.1 — si se pasa, popula con name → (path, line) de cada
                    clase/interface/función/método de este archivo. Usado por
                    index_graph_semantically para enriquecer MEMBERS con paths.
    """
    async with file_semaphore:
        # Hash from disk so novus-rag update can compare consistently
        if file_hash is None:
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8', errors='ignore') as _pf:
                    disk_content = _pf.read()
            else:
                disk_content = content
            file_hash = get_file_hash(disk_content)
        if hashes.get(path) == file_hash:
            return

        print(f"    🧠 Processing: {path}")
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        data_batch = []
        try:
            ext = os.path.splitext(path)[1].lower()
            lang = LANG_MAP.get(ext)

            # === ÚNICO PARSE AST — alimenta TODOS los pillars ===
            # Fase rápida (P7): sin una sola llamada LLM. El fichero queda
            # indexado AST-only y SIN hash (línea 4761: sin INTENT no hay
            # hash), así que la continuación (--llm-continuation, o cualquier
            # novus-rag update) lo ve como cambiado y le pide su resumen.
            # Si el proceso muere a mitad, lo ya insertado tiene su chunk y
            # lo pendiente se reanuda — nunca se re-empieza de cero.
            extracted = extract_all_chunks(path, content, lang)
            outbound_calls = _frontend_http_calls(path, content) + _php_http_calls(path, content)
            for call in outbound_calls:
                destination = call.get("destination", "")
                cross_call = (
                    f"CROSS_CALL: {call['method']} {call['path']} "
                    f"FROM {call['caller']}"
                    + (f" TO {destination}" if destination else "")
                )
                if cross_call not in extracted.get("cross_calls", []):
                    extracted.setdefault("cross_calls", []).append(cross_call)

            # P1.1 — alimentar mapa global de symbols para que index_graph_semantically
            # enriquezca MEMBERS con paths reales. Primero gana (no sobreescribir si
            # otro archivo ya tiene un símbolo del mismo nombre — colisiones reales
            # son raras tras la deduplicación por path completo).
            if symbols_sink is not None:
                for sname, sline in extracted.get("symbols", {}).items():
                    if sname not in symbols_sink:
                        symbols_sink[sname] = (path, sline)

            # 1. Intent summary (LLM) — omitido para swagger/decorators y en
            # fase rápida (P7: sin una sola llamada LLM; el fichero queda
            # indexado AST-only y sin hash, y la continuación le pide el resumen).
            summary = None
            intent_sin_llm = False
            if _FAST_PHASE:
                intent_sin_llm = True
            elif not is_swagger_decorator(path):
                global _INTENTS_PEDIDOS, _INTENTS_SIN_LLM
                if _llm_caido_ahora():
                    raise LLMCaidoError(
                        f"{_INTENTS_SIN_LLM} de {_INTENTS_PEDIDOS} resumenes sin LLM")
                _INTENTS_PEDIDOS += 1
                async with intent_semaphore:
                    for attempt_context in [content[:8000], content[:2000], content[:500]]:
                        try:
                            # El timeout del SDK es por intento: sus reintentos
                            # pueden multiplicarlo y dejar la fase muda minutos.
                            # Este limite cubre la llamada completa, reintentos incluidos.
                            try:
                                response = await asyncio.wait_for(llm.complete(
                                    f"Archivo: {path}\nContexto:\n{attempt_context}",
                                    system=STACK_INTENT_PROMPT + _language_indexed("intent"),
                                    timeout=API_TIMEOUT,
                                    openrouter=client,
                                    openrouter_model=SYNTH_MODEL_INTENT,
                                    openrouter_extra={"reasoning": SYNTH_REASONING},
                                ), timeout=API_TIMEOUT * (2 if os.getenv("NOVUS_LLM_FALLBACK_MODEL") else 1) + 1)
                            except TimeoutError as exc:
                                raise llm.LLMUnavailableError(
                                    f"tiempo total de espera agotado ({API_TIMEOUT:g}s)") from exc
                            summary = response.text.strip() or None
                            if summary:
                                break
                        except llm.LLMUnavailableError as exc:
                            # Reintentar con contextos mas cortos no arregla un proveedor caido.
                            intent_sin_llm = True
                            _INTENTS_SIN_LLM += 1
                            print(f"    ⚠️ Summary of {path} skipped, no LLM: {exc}")
                            break
                        except (RuntimeError, OSError, ValueError, TypeError, AttributeError):
                            continue

            # Sin INTENT el fichero se indexa igual, pero sin hash: el siguiente
            # reindex lo ve como cambiado y vuelve a pedir el resumen.
            stored_hash = "" if intent_sin_llm else file_hash

            # Construir lista de textos a embedear y embeber EN PARALELO via BatchEmbedder.
            # asyncio.gather agrupa todos los awaits y el BatchEmbedder los empaca
            # en requests grandes hacia OpenRouter (50 textos por request).
            embed_tasks: list[tuple[str, str]] = []  # (text, type)
            if summary:
                embed_tasks.append((f"INTENT: {summary}", "summary"))
            _tipo_chunk = extracted.get("tipo_chunk", "code")
            for chunk_obj in extracted["chunks"]:
                enriched = f"FILE: {path} (Line {chunk_obj['line']})\n{chunk_obj['text']}"
                # `_split_by_lines` corta por lineas completas a proposito, asi
                # que una sola linea gigante (codigo generado o minificado) sale
                # entera y revienta el limite de 8192 tokens del modelo. Se
                # descarta ESE chunk, con aviso: cortarlo a mitad de instruccion
                # romperia la garantia de integridad que el indice promete, y
                # 190k caracteres minificados no valen nada para recuperar.
                if len(enriched) > _MAX_EMBED_CHARS:
                    print(f"    ⚠️ Chunk of {len(enriched)} chars skipped in {path} "
                          f"(line {chunk_obj['line']}): over the model limit.")
                    continue
                embed_tasks.append((enriched, _tipo_chunk))
            for c in extracted["contracts"]:
                embed_tasks.append((c, "contract"))
            for d in extracted["deps"]:
                embed_tasks.append((d, "dependencies"))
            if extracted["health"]:
                embed_tasks.append((extracted["health"], "health"))
            for imp in extracted["db_impact"]:
                embed_tasks.append((imp, "db_impact"))
            for fl in extracted["flows"]:
                embed_tasks.append((fl, "flow"))
            for ep in extracted["error_paths"]:
                embed_tasks.append((ep, "error_path"))
            for cc in extracted.get("cross_calls", []):
                embed_tasks.append((cc, "cross_call"))  # P1.3

            # Los pilares (contract, deps, db_impact, flows, error_paths,
            # cross_call) se construyen sin tope de tamano. Un ultimo filtro
            # aqui cubre a todos de una vez, sin tener que acordarse en cada uno.
            _excedidos = [(t, k) for t, k in embed_tasks if len(t) > _MAX_EMBED_CHARS]
            if _excedidos:
                for _t, _k in _excedidos:
                    print(f"    ⚠️ Pillar {_k} of {len(_t)} chars skipped in {path}: "
                          f"over the model limit.")
                embed_tasks = [(t, k) for t, k in embed_tasks if len(t) <= _MAX_EMBED_CHARS]

            if embed_tasks:
                vectors = await asyncio.gather(*[get_embedding_async(t) for t, _ in embed_tasks])
                for (text, ttype), vec in zip(embed_tasks, vectors):
                    data_batch.append(CodeIndex(
                        vector=vec, text=text, path=path,
                        project=project_name, branch=branch, type=ttype, indexed_at=now_iso,
                        file_hash=stored_hash, commit_sha=_COMMIT_SHA,
                    ))

            if data_batch:
                if records_sink is not None:
                    # Modo bulk insert: el caller hace UN solo table.add() al final
                    records_sink.extend(data_batch)
                else:
                    # Modo smart-patch: delete + insert por archivo
                    table.delete(f"project = '{project_name}' AND branch = '{branch}' AND path = '{path}'")
                    table.add(data_batch)
                hashes[path] = stored_hash
            print(f"    ✅ {_Progreso.marcar()}Done: {path} ({len(data_batch)} chunks)")
        except LLMCaidoError:
            # No es un error de ESTE fichero: es la corrida entera la que tiene
            # que pararse. Tragarlo aqui (como cualquier otro error por fichero)
            # dejaba el cortacircuitos sin efecto.
            raise
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError, KeyError, IndexError, re.error) as e:
            import traceback
            print(f"    ⚠️ Error in {path}: {e}")
            print(f"    🔍 Traceback: {traceback.format_exc()[-300:]}")

# --- UTILIDADES ---
# Directorios de dependencias de terceros y de artefactos de build. NUNCA
# contienen código del proyecto, y hasta V11.9.65 el 99.8% del índice de
# NOVUS-STACK (194.435 de 194.794 chunks) era `venv/` y `venv_v9/`: el RAG se
# respondía a sí mismo con docstrings de PIL, httpx y lancedb.
#
# Regla de curado: solo nombres que jamás son fuente propia. Deliberadamente
# FUERA — `lib`, `env`, `packages`, `bin`, `src`, `app`, `deps`: son nombres que
# en algún proyecto real SÍ son código, y ocultarlos es peor que indexar ruido.

# DEPENDENCIAS VENDIDAS DENTRO DEL REPO
#
# Un proyecto puede llevar una dependencia versionada en su propio arbol, y por
# contenido es INDISTINGUIBLE de codigo propio: un proyecto Laravel tiene `nova/`, que es
# laravel/nova, 562 ficheros de PHP real con sus clases y sus metodos.
#
# `mix` ya lo excluye del pack leyendo el manifiesto (_novus_es_dependencia_vendida
# en el .zshrc), pero eso no basta: los dos recorridos de disco —el AUTO-PATCH
# del sync y TODO `--smart-all`— no tienen pack contra el que acotar, y en
# `novus-rag update` no hay pack siquiera. Excluirlo solo en `mix` lo devolvia en la
# pasada siguiente: 362 ficheros en el sync y 367 en el update.
#
# Asi que el criterio se calcula en LOS DOS LADOS a partir de la misma fuente,
# el manifiesto del proyecto, y ninguno necesita saber del otro:
#   composer.json -> repositories[{"type": "path", "url": "./nova"}]
#   package.json  -> dependencies con "file:./algo"
# Si el propio proyecto declara que algo es una dependencia, es una dependencia.
#
# Solo cuenta el PRIMER segmento de la ruta: en un monorepo los `packages/*`
# propios pueden declararse como repos path, pero viven bajo `packages/`, que no
# es lo que el manifiesto nombra.
@functools.lru_cache(maxsize=8)
def _dependencias_vendidas(raiz: str = ".") -> frozenset[str]:
    """Directorios de primer nivel que el manifiesto declara dependencias."""
    encontrados: set[str] = set()

    def _norm(u: object) -> str:
        if not isinstance(u, str):
            return ""
        return u.removeprefix("file:").removeprefix("./").strip("/")

    try:
        with open(os.path.join(raiz, "composer.json"), encoding="utf-8") as fh:
            comp = json.load(fh)
        repos = comp.get("repositories") or []
        if isinstance(repos, dict):
            repos = list(repos.values())
        for r in repos:
            if (isinstance(r, dict) and r.get("type") == "path"
                    and (u := _norm(r.get("url"))) and "/" not in u
                    and u not in (".", "..")):
                encontrados.add(u)
    except FileNotFoundError:
        pass  # sin composer.json: caso normal de cada stack que no es PHP
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"⚠️ [index] composer.json ilegible: {exc}", file=sys.stderr)

    try:
        with open(os.path.join(raiz, "package.json"), encoding="utf-8") as fh:
            pkg = json.load(fh)
        for clave in ("dependencies", "devDependencies", "optionalDependencies"):
            for v in (pkg.get(clave) or {}).values():
                if (isinstance(v, str) and v.startswith("file:")
                        and (u := _norm(v)) and "/" not in u
                        and u not in (".", "..")):
                    encontrados.add(u)
    except FileNotFoundError:
        pass  # sin package.json: caso normal de cada stack que no es Node
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"⚠️ [index] package.json ilegible: {exc}", file=sys.stderr)

    return frozenset(encontrados)


VENDORED_DIRS = {
    # El backstop de verdad: todo virtualenv tiene uno, se llame como se llame
    # el directorio que lo contiene.
    "site-packages", "dist-packages",
    "venv", "virtualenv",
    "node_modules", "bower_components", "jspm_packages",
    "vendored", "third_party", "third-party", "thirdparty", "godeps",
    "__pycache__", ".eggs", ".tox", ".nox",
    "Pods", "Carthage", "DerivedData",
    # Build output que `ignored_dirs` no cubría: Rust/Maven/Gradle y .NET.
    "target", "obj",
    # Copias de seguridad (p.ej. pg_basebackup: ficheros binarios numericos sin
    # extension) que el indexador trataba como codigo y chunkeaba a miles.
    "backups", "backup",
}

# `venv_v9`, `venv311`, `.venv-old`: el mismo venv con sufijo. Se compara contra
# el segmento completo, así que un `venv_helpers.py` nuestro no cae aquí.
_VENV_DIR_RE = re.compile(r"^\.?(?:venv|virtualenv)[\w.+-]*$", re.IGNORECASE)


# Espejo de NOVUS_DOC_SUBDIR_SKIP en .zshrc (la politica de que documentacion
# entra al RAG). Si no se replicase aqui, `novus-rag update` volveria a meter por
# la puerta de atras lo que `mix` descarta a proposito: en un monorepo grande eso son
# los documentos de planificación, planes fechados que se contradicen entre
# si y que el RAG devolveria con la misma confianza que el spec vigente.
_DOC_SUBDIR_SKIP = set(
    (os.environ.get("NOVUS_DOC_SUBDIR_SKIP") or
     "plans plan logs log releases release-notes changelog archive archivo "
     "historico old deprecated pr screenshots pr-screenshots assets images "
     "img media video").split()
)
_DOC_EXTS_UPDATE = (".md", ".mdx")


def _doc_indexable(path: str) -> bool:
    """False si es documentacion que la politica descarta. Solo aplica a docs:
    un fichero de codigo dentro de `plans/` se indexa igual."""
    if not path.lower().endswith(_DOC_EXTS_UPDATE):
        return True
    return not any(part in _DOC_SUBDIR_SKIP for part in path.split(os.sep))


def prune_walk_dirs(dirs: list[str]) -> list[str]:
    """Poda in-place la lista `dirs` de un `os.walk` para no DESCENDER en
    terceros ni en artefactos. Se usa como `dirs[:] = prune_walk_dirs(dirs)`.

    No es redundante con `should_ignore`: ese filtra rutas ya encontradas,
    esto evita recorrerlas. Y es la razon de que el venv entrara al indice —
    los dos `os.walk` del AUTO-PATCH llevaban su PROPIA lista corta
    (`node_modules, dist, vendor, var, storage, .git`), distinta entre si y
    sin venv, asi que el detector bajaba a `site-packages`, encontraba 133.000
    ficheros .py, los declaraba "sin indexar" y los indexaba. Una sola fuente
    de verdad para las dos, para que no vuelvan a divergir.
    """
    extra = ('var', 'storage', '.git')
    vendidas = _dependencias_vendidas()
    return [d for d in dirs
            if d not in VENDORED_DIRS
            and d not in vendidas
            and d not in extra
            and not _VENV_DIR_RE.match(d)
            and not should_ignore(f"{d}/x.ts")]


# NOVUS_MASTER_IA_IGNORE es la lista con la que `mix` construye el pack: la
# fuente de verdad de que NO entra al RAG. `should_ignore` tenia su propia
# lista corta, asi que el AUTO-PATCH —que recorre el disco, no el pack— veia
# esos ficheros "sin indexar" y los metia de vuelta, tratando una exclusion
# deliberada como si fuera un hueco que reparar. En un monorepo grande eso resucitaba
# ui/storybook (544 ficheros), los *.stories.* (346), los __tests__ (165) y
# los generados, que son justo los que reventaron el limite de embeddings.
# La misma lista que usa el pack (novus_pack.ignore_list: defaults del repo + capas de
# usuario, workspace y proyecto). Antes solo se leía de NOVUS_MASTER_IA_IGNORE y, sin esa variable,
# el incremental y el auto-parche indexaban lo que el sync completo excluía.
import novus_pack as _pack

_MASTER_IGNORE = tuple(_pack.ignore_list(os.getcwd()))


def should_ignore(path):
    for _pat in _MASTER_IGNORE:
        if fnmatch.fnmatch(path, _pat) or fnmatch.fnmatch(path, _pat.lstrip("*/")):
            return True
        # `**/x/**` tambien debe casar con `x/...` en la raiz del proyecto.
        if _pat.startswith("**/") and fnmatch.fnmatch(path, _pat[3:]):
            return True
    patterns = ["**/vendor/**", "**/node_modules/**", "**/dist/**", "**/var/**", "**/storage/**",
                "**/build/**", "**/coverage/**", "**/.next/**", "**/.nuxt/**", "**/out/**"]
    files = [".env", ".env.template", ".env.example", ".env.local",
             "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
             "graph.json", "repomix-output.xml",
             ".gitignore", ".dockerignore", ".prettierrc", ".prettierignore",
             ".eslintignore", ".editorconfig", ".clinerules", ".roocoderules",
             "CHANGELOG.md", "CONTRIBUTING.md", "LICENSE", "LICENSE.md",
             "setupTests.ts", "setupTests.js"]
    # Extensiones de archivos de test (cubrimos .ts/.tsx/.js/.jsx)
    ignored_exts = [".spec.ts", ".test.ts", ".spec.tsx", ".test.tsx",
                    ".spec.js", ".test.js", ".spec.jsx", ".test.jsx",
                    ".snap",  # Jest snapshots
                    ".d.ts",  # TypeScript declaration files (auto-generadas, no aportan)
                    ".log", ".lock", ".tsbuildinfo"]
    ignored_filenames = ["jest.config.ts", "jest.config.js", "jest-e2e.json",
                         "jest.setup.ts", "jest.setup.js",
                         "vitest.config.ts", "vitest.config.js",
                         "tsconfig.json", "tsconfig.build.json", "tsconfig.spec.json",
                         "eslint.config.js", "eslint.config.ts", ".eslintrc.js", ".eslintrc.json",
                         "babel.config.js", "babel.config.json",
                         "postcss.config.js", "tailwind.config.ts", "tailwind.config.js",
                         "vite.config.ts", "vite.config.js", "next.config.js", "next.config.mjs",
                         "react-router.config.ts", "remix.config.js",
                         "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
                         "Makefile"]
    # Directorios cuyo contenido NUNCA aporta al RAG: tests, snapshots, build artifacts,
    # config dirs del IDE/CI, assets estáticos, output del propio indexador.
    ignored_dirs = {
        # Tests (variantes vistas en proyectos reales)
        "test", "tests", "__test__", "__tests__", "__snapshots__",
        "e2e", "spec", "specs", "cypress", "playwright",
        # Build/dist
        "dist", "build", ".next", ".nuxt", "out", "coverage", ".turbo",
        # IDE/CI/config dirs
        ".vscode", ".idea", ".github", ".gitlab", ".husky", ".circleci",
        # Assets estáticos sin lógica
        # `assets` NO: en Symfony Encore (un monolito Symfony) `assets/js` es el front entero
        # (781 componentes Vue). Las imágenes y fuentes no son código y no se indexan igual.
        "public", "static", "images", "img", "fonts",
        # Generados por herramientas
        ".flowbite-react", "graphify-out", ".storybook-out", ".cache",
        # Runtime artifacts (no son código)
        "logs", "log", "tmp", "temp",
        # Fixtures (no lógica de negocio)
        "fixtures", "mocks", "__mocks__",
    }
    # El pack manda (doctrina del detector de huecos): si una capa QUITO un patron
    # del ignore (`[pack] ignore_remove` en .novus-rag.toml), el indexador no puede
    # re-ignorar ese dir por su cuenta — el `static/` de una SPA hecha a mano es
    # codigo fuente, no assets empaquetados.
    ignored_dirs -= _pack.get_removed_ignores(os.getcwd())
    if any(fnmatch.fnmatch(path, p) for p in patterns): return True
    parts = path.replace("\\", "/").split("/")
    if any(part in ignored_dirs for part in parts): return True
    # Terceros/artefactos: por segmento de DIRECTORIO completo (`parts[:-1]`, el
    # último es el fichero), para que `src/vendored_parser.py` o
    # `src/venv_helpers.py` —código nuestro— no queden fuera del índice.
    if any(part in VENDORED_DIRS or _VENV_DIR_RE.match(part) for part in parts[:-1]): return True
    # Solo el primer segmento: lo que el manifiesto nombra esta en la raiz.
    if parts and parts[0] in _dependencias_vendidas(): return True
    # Cualquier dotdir excepto el cwd actual: .husky, .github, .vscode, .flowbite-react,
    # .storybook, etc. — son siempre ruido para RAG de código de negocio.
    if any(part.startswith('.') and part not in ('.', '..') for part in parts): return True
    if os.path.basename(path) in files: return True
    if os.path.basename(path) in ignored_filenames: return True
    return bool(any(path.endswith(ext) for ext in ignored_exts))

def is_swagger_decorator(path):
    """Archivos swagger/decorator: indexar chunks pero saltar Intent LLM."""
    return (
        '/swagger/' in path or path.endswith(('.decorator.ts', '.decorator.js'))
    )

# NOTA: get_structural_chunks fue reemplazado por extract_all_chunks (single-walk AST).

# =============================================================================
# PILLAR 5: CONVENTIONS CHUNK — patrones del proyecto consolidados
# =============================================================================
# V11.9.77 — reloj por fase. "Tarda 5 minutos" no es accionable: hay seis
# fases y cada una se arregla distinto. Sin el reparto, cualquier optimizacion
# es una apuesta — y ya se gasto una ronda cambiando el modelo de sintesis,
# que resulto ser el 5% del total.
_FASES: list[tuple[str, float]] = []


class _Fase:
    """Cronometra un tramo del indexado y lo apunta para el resumen final."""

    def __init__(self, nombre: str):
        self.nombre = nombre

    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *_):
        _FASES.append((self.nombre, time.perf_counter() - self.t0))
        return False


# Fases cuyo fallo NO puede costar la corrida, y por que: los registros se
# insertan en LanceDB al FINAL, asi que una excepcion en un pilar opcional
# tira los 58 ficheros ya procesados, el grafo ya resumido y todo el gasto
# en LLM que eso costo. Medido: un `429 google/gemini-2.5-flash-lite is
# temporarily rate-limited upstream` en conventions aborto una `novus-rag sync`
# entera de un proyecto React de prueba con el trabajo hecho. El codigo y el grafo son el nucleo;
# conventions y reglas de negocio son extras, y el RAG ya sabe decir que no
# estan (`analyze_feature` avisa cuando falta el chunk `conventions`).
_PILARES_FALLIDOS: list[tuple[str, str]] = []


class _FaseOpcional(_Fase):
    """Como `_Fase`, pero se traga la excepcion y la DECLARA.

    Tragarse un error en silencio es el pecado contrario y seria peor: el
    resumen final dice que pilares no entraron y por que, para que nadie
    confunda "este proyecto no tiene conventions" con "el proveedor dio 429".
    """

    def __exit__(self, _tipo, _exc, _tb):
        super().__exit__()
        if _exc is None:
            return False
        _motivo = f"{type(_exc).__name__}: {str(_exc)[:160]}"
        _PILARES_FALLIDOS.append((self.nombre, _motivo))
        print(f"⚠️  [{self.nombre}] NOT indexed — {_motivo}")
        print("    The rest of the indexing continues: the code and the graph "
              "are already processed and are inserted anyway.")
        return True


def _fields_de_interfaz(texto: str) -> list[str]:
    """Campos de nivel superior de una interfaz, con el tipo ENTERO.

    V11.9.85 — antes era una regex por linea
    (`^\\s{2,}([\\w?]+)\\s*:\\s*([^;\\n]+)`), y un tipo que ocupa varias lineas
    la desmonta: en

        tags: Array<{
          name: string;
          updatedAt: string;
        }>;

    capturaba `tags: Array<{` y luego metia `name`, `createdAt` y `updatedAt`
    como campos sueltos de la interfaz, perdiendo el `}>` y el resto. La firma
    publicada quedaba mal formada y mentia sobre la forma del tipo.

    Se lee el cuerpo contando profundidad de `{}`, `<>`, `()` y `[]`, y se
    corta solo en los separadores de NIVEL 0.
    """
    # V11.9.114 — LOS COMENTARIOS NO SON CAMPOS. Un `/** ... */` de varias
    # lineas se partia en cada `\n`, y cada trozo con `:` entraba como campo:
    # `Deporte { tabla: string; select: string; * vive aquí: la manda el
    # store ...; ligaCol?: string }` (un proyecto Python, api/jornada.ts). Fuera antes de
    # contar nada; el `//` solo si no va tras `:` o comilla (`http://`).
    texto = re.sub(r"/\*[\s\S]*?\*/", " ", texto)
    texto = re.sub(r"(?<![:'\"`])//[^\n]*", " ", texto)
    _i = texto.find("{")
    if _i == -1:
        return []
    # V11.9.90 — EL `>` NO SIEMPRE CIERRA UN GENERICO. Contarlo como cierre
    # sin mirar si hay un `<` abierto rompia en el `=>` de una función:
    #
    #     onCreated: (note: Note) => void;
    #
    # el `(` sube a 1, el `)` baja a 0, y el `>` del `=>` —con profundidad
    # 0— se tomaba por la llave que cierra la interfaz. El cuerpo se cortaba
    # ahí y la firma se publicaba como `onCreated: (note: Note) = }`: no es
    # una firma incompleta, es TypeScript que no compila, y el agente que la
    # copia escribe un componente roto. Mismo patrón que el `[` de `Tag[]`
    # (V11.9.84), otro carácter: los genéricos se cuentan aparte, un `>`
    # cierra solo si hay un `<` esperándolo, y el de una flecha nunca.
    def _recorrer(_txt: str):
        """(caracter, profundidad_total) respetando flechas y comparaciones."""
        _prof, _gen, _prev = 0, 0, ""
        for _c in _txt:
            if _c in "{([":
                _prof += 1
            elif _c == "<":
                _gen += 1
            elif _c in ")]}":
                _prof -= 1
            # `=>` es una flecha; `>` sin `<` pendiente es comparación.
            elif _c == ">" and _prev != "=" and _gen > 0:
                _gen -= 1
            yield _c, _prof + _gen, _prof
            _prev = _c

    cuerpo = []
    for _c, _total, _prof_llaves in _recorrer(texto[_i + 1:]):
        if _c == "}" and _prof_llaves < 0:   # la llave que cierra la interfaz
            break
        cuerpo.append(_c)
    campos, actual = [], []
    for _c, prof, _ in _recorrer("".join(cuerpo)):
        if prof == 0 and _c in ";\n":
            _t = " ".join("".join(actual).split())
            if _t and ":" in _t:
                campos.append(_t)
            actual = []
            continue
        actual.append(_c)
    _t = " ".join("".join(actual).split())
    if _t and ":" in _t:
        campos.append(_t)
    return campos


def _ficheros_del_disco(limite: int = 400) -> list[tuple[str, str]]:
    """[(ruta, contenido)] del codigo del cwd, como respaldo del pack."""
    salida: list[tuple[str, str]] = []
    _EXTS = (".ts", ".tsx", ".js", ".jsx", ".py", ".php")
    for _dp, _dn, _fn in os.walk("."):
        _dn[:] = prune_walk_dirs(_dn)
        for _f in _fn:
            if not _f.endswith(_EXTS):
                continue
            _p = os.path.relpath(os.path.join(_dp, _f), ".")
            if should_ignore(_p):
                continue
            try:
                with open(_p, "r", encoding="utf-8", errors="ignore") as _fh:
                    salida.append((_p, _fh.read()))
            except OSError:
                continue
            if len(salida) >= limite:
                return salida
    return salida


# P10-C — los tests se excluyen del pack (`should_ignore`), así que el catálogo
# decía "sin tests" aunque el proyecto tuviera Jest y e2e specs. La evidencia se
# toma de los tests HERMANOS de los ficheros indexados y se escribe en el chunk,
# sin depender de que un modelo de síntesis recuerde el campo.
_TEST_FRAMEWORKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Jest", re.compile(r"\bjest\b|@jest/globals|jest-e2e", re.IGNORECASE)),
    ("Vitest", re.compile(r"\bvitest\b", re.IGNORECASE)),
    ("pytest", re.compile(r"\bpytest\b", re.IGNORECASE)),
    ("PHPUnit", re.compile(r"\bphpunit\b", re.IGNORECASE)),
)
_TEST_INTEGRATION_RE = re.compile(
    r"e2e|integration|integraci[óo]n|supertest", re.IGNORECASE)
_TEST_EVIDENCE_LIMIT = 3
_TEST_SCAN_LIMIT = 80
_TEST_READ_LIMIT = 20_000


def _convenciones_de_tests(file_matches, limite: int = _TEST_EVIDENCE_LIMIT):
    """Devuelve (línea TESTS, muestras) de tests hermanos de ficheros indexados.

    `muestras` tiene la forma (ruta, contenido) para entrar en el sampler del
    prompt. Todo acotado: a lo sumo `limite` evidencias y lecturas parciales.
    """
    evidencia: list[tuple[str, str]] = []
    vistos: set[str] = set()
    frameworks: set[str] = set()
    integracion = False
    for src, _contenido in file_matches[:_TEST_SCAN_LIMIT]:
        for tp in _tests_hermanos(src):
            if len(evidencia) >= limite:
                break
            if tp in vistos:
                continue
            try:
                with open(tp, encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read(_TEST_READ_LIMIT)
            except OSError:
                continue
            vistos.add(tp)
            evidencia.append((tp, txt))
            for nombre, patron in _TEST_FRAMEWORKS:
                if patron.search(txt):
                    frameworks.add(nombre)
            if _TEST_INTEGRATION_RE.search(tp + " " + txt):
                integracion = True
        if len(evidencia) >= limite:
            break
    if not evidencia:
        return "", []
    partes = sorted(frameworks) or ["tests sin framework declarado"]
    if integracion:
        partes.append("pruebas de integración")
    rutas = ", ".join(p for p, _ in evidencia)
    linea = ("TESTS: " + ", ".join(partes)
             + " — evidencia en ficheros indexados: " + rutas)
    return linea, evidencia


def _poner_linea_tests(texto: str, linea: str) -> str:
    """Sustituye el campo TESTS del modelo por la evidencia verificada."""
    fuera, reemplazada = [], False
    for _linea in texto.split("\n"):
        if re.match(r"^TESTS:", _linea):
            if not reemplazada:
                fuera.append(linea)
                reemplazada = True
            continue
        fuera.append(_linea)
    if not reemplazada:
        fuera.append(linea)
    return "\n".join(fuera)


_ES_PALABRAS = {
    "monto", "cantidad", "importe", "fecha", "hora", "nombre", "apellido",
    "usuario", "contrasena", "clave", "correo", "pedido", "factura",
    "cliente", "empresa", "empleado", "sueldo", "precio", "descuento",
    "cuenta", "saldo", "pago", "cobro", "ingreso", "egreso", "deuda",
    "busqueda", "consulta", "registro", "informe", "resumen", "detalle",
    "listado", "archivo", "carpeta", "pantalla", "boton", "campo",
    "crear", "obtener", "save", "borrar", "eliminar", "buscar",
    "enviar", "listar", "actualizar", "calcular", "validar", "mostrar",
    "ocultar", "limpiar", "cargar", "abrir", "cerrar", "agregar",
    "quitar", "contar", "ordenar", "filtrar", "traer", "devolver",
    # V11.9.102 — LAS 60 DE ARRIBA ERAN VOCABULARIO DE NEGOCIO, Y EL CODIGO
    # DE INFRAESTRUCTURA NO HABLA DE FACTURAS. Medido en NOVUS-STACK: el
    # chunk decia `IDIOMA_FUNCIONES: inglés — _huella_build, _mcp_log` —
    # corregido POR ESTE codigo desde `español`, citando `huella`, que es
    # castellano. El corrector que existe para que un campo no contradiga a
    # sus ejemplos acabo firmando uno que los contradice.
    # Criterio para entrar aqui: palabra castellana sin homografo ingles.
    "huella", "rama", "sello", "sellar", "resellar", "purgar", "corrida",
    "firma", "diferencia", "reindexar",
    "empezar", "salida", "entrada", "prueba", "intento", "motivo",
    "cuerpo", "cabeza", "texto", "idioma", "veredicto", "plantilla",
    "relleno", "ejemplo", "aviso", "hueco", "rechazo", "frescura",
    "tope", "recorte", "ronda", "fallo", "ficheros", "fichero",
    "vacio", "lleno", "ancho", "largo", "corto", "nivel", "paso",
    "rutas", "ruta", "tabla", "linea", "palabra", "numero", "cadena",
    # V11.9.199 — vocabulario de audio/música que cita SonarAutomation y no
    # estaba: `fuentes`/`propias` no se reconocían y el veredicto castellano
    # se pisaba a inglés sin ninguna prueba.
    "fuente", "propio", "propia", "lista", "pista", "cancion", "genero",
    "artista", "tema", "sonido", "mezcla", "portada", "historial",
    "rendimiento", "nicho", "banda", "nota", "tono", "volumen",
}
# Sufijos que no existen en ingles. `-ado`/`-ido` quedan fuera a proposito:
# chocan con `upload`, `valid`, `grid`.
_ES_SUFIJOS = ("cion", "sion", "dad", "tad", "eza", "miento", "aje",
               "anza", "ncia")

def _tiene_marca_castellana(ident: str) -> bool:
    """¿Este identificador tiene alguna marca real de castellano?"""
    if any(c in ident for c in "ñÑáéíóúÁÉÍÓÚ"):
        return True
    # camelCase / snake_case / kebab-case → piezas sueltas, sin tildes.
    piezas = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2",
                                          ident).lower())
    for t in piezas:
        if t in _ES_PALABRAS:
            return True
        # Plural: la lista guarda singulares. `_fields_rellenos` se
        # escapaba por eso, teniendo `campo` y `relleno` dentro. Vale para
        # castellano y para ingles por igual, asi que no abre la puerta a
        # falsos positivos que el singular no abriera ya.
        if t.endswith("s") and t[:-1] in _ES_PALABRAS:
            return True
        if len(t) >= 6 and t.endswith(_ES_SUFIJOS):
            return True
    return False

# Palabras que sí son inglesas por sí solas. El corrector de abajo solo pisa
# un veredicto "español" cuando TODOS los ejemplos son ingleses: que no se
# reconozca una palabra castellana no prueba que sea inglesa. Medido en
# SonarAutomation: `IDIOMA_VARIABLES: español — fuentes, propias,
# estimatedDurationMs` se corregía a "inglés", y el código es castellano.
_EN_PALABRAS = {
    "the", "and", "with", "from", "for", "get", "set", "load", "save",
    "update", "create", "delete", "find", "list", "user", "users", "file",
    "files", "data", "value", "values", "name", "names", "id", "ids",
    "count", "total", "config", "request", "response", "error", "message",
    "status", "date", "time", "duration", "estimated", "item", "items",
    "note", "notes", "page", "pages", "price", "product", "order", "orders",
    "payment", "payments", "account", "accounts", "track", "tracks",
    "playlist", "playlists", "audio", "image", "result", "results", "type",
    "types", "size", "path", "paths", "index", "store", "state", "event",
    "events", "start", "end", "open", "close", "read", "write", "new",
    "next", "prev", "main", "core", "util", "utils", "helper", "service",
    "services", "model", "models", "view", "views", "client", "server",
    "api", "url", "key", "token", "hash", "cache", "queue", "task", "tasks",
    "job", "jobs", "log", "logs", "info", "debug", "success", "failure",
    "null", "none", "true", "false",
}


def _tiene_marca_inglesa(ident: str) -> bool:
    """¿Este identificador tiene alguna palabra que solo sea inglesa?"""
    piezas = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2",
                                          ident or "").lower())
    return any(t in _EN_PALABRAS for t in piezas)


def _coherencia_idioma(txt: str) -> str:
    """Un campo IDIOMA_* no puede decir castellano y citar solo inglés."""
    fuera, corregidos = [], []
    for _l in txt.split("\n"):
        _m = re.match(r"^(IDIOMA_[A-Z_]*):(.*)$", _l)
        if not _m:
            fuera.append(_l)
            continue
        cabeza, cuerpo = _m.group(1), _m.group(2)
        if not re.search(r"\b(español|castellano|mixto)\b", cuerpo, re.IGNORECASE):
            fuera.append(_l)
            continue
        ejemplos = [e.strip("`") for e in re.findall(r"`[^`]+`", cuerpo)]
        # Sin ejemplos no hay nada que cotejar: se respeta el veredicto.
        # Solo se pisa el veredicto con evidencia positiva de inglés en
        # TODOS los ejemplos; que falte una palabra castellana de la
        # lista no convierte el identificador en inglés.
        if (ejemplos and not any(_tiene_marca_castellana(e) for e in ejemplos)
                and all(_tiene_marca_inglesa(e) for e in ejemplos)):
            cuerpo = re.sub(r"\b(español|castellano|mixto)\b", "inglés",
                            cuerpo, count=1, flags=re.IGNORECASE)
            # V11.9.102 — EL AVISO IBA SOLO A CONSOLA, Y EL CHUNK SE LEE
            # MESES DESPUES. Quien lo lea tiene derecho a saber que este
            # veredicto no lo dijo el modelo: lo impuso el codigo, y con
            # que base. Si la base es pobre —el detector no conoce la
            # palabra— el lector lo ve en vez de creerse un `inglés` seco.
            cuerpo += (" [veredicto impuesto en código: ningún ejemplo "
                       "citado tiene marca de castellano]")
            corregidos.append(cabeza)
        fuera.append(cabeza + ":" + cuerpo)
    if corregidos:
        print(f"    🔧 [Conventions] language verdict corrected to "
              f"'English' (examples without a single Spanish marker): "
              f"{', '.join(corregidos)}")
    return "\n".join(fuera)


async def index_conventions(project_name, branch, table, file_matches, stack="generic",
                            records_sink: list | None = None):
    """Genera un único vector CONVENTIONS por proyecto con los patrones observados.

    Si records_sink es no-None, agrega el record allí en vez de hacer table.add().
    """
    # Respaldo de disco. `file_matches` viene del pack de repomix, y si el pack
    # no esta o salio vacio esto se rendia en silencio — una de las dos formas
    # en que un proyecto se quedaba sin conventions para siempre. El fichero
    # esta en el disco de todas formas: no hay motivo para no mirarlo. Ademas
    # hace que `--conventions-only` repare sin depender de un `mix` previo.
    if not file_matches:
        print("    ⚠️ [Conventions] the repomix pack was empty — "
              "reading from disk.")
        file_matches = _ficheros_del_disco()
        print(f"    📂 [Conventions] {len(file_matches)} files from disk.")

    # Extensiones representativas según el stack
    stack_exts = STACK_CONVENTIONS_FILES.get(stack, STACK_CONVENTIONS_FILES["generic"])
    candidates = [
        (p, c) for p, c in file_matches
        if any(p.endswith(ext) for ext in stack_exts)
        and not should_ignore(p)
    ]

    # Sampler estratificado: garantiza diversidad de capas para que el LLM
    # pueda juzgar ARQUITECTURA_CAPAS, MANEJO_ERRORES, INYECCION, INTERFACES,
    # SHARED. Si solo entran controllers y DTOs, el prompt devuelve "No se
    # puede determinar" en 5 de los 13 campos.
    # Buckets por sufijo (priorizando los que tienen lógica real).
    # V11.9.77 — EL MUESTREADOR CONOCE EL STACK. Los buckets eran los de
    # NestJS (`.service.`, `.repository.`, `.controller.`), asi que en un
    # proyecto React TODO caia en `other`, cuya cuota es 0, y el relleno
    # greedy se llevaba lo primero del recorrido. Medido en un proyecto React de prueba (stack
    # react, 54 ficheros): la muestra salio entera del servidor y las
    # conventions generadas decian "No hay componentes de UI en los archivos
    # proporcionados", "No se observa manejo de estado", "No se observa
    # fetching" — en un proyecto React. Cuatro de trece campos vacios por
    # muestrear mal, no por falta de codigo. Y es justo lo que el agente
    # necesita para no inventarse el naming de un componente nuevo.
    _ES_FRONT = stack in ("react", "nextjs", "angular")
    if _ES_FRONT:
        buckets = {"component": [], "hook": [], "api": [], "page": [],
                   "util": [], "type": [], "server": [], "other": []}
        for p, c in candidates:
            low = p.lower()
            base = os.path.basename(low)
            if "/components/" in low or ".component." in low:
                buckets["component"].append((p, c))
            elif "/hooks/" in low or base.startswith("use"):
                buckets["hook"].append((p, c))
            elif "/api/" in low or ".api." in low or "/services/" in low:
                buckets["api"].append((p, c))
            elif ("/pages/" in low or "/app/" in low or "/views/" in low
                    or base in ("app.tsx", "app.jsx", "main.tsx")):
                buckets["page"].append((p, c))
            elif "/utils/" in low or "/lib/" in low or "/helpers/" in low:
                buckets["util"].append((p, c))
            elif "/types/" in low or ".types." in low or "/shared/" in low:
                buckets["type"].append((p, c))
            elif ("/server/" in low or ".routes." in low or ".repo." in low
                    or ".controller." in low):
                buckets["server"].append((p, c))
            else:
                buckets["other"].append((p, c))
        # Un fullstack como un proyecto React de prueba necesita las DOS caras: sin `server` las
        # conventions del repo y de las rutas se pierden.
        quota = {"component": 3, "hook": 1, "api": 1, "page": 1,
                 "util": 1, "type": 1, "server": 2, "other": 0}
    else:
        buckets = {
            "service": [], "repository": [], "controller": [],
            "module": [], "dto": [], "interface": [], "other": [],
        }
        for p, c in candidates:
            low = p.lower()
            if ".service." in low:
                buckets["service"].append((p, c))
            elif ".repository." in low or ".repo." in low:
                buckets["repository"].append((p, c))
            elif ".controller." in low:
                buckets["controller"].append((p, c))
            elif ".module." in low:
                buckets["module"].append((p, c))
            elif ".dto." in low:
                buckets["dto"].append((p, c))
            elif ".interface." in low or ".types." in low or ".enum." in low:
                buckets["interface"].append((p, c))
            else:
                buckets["other"].append((p, c))
        # Cuota objetivo (suma = 10). Si un bucket está vacío, su cuota se
        # redistribuye via segundo pase greedy al final.
        quota = {"service": 3, "repository": 2, "controller": 2,
                 "module": 1, "dto": 1, "interface": 1, "other": 0}
    sample_files: list = []
    for name, q in quota.items():
        sample_files.extend(buckets[name][:q])

    # Rellenar hasta 10 con lo que sobre (greedy en orden de prioridad)
    if len(sample_files) < 10:
        seen = {p for p, _ in sample_files}
        for name in list(quota) + ["other"]:
            for p, c in buckets[name]:
                if len(sample_files) >= 10:
                    break
                if p not in seen:
                    sample_files.append((p, c))
                    seen.add(p)
            if len(sample_files) >= 10:
                break

    # Fallback: si no hay archivos con las extensiones del stack, tomar cualquier archivo
    if not sample_files:
        sample_files = [(p, c) for p, c in file_matches if not should_ignore(p)][:10]

    if not sample_files:
        # V11.9.77 — esto era un `return` MUDO. El indexado terminaba con
        # exito aparente y el proyecto se quedaba sin conventions para
        # siempre, sin una sola linea que lo dijera: `un proyecto React de prueba` tenia 0 chunks
        # `conventions` cuando el resto de proyectos tienen 1-4, y solo se
        # descubrio preguntandole al indice a mano. Un hueco que no se anuncia
        # no se arregla nunca.
        print(f"    ❌ [Conventions] NOT GENERATED: not a single file "
              f"to sample (stack={stack}, extensions="
              f"{STACK_CONVENTIONS_FILES.get(stack, [])}, "
              f"files in the pack={len(file_matches)}).")
        print("       The project has NO indexed conventions and the RAG "
              "will say so in every answer. Check the repomix pack.")
        _CONVENTIONS_FALLO.append("sin ficheros muestreables")
        return

    # P10-C — los specs no están en el pack, así que se buscan entre los tests
    # hermanos de los ficheros indexados. Reservan hueco dentro del tope de 10.
    _tests_linea, _tests_muestras = _convenciones_de_tests(file_matches)
    _n_tests = min(len(_tests_muestras), 2)
    _muestra = sample_files[:10 - _n_tests] + _tests_muestras[:_n_tests]

    # 3500 chars/archivo (no 2000): el cuerpo de los métodos donde se arman las
    # queries suele estar más abajo del constructor/imports. Sin ese cuerpo el
    # LLM no puede juzgar ARQUITECTURA_CAPAS (¿queries en service o repository?).
    sample_text = "\n\n---\n\n".join(
        f"// {p}\n{c[:3500]}" for p, c in _muestra
    )

    # V11.9.77 — REGLA DE BREVEDAD. El prompt pide "con ejemplo" en singular
    # pero no limita cuantos, y con codigo de UI el modelo ENUMERA: medido
    # sobre un proyecto React de prueba (react, 54 ficheros) devolvio 8.779 chars de los que todo
    # era `IDIOMA_VARIABLES` con ~100 identificadores, cortado a mitad de
    # nombre, y los otros DOCE campos no llegaron a escribirse. Un chunk de
    # conventions con un solo campo no sirve para nada, y ademas parece
    # valido: tiene su cabecera y su formato.
    _BREVEDAD = (
        "\n\nREGLAS DE SALIDA (obligatorias):\n"
        "- UNA sola linea por campo.\n"
        "- MAXIMO 3 ejemplos por campo. Nunca enumeres mas de 3 identificadores.\n"
        # V11.9.97 — EL RECUENTO ES UN DATO, no un adorno. El tope de 3 lo
        # imponia `_recortar`, que al cortar dejaba "… (+58 más)" — y eso le
        # dice al lector si el patron es general o anecdotico. Cuando el
        # modelo empezo a obedecer el tope por si mismo, dejo de haber nada
        # que cortar y el recuento desaparecio sin que nadie lo declarase:
        # un recorte silencioso, justo lo que el invariante prohibe en los
        # demas bloques. Si hay mas, que lo diga el.
        "- Si hay MAS de 3, lista 3 y cierra el campo con ' … (+N más)', "
        "donde N es cuantos mas hay (aproximado si no puedes contarlos). "
        "Sin ese recuento no se sabe si el patron es general o una anecdota.\n"
        # V11.9.90 — un 'No se puede determinar' a secas junta dos cosas que
        # no son la misma: "el proyecto no usa esto" y "no esta en los
        # ficheros que te he dado". El agente que lee `RUTAS: No se puede
        # determinar` en un proyecto que SI tiene router (un proyecto React de prueba tiene
        # notes.routes.ts) concluye lo primero. La version de dos builds
        # atras decia 'sin router — No se observa configuracion de rutas', y
        # eso si es utilizable: dice que se busco y que no aparecio.
        "- Responde TODOS los campos del formato. Si un campo no se puede "
        "determinar, escribe 'No se puede determinar — <por qué>' con el "
        "motivo en 6 palabras ('no hay router en los ficheros muestreados', "
        "'ningún formulario en la muestra'). Nunca 'No se puede determinar' "
        "a secas: no distingue 'el proyecto no lo usa' de 'no está en la "
        "muestra'.\n"
        "- Si te quedas sin espacio, prioriza COMPLETAR todos los campos por "
        "encima de dar mas ejemplos."
    )
    # V11.9.99 — EL CAMPO IDIOMA_* CONTABA LOS TEXTOS DE INTERFAZ. Medido a
    # mano sobre un proyecto react: 13.110 identificadores analizados, CERO en
    # castellano, comentarios en ingles — y el chunk decia
    # `IDIOMA_VARIABLES: mixto`. Peor: sus tres ejemplos (`colorClasses`,
    # `selectedColor`, `onChange`) son los tres ingleses, o sea que el campo
    # contradecia su propio veredicto y el agente se lo creia igual.
    # Dos causas, las dos aqui:
    #   1. el modelo leia el texto de usuario (JSX, toasts, title/message)
    #      como si fuese nombre de identificador. Solo DOS de los catorce
    #      prompts de stack (nestjs y laravel) avisaban de eso; los de react,
    #      next, remix y los demas decian "con ejemplo" a secas.
    #   2. los cognados. Un primer detector propio marco 696 casos; eran
    #      `error`, `color`, `modal`, `total` — se escriben igual en los dos
    #      idiomas. Sin ellos quedaban 82, todos JSX.
    # Va en el prompt COMUN, no en cada stack, porque el fallo era justamente
    # que la mitad de los stacks no lo llevaba.
    _IDIOMA = (
        "\n\nQUÉ CUENTA COMO IDIOMA (campos IDIOMA_*), obligatorio:\n"
        "- CUENTA el NOMBRE de los identificadores (variables, funciones, "
        "métodos, clases, props, hooks), los nombres de fichero y los "
        "comentarios del código. Nada más.\n"
        "- NO CUENTA el texto dirigido al usuario: literales de JSX/plantilla, "
        "toasts, mensajes de error mostrados, `title`/`message`/`label`/"
        "`placeholder`, textos de i18n. Un proyecto con identificadores "
        "ingleses y botones en castellano es IDIOMA_VARIABLES: inglés, no "
        "mixto. Ej: `<button>Limpiar filtro</button>` no hace mixto a nada; "
        "`description: 'Monto en pesos'` → 'description' es INGLÉS.\n"
        "- NO CUENTAN COMO CASTELLANO los cognados: `error`, `color`, `total`, "
        "`modal`, `data`, `final`, `normal`, `global`, `visible`, `items` y "
        "similares se escriben igual en ambos idiomas. Si tus ejemplos son "
        "cognados, el campo es inglés.\n"
        "- COHERENCIA: los ejemplos tienen que sostener el veredicto, sea "
        "cual sea. Antes de escribir el campo, mira los ejemplos que vas a "
        "citar: si TODOS son ingleses, el veredicto es 'inglés' — no "
        "'mixto' y tampoco 'español'. Solo escribe 'español' si TODOS tus "
        "ejemplos son castellanos, y 'mixto' solo si puedes citar un nombre "
        "realmente castellano (`monto`, `cantidadVisible`, `onLimpiar`) "
        "junto a otro inglés. `NewJob`, `JobQuery`, `toJob` o `insert` son "
        "INGLÉS: un proyecto así es 'inglés', por mucho que su prosa, sus "
        "commits o sus docs estén en castellano.\n"
    )
    _plantilla = STACK_CONVENTIONS_PROMPTS.get(
        stack, STACK_CONVENTIONS_PROMPTS["generic"])
    conventions_prompt = _plantilla + _IDIOMA + _BREVEDAD + _language_indexed("conventions")
    print(f"📐 [Conventions] Extracting the project's patterns ({stack.upper()})...")

    async def _pedir(tope: int, extra: str = "") -> tuple[str, str]:
        # V11.9.94 — REINTENTO ANTE UN 429 DEL POOL COMPARTIDO. Medido en una
        # `novus-rag sync` de un proyecto React de prueba: `google/gemini-2.5-flash-lite is temporarily
        # rate-limited upstream` reventó la indexación ENTERA con los 58
        # ficheros y las 9 comunidades ya procesados —y pagados—, porque los
        # registros se insertan al final. Un limite temporal de un proveedor
        # no puede costar la corrida completa.
        _ult = None
        for _intento, _espera in enumerate((0, 5, 15, 30)):
            if _espera:
                print(f"    ⏳ [Conventions] provider 429; retry "
                      f"{_intento}/3 in {_espera}s…")
                await asyncio.sleep(_espera)
            try:
                _r = await llm.complete(
                    sample_text,
                    system=conventions_prompt + extra,
                    max_tokens=tope,
                    timeout=API_TIMEOUT,
                    openrouter=client,
                    openrouter_model="google/gemini-2.5-flash-lite",
                    openrouter_temperature=0.1,
                )
                return (_r.text.strip(), _r.finish_reason)
            except (AttributeError, TypeError, ValueError, RuntimeError, OSError) as _e:
                _ult = _e
                if "429" not in str(_e) and "rate" not in str(_e).lower():
                    raise
        raise _ult

    # ── V11.9.102 — UN CAMPO CON LA PLANTILLA DENTRO NO ES UN CAMPO ─────────
    # El portón de calidad contaba CABECERAS, no contenido, asi que un modelo
    # que devuelve el formato sin rellenarlo pasaba limpio. Medido en el chunk
    # vivo de NOVUS-STACK, servido por el RAG como catalogo del proyecto:
    #
    #   ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]
    #   MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]
    #   NAMING_CLASES: [PascalCase / snake_case — con ejemplo]
    #   NAMING_ARCHIVOS: [convención observada — con ejemplo]
    #
    # Son las cuatro lineas del prompt, copiadas. Con los dos campos de idioma
    # que si venian rellenos, `_fields()` contaba 6 >= _MIN_CAMPOS: ni
    # reintento, ni cartel de INCOMPLETAS, ni fallo. El agente leia una
    # plantilla creyendo leer el proyecto.
    #
    # Es el mismo invariante otra vez —un campo que
    # contradice a sus propios datos— en su forma mas pura: el valor del campo
    # es la PREGUNTA que se le hizo. Y se detecta sin heuristica, porque la
    # plantilla la tenemos delante: se compara contra ella.
    def _norm_campo(cuerpo: str) -> str:
        return re.sub(r"\s+", " ", cuerpo.strip().strip("[]").strip()).lower()

    _PLANTILLA = {m.group(1): _norm_campo(m.group(2))
                  for m in re.finditer(r"^([A-Z_]{4,}):(.*)$", _plantilla,
                                       re.MULTILINE)}

    def _es_plantilla(cabeza: str, cuerpo: str) -> bool:
        """¿Este campo es el placeholder del prompt en vez de una respuesta?"""
        c = _norm_campo(cuerpo)
        if not c:
            return True
        # Un campo ya marcado NO_DATA tampoco es un campo relleno: si contara,
        # el recuento final diria 6 campos otra vez y el cartel de INCOMPLETAS
        # no saldria nunca. Marcarlo no lo arregla, lo declara.
        if c.startswith("no_data"):
            return True
        if c == _PLANTILLA.get(cabeza):
            return True
        # Red de seguridad para cuando el modelo reordena o abrevia la
        # plantilla: un cuerpo que sigue ofreciendo alternativas y pidiendo
        # un ejemplo no ha elegido nada.
        return bool(re.search(r"(con ejemplo|ejemplo:)\s*$", c)
                    and ("/" in c or "—" not in c))

    def _fields_rellenos(txt: str) -> list[str]:
        """Las cabeceras que de verdad traen un patron observado."""
        out = []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if _m and not _es_plantilla(_m.group(1), _m.group(2)):
                out.append(_m.group(1))
        return out

    def _fields(txt: str) -> int:
        # El porton mide campos UTILES. Contar cabeceras es lo que dejo pasar
        # una plantilla entera como si fuera el catalogo del proyecto.
        return len(_fields_rellenos(txt))

    def _marcar_sin_rellenar(txt: str) -> str:
        """Los campos que quedaron en plantilla se declaran NO_DATA.

        No se borran: que el campo exista y diga que no se pudo extraer es
        informacion; que exista y recite la pregunta es una mentira.
        """
        fuera, mudos = [], []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if _m and _es_plantilla(_m.group(1), _m.group(2)):
                fuera.append(f"{_m.group(1)}: NO_DATA — el extractor no "
                             f"rellenó este campo (no es el patrón del "
                             f"proyecto: era la plantilla de la pregunta)")
                mudos.append(_m.group(1))
                continue
            # El `[` de apertura de la plantilla se cuela en los campos que SI
            # vienen rellenos (`IDIOMA_VARIABLES: [inglés — ...`), sin cerrar.
            if _m and _m.group(2).lstrip().startswith("[") \
                    and "]" not in _m.group(2):
                _l = _m.group(1) + ": " + _m.group(2).lstrip()[1:].lstrip()
            fuera.append(_l)
        if mudos:
            print(f"    ⚠️ [Conventions] {len(mudos)} fields came back with the "
                  f"template unfilled, marked NO_DATA: "
                  f"{', '.join(mudos)}")
        return "\n".join(fuera)

    def _recortar(txt: str, tope: int = 3) -> str:
        """Deja como mucho `tope` ejemplos por campo.

        La regla de brevedad va en el prompt, pero el modelo se la salta: con
        54 ficheros de UI devolvia ~100 identificadores en IDIOMA_VARIABLES.
        Pedirlo no basta — se impone. Ademas de ruido, esa enumeracion se come
        el presupuesto y deja los demas campos sin escribir.
        """
        fuera = []
        for _l in txt.split("\n"):
            _m = re.match(r"^([A-Z_]{4,}):(.*)$", _l)
            if not _m:
                fuera.append(_l)
                continue
            _items = list(re.finditer(r"`[^`]+`", _m.group(2)))
            if len(_items) > tope:
                _corte = _items[tope - 1].end()
                _l = (_m.group(1) + ":" + _m.group(2)[:_corte]
                      + f" … (+{len(_items) - tope} más)")
            fuera.append(_l)
        return "\n".join(fuera)

    # ── V11.9.100 — EL VEREDICTO DE IDIOMA, IMPUESTO ────────────────────────
    # V11.9.99 metio la regla de coherencia en el prompt y arreglo el `mixto`
    # falso, pero solo prohibia `mixto`: nada impedia `español`. Medido sobre
    # un proyecto de prueba ya con V11.9.99 dentro, el chunk decia
    # `IDIOMA_VARIABLES: español — NewJob, JobQuery, JobStats` — los tres
    # ingleses. O sea el MISMO fallo (el campo contradice a sus ejemplos)
    # saliendo por el otro lado. Pedirlo en el prompt ya fallo una vez aqui,
    # asi que esta vez ademas se comprueba: si el veredicto dice castellano y
    # NINGUN ejemplo citado lo sostiene, se corrige a 'inglés'.
    #
    # Conservador a proposito: solo actua contra 'español'/'mixto' (nunca
    # convierte a castellano), y basta UN ejemplo castellano para respetar lo
    # que dijo el modelo. Un proyecto escrito de verdad en castellano cita
    # `monto` o `cantidadVisible` y no lo toca nadie.

    _MIN_CAMPOS = 5
    _texto_c, _motivo = "", ""
    try:
        # V11.9.100 — EL PRIMER INTENTO ARRANCABA CON 2000 Y SE CORTABA.
        # V11.9.98 ya habia medido que la enumeracion no se contiene pidiendola
        # y que el tope no es el recurso escaso (8000 de completion en
        # flash-lite son ~$0.003), pero dejo el primer intento en 2000: en la
        # practica fallaba casi siempre (`finish=length, campos=1`), gastaba
        # una llamada tirada y, cuando el reintento tampoco llegaba, el
        # proyecto se quedaba con 4 campos y el cartel de INCOMPLETAS. Medido
        # en un proyecto de prueba: Pilar 5 se llevaba 33s de los 69 por esa doble
        # llamada. Se arranca con el tope grande; `_recortar` deja 3 ejemplos
        # por campo despues, asi que el indice no engorda.
        _texto_c, _fin_c = await _pedir(8000)
        # Un chunk con un campo no es un chunk corto: es un chunk roto.
        if not _texto_c or _fin_c == "length" or _fields(_texto_c) < _MIN_CAMPOS:
            _motivo = (f"finish={_fin_c}, campos={_fields(_texto_c)}"
                       if _texto_c else "respuesta vacía")
            print(f"    ⚠️ [Conventions] unusable output ({_motivo}) — retrying")
            # V11.9.98 — EL REINTENTO SUBIA EL TOPE UN 50% ANTE UN FALLO DEL
            # 95%. Medido contra gemini-2.5-flash-lite sobre un proyecto de prueba: la
            # REGLA DE BREVEDAD no se obedece — devolvio 10, 35, 17 y 10
            # identificadores en los cuatro primeros campos, con
            # reasoning_tokens=0 (no era el thinking comiendose el espacio:
            # era enumeracion pura). Pedir "se telegrafico" ya fallo una vez;
            # repetirlo con 3000 en vez de 2000 vuelve a quedarse corto si la
            # enumeracion es un poco mas larga, y entonces NO hay tercer
            # intento: el proyecto se queda sin conventions. El tope no es el
            # recurso escaso aqui — 8000 tokens de completion en flash-lite
            # cuestan ~$0.003 — y `_recortar` deja el chunk en 3 ejemplos por
            # campo DESPUES, asi que el presupuesto grande no engorda el
            # indice: solo garantiza que la respuesta llegue hasta el ULTIMO
            # campo antes de cortarse.
            _t2, _fin2 = await _pedir(
                8000,
                "\n\nIMPORTANTE: el intento anterior se quedó sin espacio "
                "enumerando ejemplos. Sé TELEGRÁFICO: 1 ejemplo por campo.")
            if _t2 and _fields(_t2) >= _fields(_texto_c):
                _texto_c, _fin_c = _t2, _fin2
            # V11.9.98 — el motivo del fallo era SIEMPRE el del primer
            # intento: si el reintento devolvia otra cosa (o nada), el
            # ValueError seguia diciendo "finish=length, campos=1" de una
            # llamada que ya no es la que se guardo. Un diagnostico que
            # senala al intento equivocado manda a reparar lo que no esta
            # roto. El motivo describe el texto que SE QUEDO.
            _motivo = (f"finish={_fin_c}, campos={_fields(_texto_c)}"
                       f" (tras reintento)"
                       if _texto_c else "respuesta vacía tras reintento")
        if not _texto_c or _fields(_texto_c) < 2:
            raise ValueError(f"sin campos utilizables ({_motivo or 'vacío'})")
    except (OSError, AttributeError, ValueError, RuntimeError, KeyError,
            IndexError, TypeError) as e:
        print(f"    ❌ [Conventions] FAILED ({type(e).__name__}: {e}).")
        print("       The project has NO indexed conventions. "
              "Repair only that with: index_project.py --conventions-only")
        _CONVENTIONS_FALLO.append(f"{type(e).__name__}: {e}")
        return

    # Antes de `_recortar`: la coherencia se juzga con TODOS los ejemplos
    # que cito el modelo, no con los tres que sobreviven al recorte.
    _texto_c = _coherencia_idioma(_texto_c)
    # Despues de la coherencia (que lee ejemplos) y antes de contar: un campo
    # en plantilla no puede sumar al recuento ni viajar al indice tal cual.
    _texto_c = _marcar_sin_rellenar(_texto_c)
    _texto_c = _recortar(_texto_c)
    if _tests_linea:
        _texto_c = _poner_linea_tests(_texto_c, _tests_linea)
    _n_fields = _fields(_texto_c)
    if _n_fields < _MIN_CAMPOS:
        # Se guarda igual —algo es mejor que nada— pero DICIENDO que esta
        # incompleto, para que la respuesta del RAG no lo presente como el
        # catalogo entero.
        _texto_c += (f"\n\n[CONVENCIONES INCOMPLETAS: solo {_n_fields} campos. "
                     f"El extractor se quedó sin espacio. "
                     f"Rehacer con: index_project.py --conventions-only]")
        print(f"    ⚠️ [Conventions] saved INCOMPLETE ({_n_fields} fields).")

    try:
        conventions_text = (
            f"CONVENTIONS: Patrones del proyecto {project_name}\n{_texto_c}")
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        vector = await get_embedding_async(conventions_text)
        record = CodeIndex(
            vector=vector, text=conventions_text, path="project-conventions",
            project=project_name, branch=branch, type="conventions",
            indexed_at=now_iso, commit_sha=_COMMIT_SHA,
        )
        if records_sink is not None:
            records_sink.append(record)
        else:
            table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                         f"AND type = 'conventions'")
            table.add([record])
        print(f"    ✅ Conventions chunk indexed ({_n_fields} fields).")
    except (OSError, AttributeError, ValueError, RuntimeError, KeyError,
            IndexError, TypeError) as e:
        print(f"    ❌ [Conventions] failed to save ({type(e).__name__}: {e}).")
        _CONVENTIONS_FALLO.append(f"guardado: {type(e).__name__}: {e}")

# --- DETECCIÓN DE STACK ---
def detect_stack() -> str:
    """Detecta el stack tecnológico del proyecto en el cwd."""
    if os.path.exists("artisan") or os.path.exists("composer.json"):
        return "laravel"
    if os.path.exists("nest-cli.json") or os.path.exists("nestjs.json"):
        return "nestjs"
    if os.path.exists("angular.json"):
        return "angular"
    if os.path.exists("next.config.js") or os.path.exists("next.config.ts"):
        return "nextjs"
    if os.path.exists("package.json"):
        try:
            with open("package.json") as f:
                pkg = json.load(f)
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "@nestjs/core" in deps:
                return "nestjs"
            if "next" in deps:
                return "nextjs"
            if "@angular/core" in deps:
                return "angular"
            # P2.20 — Remix y React Router 7 antes del react genérico.
            # Sus conventions son distintas (file-based routing en app/routes/,
            # loader/action server-side, route.server.ts). Sin estas ramas,
            # un proyecto RR7/Remix se indexaba como `react` genérico y las
            # CONVENTIONS no capturaban el routing ni los loaders.
            if any(k.startswith("@remix-run/") for k in deps):
                return "remix"
            if any(k.startswith("@react-router/") for k in deps):
                return "react-router"
            # React puro (CRA/Vite/etc) — DESPUÉS de next/angular/nest/remix/RR7
            # para que esos stacks específicos ganen prioridad. React
            # detecta por dep 'react' sin frameworks superiores.
            if "react" in deps or "react-dom" in deps:
                return "react"
            if "express" in deps or "fastify" in deps:
                return "node"
        except FileNotFoundError:
            pass  # sin package.json: no es stack Node, seguimos probando
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            print(f"⚠️ [stack] package.json ilegible: {exc}", file=sys.stderr)
    if os.path.exists("requirements.txt") or os.path.exists("pyproject.toml"):
        try:
            _manifest = "requirements.txt" if os.path.exists("requirements.txt") else "pyproject.toml"
            with open(_manifest) as _mf:
                content = _mf.read()
            if "django" in content.lower():
                return "django"
            if "fastapi" in content.lower() or "flask" in content.lower():
                return "python"
        except (OSError, ValueError) as exc:
            # el exists() de arriba ya filtro el caso normal: llegar aqui es raro
            print(f"⚠️ [stack] {_manifest} ilegible: {exc}", file=sys.stderr)
        return "python"
    return "generic"

# Stack extractors are now modular: see extractors/<stack>.py.
# Each supported stack bundles its graph prompt, conventions prompt and the
# file extensions that represent it. The dicts below are re-exported from the
# extractors package so existing call sites keep working unchanged.
import extractors as _extractors

STACK_GRAPH_PROMPTS = _extractors.STACK_GRAPH_PROMPTS
STACK_CONVENTIONS_PROMPTS = _extractors.STACK_CONVENTIONS_PROMPTS
STACK_CONVENTIONS_FILES = _extractors.STACK_CONVENTIONS_FILES

STACK_INTENT_PROMPT = (
    "Resume la responsabilidad de este archivo en 2 frases técnicas. "
    "Luego en una línea adicional prefijada con 'PATRON:' describe: "
    "convención de idioma (inglés/español) en nombres de variables y métodos, "
    "dónde viven las interfaces, modelos o DTOs si los hay, "
    "y cómo maneja errores (throw, return null, Result). "
    "Solo lo que puedas confirmar del código — no inventes."
)


def _language_indexed(tipo: str) -> str:
    """Instrucción de idioma para lo que el LLM escribe al indexar (se guarda en el índice).
    Los nombres de campo y las palabras de veredicto se mantienen: el código las interpreta."""
    try:
        import novus_config
        if novus_config.output_language() == "es":
            return ""
    except (ImportError, AttributeError, OSError, ValueError):
        return ""
    if tipo == "conventions":
        return ("\nWrite the descriptions in English. Keep the field names (IDIOMA_VARIABLES, "
                "ARQUITECTURA_CAPAS, ...) and these exact verdict words untranslated: "
                "inglés / español / mixto, CUMPLE, VIOLA, NO_DATA.\n")
    if tipo == "intent":
        return " Write it in English; keep the 'PATRON:' prefix."
    return " Write it in English."

# --- FUNCIÓN PRINCIPAL ---
async def _run_llm_continuation(project_name: str, branch: str, table,
                                stack: str, all_hashes: dict, hash_key: str,
                                project_hashes: dict) -> int:
    """P7 — fase LLM del sync progresivo, REANUDABLE.

    1) Los ficheros indexados sin resumen (hash vacío EN LANCEDB — la BD es la
       fuente de verdad: si el proceso murió a mitad, esto RETOMA donde se
       quedó, no empieza de cero). 2) El grafo (symbols_map sale del AST local,
       gratis; las comunidades del LLM). 3) Las conventions. Cierre: resellado
       de sha, purga de artefactos locales y estado final. `novus-rag update`
       reanuda lo que quede pendiente de una corrida interrumpida."""
    write_index_state(project_name, branch, phase="llm-continuation", pid=os.getpid())
    indexed_now = get_indexed_hashes(table, project_name, branch)
    pending = sorted(p for p, h in indexed_now.items()
                     if h == "" and os.path.isfile(p) and not should_ignore(p))
    total = len(pending)
    if pending:
        print(f"\n🧠 [Continuation] {total} files pending summary — resuming, not restarting.")
        _Progreso.empezar(total)
        sem = asyncio.Semaphore(24)

        async def _uno(f):
            async with sem:
                with open(f, 'r', encoding='utf-8', errors='ignore') as _rf:
                    _contenido = _rf.read()
                await process_file(f, _contenido,
                                   project_name, branch, table, project_hashes, stack)

        try:
            await asyncio.gather(*[_uno(f) for f in pending])
        except LLMCaidoError as exc:
            await embedder.drain()
            _embed_cache.flush()
            quedan = len([p for p, h in get_indexed_hashes(table, project_name, branch).items()
                          if h == "" and os.path.isfile(p)])
            write_index_state(project_name, branch, phase="llm-continuation",
                              pillars={"summaries": {"done": max(total - quedan, 0),
                                                     "total": total, "status": "partial"},
                                       "graph": {"status": "pending"},
                                       "conventions": {"status": "pending"}})
            print(f"⚠️ [Continuation] LLM down ({exc}): {quedan} files stay pending. "
                  "Everything already indexed stays in the index — run `novus-rag update` "
                  "(or this again) to RESUME, not restart.")
            return 2
    else:
        print("\n🧠 [Continuation] No files pending summary.")

    # Grafo — symbols_map desde el AST (local, sin LLM), mismo camino que --graph-only.
    symbols_map: dict[str, tuple[str, int]] = {}
    indexed_now = get_indexed_hashes(table, project_name, branch)
    with _Fase("AST para symbols_map (continuation, sin LLM)"):
        for ruta in indexed_now:
            lang = LANG_MAP.get(os.path.splitext(ruta)[1].lower())
            if not lang or not os.path.isfile(ruta) or should_ignore(ruta):
                continue
            try:
                with open(ruta, 'r', encoding='utf-8', errors='ignore') as _rf:
                    contenido = _rf.read()
                extraido = extract_all_chunks(ruta, contenido, lang)
            except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
                continue
            for nombre, linea in extraido.get("symbols", {}).items():
                symbols_map.setdefault(nombre, (ruta, linea))
    arch_records = await index_graph_semantically(
        project_name, table, branch, stack, symbols_map=symbols_map
    )
    if arch_records:
        # Igual que --graph-only: lo viejo se borra SOLO despues de insertar lo nuevo.
        table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                     f"AND type = 'architecture'")
        table.add(arch_records)
    await embedder.drain()
    _embed_cache.flush()

    # Convenciones — el mismo camino que --conventions-only.
    file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
    await index_conventions(project_name, branch, table, file_matches, stack)
    await embedder.drain()
    _embed_cache.flush()
    all_hashes[hash_key] = project_hashes
    save_hashes(all_hashes)
    _refresh_fts_index(table)
    resellar_rama(table, project_name, branch, _COMMIT_SHA)
    # Purga local: estos artefactos ya no hacen falta (el sync progresivo los
    # conservaba justo para esta fase).
    for f in ("graph.json", "repomix-output.xml", ".graphify_analysis.json"):
        if os.path.exists(f):
            os.remove(f)
    write_index_state(project_name, branch, phase="done",
                      pillars={"summaries": {"done": total, "total": total, "status": "done"},
                               "graph": {"status": "done" if arch_records else "empty"},
                               "conventions": {"status": "done"}},
                      pid=None, commit_sha=_COMMIT_SHA)
    print(f"\n✅ [Continuation] Index complete: summaries {total}/{total}, graph and conventions done.")
    return 0


# P7 — lock de escritura de la BD: solo UN indexador (sync fast, smart-all,
# continuación) escribe LanceDB a la vez. Sin esto, un sync de dos proyectos
# lanzados seguidos chocaba con la continuación del primero a mitad de insert.
_DB_LOCK_FD = None


def _lock_db() -> None:
    global _DB_LOCK_FD
    import fcntl
    ruta = os.path.join(_cfg.USER_DIR, "state", "db.lock")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    fd = open(ruta, "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("⏳ Another indexing is running — waiting for the DB (this sync "
              "continues right after, it does not restart)...")
        fcntl.flock(fd, fcntl.LOCK_EX)
    _DB_LOCK_FD = fd   # se libera al salir el proceso


async def index_project():
    global _COMMIT_SHA
    _lock_db()
    project_name = os.path.basename(os.getcwd())
    branch = get_current_branch()
    # Se fija UNA vez por corrida, no por fichero: todos los chunks de este
    # indexado describen el mismo commit, y es lo que hace comparable el indice
    # con `git rev-parse <rama>` en el MCP.
    _COMMIT_SHA = current_commit_sha()
    stack = detect_stack()
    # Banner. Va aqui y no en el .zshrc para que salga tambien cuando el
    # indexador se invoca directo (--smart-all, --conventions-only, un driver
    # de medicion), no solo desde los alias. Proyecto, rama y version los
    # imprimen las lineas de abajo: aqui va solo el nombre.
    _banner()
    print(f"🔍 [Stack Detector] Detected stack: {stack.upper()}")
    print(f"🌿 [Branch] Current branch: {branch}"
          + (f" @ {_COMMIT_SHA[:8]}" if _COMMIT_SHA else " (no git)"))
    db = lancedb.connect(DB_PATH)
    table = _open_or_create_table(db)

    all_hashes = load_hashes()
    hash_key = branch_hash_key(project_name, branch)
    project_hashes = all_hashes.get(hash_key, {})

    # ── P7 — sync progresivo ──
    # `--progressive`: si el proyecto YA está indexado, el sync total se
    # sustituye por el incremental (salta lo no cambiado: segundos); si no, la
    # fase estructural (sin una sola llamada LLM) se hace aquí, se vuelve
    # consultable de inmediato, y las fases LLM siguen en segundo plano.
    # `--wait` ejecuta TODO en este proceso (comportamiento bloqueante clásico).
    # `--llm-continuation` es la fase LLM desvinculada (ver su bloque abajo).
    global _FAST_PHASE, _PROGRESSIVE_SMART, _PROGRESSIVE_WAIT
    _progressive = '--progressive' in sys.argv
    _llm_cont = '--llm-continuation' in sys.argv
    _PROGRESSIVE_WAIT = _progressive and '--wait' in sys.argv
    if _progressive and not _llm_cont and not _PROGRESSIVE_WAIT:
        if get_indexed_hashes(table, project_name, branch):
            _PROGRESSIVE_SMART = True
        else:
            _FAST_PHASE = True
    elif _progressive and _PROGRESSIVE_WAIT and not get_indexed_hashes(table, project_name, branch):
        _FAST_PHASE = True  # primer índice esperando: rápido primero, LLM luego, en proceso

    # Bloqueo upfront: si no hay LLM available (sin keys configuradas) y no
    # es fase rapida/demo, abortar para no generar un indice degradado (sin
    # resumenes). El corte temprano posterior (_llm_caido_ahora) cubre el caso
    # en que las keys existen pero el proveedor no responde.
    if (not _FAST_PHASE and not _llm_cont
            and os.environ.get("NOVUS_DEMO") != "1"
            and not os.getenv("NOVUS_LLM_BASE_URL")):
        try:
            import llm as _llm_check
            _keys = _llm_check._opencode_keys() if hasattr(_llm_check, "_opencode_keys") else []
        except (AttributeError, RuntimeError, OSError, ImportError):
            _keys = []
        if not _keys:
            print("⛔ LLM no available: no hay OPENCODE_API_KEY configurada.")
            print("   Indexado abortado para no degradar el indice.")
            print("   Añade una key en ~/.novus-rag/.env (OPENCODE_API_KEY=...) o usa --progressive para fase AST-only.")
            return

    # P7 — la fase LLM desvinculada: reanuda lo pendiente desde la BD y cierra.
    if _llm_cont:
        return await _run_llm_continuation(project_name, branch, table, stack,
                                           all_hashes, hash_key, project_hashes)

    # MODO CONVENTIONS-ONLY — re-indexa solo el chunk de conventions
    if len(sys.argv) > 1 and sys.argv[1] == '--conventions-only':
        file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
        await index_conventions(project_name, branch, table, file_matches, stack)
        await embedder.drain()
        _embed_cache.flush()
        _refresh_fts_index(table)
        print("✅ Conventions re-indexed.")
        return

    # MODO GRAPH-ONLY — rehace SOLO comunidades, sin tocar los ficheros.
    # Tras un merge lo que cambia es el grafo, no necesariamente el codigo ya
    # indexado, pero el hook post-merge disparaba `novus-rag sync` entero porque
    # `--smart-all` deja las comunidades viejas. En un monorepo eso son 90
    # minutos, y 92% de ese tiempo es la llamada de intent por fichero, que
    # aqui no hace falta para nada.
    #
    # El unico motivo por el que la fase del grafo vivia pegada a la de
    # ficheros es `symbols_map`: lo llenan los process_file para que los
    # MEMBERS de cada comunidad lleven path:line reales. Pero construirlo NO
    # necesita el LLM — sale del AST, que es local y gratis. Asi que aqui se
    # rehace a solas, releyendo los ficheros que LanceDB dice que estan
    # indexados, y el grafo conserva la misma calidad.
    if len(sys.argv) > 1 and sys.argv[1] == '--graph-only':
        if _graph_json_path() is None:
            print("⚠️ No graph.json. Run `novus-rag graph-build` before --graph-only.")
            return
        indexed = get_indexed_hashes(table, project_name, branch)
        if not indexed:
            print("⚠️ Project not indexed in LanceDB. Run `novus-rag sync` first (full).")
            return

        symbols_map: dict[str, tuple[str, int]] = {}
        leidos = 0
        with _Fase(f"AST para symbols_map ({len(indexed)} ficheros, sin LLM)"):
            for ruta in indexed:
                lang = LANG_MAP.get(os.path.splitext(ruta)[1].lower())
                if not lang or not os.path.isfile(ruta):
                    continue
                try:
                    with open(ruta, 'r', encoding='utf-8', errors='ignore') as _rf:
                        contenido = _rf.read()
                    extraido = extract_all_chunks(ruta, contenido, lang)
                except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
                    continue
                leidos += 1
                for nombre, linea in extraido.get("symbols", {}).items():
                    symbols_map.setdefault(nombre, (ruta, linea))
        print(f"    🔣 {len(symbols_map)} symbols from {leidos} files (without a single LLM call).")

        arch_records = await index_graph_semantically(
            project_name, table, branch, stack, symbols_map=symbols_map
        )
        if not arch_records:
            print("⚠️ The graph produced no communities — existing ones are left untouched.")
            return
        await embedder.drain()
        _embed_cache.flush()
        # Solo ahora se borra lo viejo: si algo fallara arriba, el indice se
        # queda con las comunidades anteriores en vez de sin ninguna.
        table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                     f"AND type = 'architecture'")
        table.add(arch_records)
        _refresh_fts_index(table)
        print(f"✅ Graph re-indexed: {len(arch_records)} community chunks.")
        return

    # MODO SMART-ALL — incremental real contra LanceDB (novus-rag update)
    # Recorre TODOS los archivos del proyecto, compara el hash de disco contra
    # el hash guardado en LanceDB, e indexa SOLO los que difieren. Borra de
    # LanceDB los archivos que ya no existen en disco. Sin git, sin JSON
    # intermedio: la DB es la fuente de verdad.
    if _smart_all_mode() or _PROGRESSIVE_SMART:
        # Desactivar el embed cache: en incremental los archivos cambiados
        # tienen texto nuevo → 0 hits útiles. Evita leer/reescribir el JSON
        # de embeddings (que puede pesar GBs).
        _embed_cache.disabled = True

        indexed = get_indexed_hashes(table, project_name, branch)
        if not indexed:
            print("⚠️ Project not indexed in LanceDB. Run `novus-rag sync` first (full).")
            return

        # El walk mira CODIGO + DOCS + SQL. Solo codigo era el agujero que
        # obligaba a `novus-rag sync` (90 min en un monorepo) por crear UN fichero:
        # el rescate de mas abajo re-hashea lo que YA esta en LanceDB, asi que
        # modificar un .md se detectaba, pero crear uno nuevo no lo veia nadie.
        # El porton de frescura entonces cortaba y la regla mandaba sync.
        # Con los docs ya indexados y las migraciones .sql que este repo genera
        # a diario, ese caso pasaba de raro a cotidiano.
        valid_exts = CODE_EXTS | {'.md', '.mdx', '.sql'}
        fs_paths: dict[str, str] = {}  # path → hash de disco
        for root, dirs, files in os.walk('.'):
            dirs[:] = prune_walk_dirs(dirs)
            for fname in files:
                if not any(fname.endswith(ext) for ext in valid_exts):
                    continue
                fpath = os.path.join(root, fname).lstrip('./')
                if should_ignore(fpath):
                    continue
                if not _doc_indexable(fpath):
                    continue
                try:
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as _rf:
                        content = _rf.read()
                    fs_paths[fpath] = get_file_hash(content)
                except OSError:
                    continue

        # El walk solo ve valid_exts, pero el sync full indexa lo que diga el
        # pack de Repomix (package.json, index.html, index.css…). Sin este
        # rescate esos paths no aparecen en fs_paths y el diff los lee como
        # eliminados: novus-rag update los borraba del índice estando en disco.
        # Se re-hashean para que un cambio en ellos también entre en `changed`.
        for p in indexed:
            if p in fs_paths or indexed.get(p, "") == "":
                continue
            if not os.path.isfile(p):
                continue
            try:
                with open(p, 'r', encoding='utf-8', errors='ignore') as _pf:
                    _content = _pf.read()
                fs_paths[p] = get_file_hash(_content)
            except OSError:
                # Ilegible ≠ borrado: fuera del diff, el chunk se conserva.
                fs_paths[p] = indexed[p]

        # Pillar 6 — los docs de reglas de negocio también participan del diff incremental.
        _negocio = business_logic_files()
        _solo_negocio = {p for p in _negocio if p not in fs_paths}   # no son del recorrido de código
        for _p in _negocio:
            if _p not in fs_paths:
                try:
                    with open(_p, 'r', encoding='utf-8', errors='ignore') as _pf:
                        _content = _pf.read()
                    fs_paths[_p] = get_file_hash(_content)
                except FileNotFoundError:
                    pass  # desaparecio entre el walk y la lectura: normal en rescates
                except OSError as exc:
                    print(f"⚠️ [rescue] no pude leer {_p}: {exc}", file=sys.stderr)

        # Diff contra LanceDB:
        #  - changed: el archivo existe en disco y su hash difiere del indexado
        #             (incluye chunks viejos con file_hash='' → siempre re-index)
        #  - new:     existe en disco, no está en LanceDB
        #  - deleted: está en LanceDB pero ya no en disco
        changed = [p for p, h in fs_paths.items() if indexed.get(p) != h]
        if _STAMP_MISMATCH and fs_paths:
            # The extractor changed: identical bytes may still produce different
            # chunks, so re-chunk EVERY file this run. This also guarantees
            # save_hashes() runs below and the new stamp gets persisted —
            # otherwise this warning would repeat on every sync (measured on
            # an unchanged generic project: stored stamp stayed at the old
            # value run after run).
            changed = sorted(fs_paths)
        # Doble condición a propósito: el borrado lo manda el DISCO, no el
        # alcance del walk. Si mañana cambia valid_exts, un archivo fuera del
        # recorrido deja de indexarse, pero nunca se borra estando presente.
        deleted = [p for p in indexed
                   if p not in fs_paths
                   and not os.path.exists(p)
                   and indexed.get(p, "") != ""]  # solo paths de archivo real (arch/conv tienen hash='')

        if not changed and not deleted:
            print(f"✨ Everything in sync in LanceDB. No changes on branch '{branch}'.")
            if _PROGRESSIVE_SMART:
                # P7 — nada que reindexar: pero si el tip de la rama se movió
                # desde el último índice completo, el grafo sí cambió (nuevo
                # graph.json) y las comunidades quedan viejas. Comparar contra
                # el sha del estado, ANTES del resellado de abajo.
                _sha_antes = (read_index_state(project_name, branch).get("commit_sha") or "")
                if _sha_antes and _sha_antes != _COMMIT_SHA:
                    print("🌿 Branch tip moved — refreshing graph and conventions in the background...")
                    write_index_state(project_name, branch, phase="background",
                                      pillars={"summaries": {"done": 0, "total": 0,
                                                             "status": "done"},
                                               "graph": {"status": "running"},
                                               "conventions": {"status": "running"}},
                                      pid=None, commit_sha=_COMMIT_SHA)
                    _spawn_llm_continuation()
                else:
                    write_index_state(project_name, branch, phase="done",
                                      pillars={"structural": {"status": "done"},
                                               "summaries": {"status": "done"},
                                               "graph": {"status": "done"},
                                               "conventions": {"status": "done"}},
                                      pid=None, commit_sha=_COMMIT_SHA)
            return

        # Borrar de LanceDB los archivos eliminados del disco
        if deleted:
            print(f"🗑️  {len(deleted)} files deleted from disk — removing them from LanceDB:")
            for p in deleted:
                print(f"    - {p}")
                table.delete(f"project = '{project_name}' AND branch = '{branch}' AND path = '{p}'")

        if changed:
            # Los docs de negocio van además por su propia ruta (type='business_rule').
            br_changed = [p for p in changed if p in _negocio]
            code_changed = [p for p in changed if p != BUSINESS_LOGIC_FILENAME and os.path.isfile(p)
                            and p not in _solo_negocio]

            print(f"🩹 [Smart-All] {len(code_changed)} code files + "
                  f"{len(br_changed)} business-rule docs to re-index on '{branch}'...")

            if code_changed:
                _Progreso.empezar(len(code_changed))
                # Pasamos project_hashes vacío al process_file: el diff ya se
                # hizo contra LanceDB. NO queremos que el JSON intermedio haga
                # un segundo skip que contradiga la fuente de verdad (la DB).
                try:
                    _contenidos = {}
                    for f in code_changed:
                        with open(f, 'r', encoding='utf-8', errors='ignore') as _rf:
                            _contenidos[f] = _rf.read()
                    await asyncio.gather(*[
                        process_file(f, _contenidos[f],
                                     project_name, branch, table, {}, stack)
                        for f in code_changed
                    ])
                except LLMCaidoError as exc:
                    # En incremental cada fichero se sustituye al indexarse, asi
                    # que lo ya hecho queda sin resumen y SIN hash: el siguiente
                    # novus-rag update lo reintenta. Lo que no se toco, intacto.
                    if os.environ.get("NOVUS_DEMO") == "1":
                        print("\n⚠️ [Demo] LLM no available: se indexa sin resumenes (solo AST).")
                    elif _PROGRESSIVE_SMART:
                        # P7 — en progresivo no se aborta: los ficheros quedan
                        # pendientes (sin hash) y la continuación los retoma.
                        print(f"\n⚠️ [Progressive] LLM down ({exc}): changed files stay "
                              "pending; the background continuation retries them.")
                    else:
                        print(f"\n❌ [LLM down] {exc}: novus-rag update stops. Files "
                              "already processed are left without summary and hash (the "
                              "next novus-rag update redoes them); nothing else was touched.")
                        sys.exit(2)
            if br_changed:
                # delete previo de las reglas viejas de esos docs y re-index.
                # project_hashes vacío: el diff ya se hizo contra LanceDB.
                for _p in br_changed:
                    table.delete(f"project = '{project_name}' AND branch = '{branch}' AND path = '{_p}' "
                                 f"AND type = 'business_rule'")
                br_sink: list[CodeIndex] = []
                await index_business_rules(project_name, branch, table, {}, br_sink, solo=br_changed)
                if br_sink:
                    table.add(br_sink)

        await embedder.drain()
        _embed_cache.flush()
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes)
        _refresh_fts_index(table)  # incremental: optimize() en vez de rebuild completo
        print("🔍 [FTS] Full-text index updated (incremental).")
        stats = embedder.stats()
        print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")
        # Re-sellado: sin esto los chunks no tocados conservan el sha de su
        # ultimo indexado y el MCP rechaza por "rama movida" (ver resellar_rama).
        # Va aunque `changed` este vacio: el tip puede haberse movido con
        # ficheros que el indice no cubre, y el sello describe la corrida.
        resellar_rama(table, project_name, branch, _COMMIT_SHA)
        print(f"✅ Smart-All done: {len(changed)} indexed, {len(deleted)} deleted.")
        if _PROGRESSIVE_SMART:
            if changed or deleted:
                # P7 — lo estructural ya está al día; lo pendiente de resumen
                # (hash vacío) y grafo/conventions van en la continuación
                # (reanudable, no bloquea a nadie).
                _pendientes = len([p for p, h in get_indexed_hashes(
                    table, project_name, branch).items()
                    if h == "" and os.path.isfile(p)])
                write_index_state(project_name, branch, phase="background",
                                  pillars={"structural": {"status": "done"},
                                           "summaries": {"done": 0, "total": _pendientes,
                                                         "status": "running" if _pendientes
                                                         else "done"},
                                           "graph": {"status": "running"},
                                           "conventions": {"status": "running"}},
                                  pid=None, commit_sha=_COMMIT_SHA)
                _spawn_llm_continuation()
            else:
                write_index_state(project_name, branch, phase="done",
                                  pillars={"summaries": {"status": "done"},
                                           "graph": {"status": "done"},
                                           "conventions": {"status": "done"}},
                                  pid=None, commit_sha=_COMMIT_SHA)
        return

    # MODO POR LENGUAJE: `index_project.py --lang php [vue ...]`
    # Cuando cambia el extractor de UN lenguaje, el sync completo reprocesa todo
    # el proyecto (un monolito Symfony: 2.130 ficheros, ~86 min) aunque solo cambien los
    # .php. Aquí se reprocesan solo los ficheros YA indexados con esa extensión
    # (lo que el pack decidió incluir, sin re-decidirlo), forzando aunque el
    # contenido no haya cambiado. El resto del proyecto no se toca.
    if len(sys.argv) > 2 and sys.argv[1] == '--lang':
        exts = {'.' + e.lstrip('.').lower() for e in sys.argv[2:]}
        indexed = get_indexed_hashes(table, project_name, branch)
        # graph.json (pilar de arquitectura) y lo excluido NO son ficheros de código:
        # reprocesarlos como tales metió 602 chunks basura y borró el grafo (medido).
        _no_codigo = {"graph.json", ".graphify_analysis.json", "repomix-output.xml", BUSINESS_LOGIC_FILENAME}
        files = sorted(p for p in indexed
                       if os.path.splitext(p)[1].lower() in exts and os.path.isfile(p)
                       and os.path.basename(p) not in _no_codigo and not should_ignore(p))
        print(f"🔤 [Novus-Lang] {len(files)} {sorted(exts)} files of {len(indexed)} in '{project_name}' "
              f"(branch '{branch}'); the rest is untouched.")
        for f in files:
            project_hashes.pop(f, None)          # forzar: mismo contenido, otro extractor
        sem = asyncio.Semaphore(24)

        async def _uno(f):
            async with sem:
                with open(f, 'r', encoding='utf-8', errors='ignore') as _rf:
                    _contenido = _rf.read()
                await process_file(f, _contenido,
                                   project_name, branch, table, project_hashes, stack)
        await asyncio.gather(*[_uno(f) for f in files])
        await embedder.drain()
        _embed_cache.flush()
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes)
        _refresh_fts_index(table)
        resellar_rama(table, project_name, branch, _COMMIT_SHA)
        print(f"✅ [Novus-Lang] {len(files)} files reprocessed.")
        return

    # MODO SMART PATCH (legacy: recibe paths explícitos)
    if len(sys.argv) > 1 and sys.argv[1] != project_name:
        files = [f for f in sys.argv[1:] if os.path.isfile(f)]
        if files:
            print(f"🩹 [Novus-Smart] Updating {len(files)} files on branch '{branch}'...")
            _contenidos = {}
            for f in files:
                with open(f, 'r') as _rf:
                    _contenidos[f] = _rf.read()
            await asyncio.gather(*[
                process_file(f, _contenidos[f],
                             project_name, branch, table, project_hashes, stack)
                for f in files
            ])
            await embedder.drain()
            _embed_cache.flush()
            all_hashes[hash_key] = project_hashes
            save_hashes(all_hashes)
            _refresh_fts_index(table)
            print("🔍 [FTS] Full-text index updated (incremental).")
            stats = embedder.stats()
            print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")
            # Mismo motivo que en smart-all: un parche parcial deja el resto de
            # los chunks con su sha viejo (ver resellar_rama).
            resellar_rama(table, project_name, branch, _COMMIT_SHA)
            return

    # MODO SYNC TOTAL — limpieza completa + bulk insert + grafo paralelo
    print(f"🚀 [NOVUS RAG {NOVUS_RAG_VERSION}] Project: {project_name.upper()} | Branch: {branch}")
    _embed_cache.empezar_corrida(project_name)
    # V11.9.115 — EL BORRADO VA AL FINAL, DESPUES DEL INSERT. Antes era aqui,
    # "un solo delete masivo al inicio", y el proyecto pasaba TODA la corrida
    # vacio: medido, un monorepo grande con 0 chunks durante sus ~20
    # minutos de sync, asi que cualquier agente que preguntase en ese rato no
    # obtenia nada. Y si el proceso moria a mitad (una sesion cerrada, un
    # Ctrl-C), el proyecto se quedaba vacio hasta el siguiente sync. Ahora se
    # inserta lo nuevo y despues se borra solo lo anterior a esta corrida: el
    # indice viejo sirve hasta el ultimo momento y sobrevive a un fallo.
    _inicio_corrida = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    all_hashes[hash_key] = {}
    project_hashes = {}

    # Sink global donde TODOS los archivos depositan sus records.
    # Al final hacemos UN solo table.add() con todos.
    all_records: list[CodeIndex] = []
    # P1.1 — mapa global symbol → (path, line). Lo llenan los process_file en
    # paralelo y luego index_graph_semantically lo usa para enriquecer MEMBERS.
    symbols_map: dict[str, tuple[str, int]] = {}

    # 1. Pack nativo (P5-A) — fuente única de verdad para sync total, sin XML
    with _Fase("parsing the native pack"):
        file_matches = novus_pack.pack_files(os.getcwd()) if novus_pack is not None else parse_repomix_xml()
    if file_matches:
        # Pre-calcular el hash desde el archivo real en disco (compatibilidad con
        # novus-rag update que compara md5 disco vs indexed). Fallback al contenido XML.
        file_tasks = []
        for p, c in file_matches:
            if should_ignore(p):
                continue
            try:
                if os.path.exists(p):
                    with open(p, 'r', encoding='utf-8', errors='ignore') as _pf:
                        disk_content = _pf.read()
                else:
                    disk_content = c
                fhash = get_file_hash(disk_content)
            except (OSError, ValueError):
                fhash = get_file_hash(c)
            file_tasks.append(process_file(
                p, c, project_name, branch, table, project_hashes, stack,
                file_hash=fhash, records_sink=all_records, symbols_sink=symbols_map,
            ))
        if file_tasks:
            _Progreso.empezar(len(file_tasks))
            print(f"⏳ Requesting summaries from the LLM in parallel "
                  f"(max wait per model: {API_TIMEOUT:g}s, retries included).")
            try:
                with _Fase(f"files: AST + LLM summary ({len(file_tasks)})"):
                    await asyncio.gather(*file_tasks)
            except LLMCaidoError as exc:
                if os.environ.get("NOVUS_DEMO") == "1":
                    print("\n⚠️ [Demo] LLM no available: se indexa sin resumenes (solo AST).")
                else:
                    print(f"\n❌ [LLM down] {exc}: the LLM provider does not answer "
                          f"({llm.endpoint_base_url() or 'OpenRouter'}). The sync is ABORTED "
                          "and the previous index is kept intact: indexing now would "
                          "replace it with one without summaries. Fix the LLM and run it again.")
                    sys.exit(2)

    # No solicitar más resúmenes ni purgar caches si el índice ya falló el
    # umbral de calidad. La base anterior todavía no se ha modificado.
    if (os.environ.get("NOVUS_DEMO") != "1"
            and _INTENTS_PEDIDOS
            and _INTENTS_SIN_LLM / _INTENTS_PEDIDOS > _UMBRAL_FINAL_FRAC):
        print(f"\n❌ [LLM unstable] {_INTENTS_SIN_LLM} of {_INTENTS_PEDIDOS} "
              f"files ended up without a summary (>{_UMBRAL_FINAL_FRAC:.0%}). The previous "
              "index is kept: replacing it would leave it worse. Run it again when the LLM "
              "answers (with novus-rag update, those files have no hash and are retried).")
        sys.exit(2)

    # 2. Grafo (architecture chunks) — DESPUÉS de los archivos para que pueda
    # cruzar MEMBERS contra symbols_map (P1.1).
    # El grafo tambien es opcional frente al codigo: sin comunidades el RAG
    # responde peor, sin los 212 bloques logicos no responde.
    # P7 — en fase rápida se salta (es LLM); lo retoma la continuación.
    arch_records = []   # si la fase opcional falla, esto queda intacto
    if not _FAST_PHASE:
        with _FaseOpcional("graph: communities + LLM summary"):
            arch_records = await index_graph_semantically(
                project_name, table, branch, stack, symbols_map=symbols_map
            )
    if arch_records:
        all_records.extend(arch_records)

    # 4. Conventions (también va al sink). OPCIONAL: su fallo no tumba la
    # corrida — ver `_FaseOpcional`. P7 — en fase rápida se salta (es LLM).
    if not _FAST_PHASE:
        with _FaseOpcional("conventions (Pillar 5)"):
            await index_conventions(project_name, branch, table, file_matches, stack,
                                    records_sink=all_records)

    # 4-bis. Pillar 6 — reglas de negocio de docs/ (y B-LOGIC.md). OPCIONAL.
    with _FaseOpcional("business rules (Pillar 6)"):
        await index_business_rules(
            project_name, branch, table, project_hashes, all_records,
        )

    # 5. Drain del BatchEmbedder y flush del cache
    with _Fase("embeddings (batch drain)"):
        await embedder.drain()
        _embed_cache.flush()
        # Un sync total embebe TODOS los textos vigentes del proyecto, asi que
        # lo suyo que no se haya tocado es codigo que ya no existe.
        _purgados = _embed_cache.purgar_project()
        if _purgados:
            print(f"🧹 [Embed Cache] {_purgados} old entries of "
                  f"{project_name} removed.")

    # 6. UN solo bulk insert con TODOS los records, y DESPUES fuera lo viejo.
    if all_records:
        print(f"💾 [LanceDB Bulk Insert] {len(all_records)} chunks...")
        with _Fase(f"LanceDB bulk insert ({len(all_records)} chunks)"):
            table.add(all_records)
        # Lo nuevo lleva indexed_at >= _inicio_corrida; lo de corridas
        # anteriores, menos. Entre el add y este delete hay unos segundos con
        # chunks duplicados, que es mucho mejor que veinte minutos sin ninguno.
        table.delete(f"project = '{project_name}' AND branch = '{branch}' "
                     f"AND indexed_at < '{_inicio_corrida}'")
    else:
        print("⚠️ The run produced no chunks: the previous index "
              "is kept as it was.")
        sys.exit(1)

    all_hashes[hash_key] = project_hashes
    save_hashes(all_hashes)

    with _Fase("LanceDB full-text index (FTS)"):
        table.create_fts_index('text', replace=True)
    print("🔍 [FTS] Full-text index updated.")

    # --- DETECTOR DE ARCHIVOS SIN INDEXAR ---
    # EL ALCANCE DEL AUTO-PATCH ES EL PACK, NO EL DISCO.
    #
    # Su trabajo es tapar un HUECO (un fichero que el pack trajo y que por lo
    # que sea no se indexo), no ampliar el corpus. Recorriendo el disco no
    # distingue un hueco de una exclusion deliberada, y lo que `mix` deja
    # fuera por NO INCLUIRLO vuelve enterito. En un proyecto Laravel eso resucito
    # `nova/` —laravel/nova, 362 ficheros de codigo ajeno— el mismo sync en
    # que acababamos de excluirlo, mas los scripts sueltos de la raiz
    # (server.php, test-hospital.php, webpack.mix.js).
    #
    # Ya habia pasado con la otra mitad del problema: `should_ignore` llevaba
    # su propia lista corta y el AUTO-PATCH resucitaba storybook y los
    # __tests__ de un monorepo grande (ver el comentario de _MASTER_IGNORE). Se tapo
    # alineando esa lista. Esto cierra la clase entera en vez de la siguiente
    # lista: lo que manda es el pack.
    #
    # Si el pack no se pudo parsear no hay alcance que respetar, y entonces el
    # disco es lo unico que hay: se mantiene el comportamiento de siempre.
    indexed_paths = set(project_hashes.keys())
    pack_paths = {p for p, _ in file_matches} if file_matches else set()
    fs_paths = set()
    valid_exts = CODE_EXTS
    for root, dirs, files in os.walk('.'):
        dirs[:] = prune_walk_dirs(dirs)
        for fname in files:
            if any(fname.endswith(ext) for ext in valid_exts):
                fpath = os.path.join(root, fname).lstrip('./')
                if not should_ignore(fpath):
                    fs_paths.add(fpath)
    candidatos = fs_paths & pack_paths if pack_paths else fs_paths
    fuera_del_pack = len(fs_paths - pack_paths) if pack_paths else 0
    missing = sorted(candidatos - indexed_paths)
    if fuera_del_pack:
        print(f"    ℹ️  AUTO-PATCH: {fuera_del_pack} files on disk outside the "
              f"pack (excluded on purpose) — not indexed.")
    if missing:
        print(f"\n🔄 AUTO-PATCH: {len(missing)} unindexed files found — indexing them now...")
        patch_records: list[CodeIndex] = []
        missing_tasks = []
        for fpath in missing:
            try:
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as _rf:
                    content = _rf.read()
                missing_tasks.append(process_file(
                    fpath, content, project_name, branch, table, project_hashes, stack,
                    records_sink=patch_records,
                ))
            except FileNotFoundError:
                pass  # desaparecio entre el walk y la lectura: normal en el auto-parche
            except OSError as exc:
                print(f"⚠️ [auto-patch] no pude leer {fpath}: {exc}", file=sys.stderr)
        if missing_tasks:
            # Su propio total: el AUTO-PATCH reutilizaba el del pack y el
            # contador se iba a "[1558/1196 130%]".
            _Progreso.empezar(len(missing_tasks))
            try:
                await asyncio.gather(*missing_tasks)
            except LLMCaidoError as exc:
                # El indice principal ya esta escrito; solo se pierden estos
                # ficheros sueltos, que el siguiente sync volvera a detectar.
                print(f"    ⚠️ AUTO-PATCH stopped, LLM down ({exc}): these files "
                      "are left for the next sync.")
                patch_records.clear()
                missing_tasks = []
            await embedder.drain()
            _embed_cache.flush()
            if patch_records:
                table.add(patch_records)
        all_hashes[hash_key] = project_hashes
        save_hashes(all_hashes)
        _refresh_fts_index(table)
        print(f"    ✅ AUTO-PATCH done — {len(missing_tasks)} additional files indexed.")
    else:
        print("\n✅ Full coverage — every file is indexed.")
        # Drain residual por si el sync total dejó algo en cola
        await embedder.drain()
        _embed_cache.flush()

    stats = embedder.stats()
    print(f"📊 [Embeddings] Cache hits: {stats['cache_hits']} | API calls: {stats['api_calls']} | Texts: {stats['texts_embedded']}")

    # --- REPORTE DE CONSOLIDACIÓN NOVUS RAG (versión: ver _version.py) ---
    all_rows = table.search().where(f"project = '{project_name}' AND branch = '{branch}'").to_list()
    counts = {}
    for row in all_rows:
        counts[row.get('type', 'unknown')] = counts.get(row.get('type', 'unknown'), 0) + 1
    total_vectors  = len(all_rows)
    # Comunidades reales desde el grafo, no chunks vectorizados
    _gp_resumen = _graph_json_path()
    if _gp_resumen:
        with open(_gp_resumen) as _gf:
            _gd = json.load(_gf)
        total_arch = len({n.get('community', 0) for n in _gd.get('nodes', [])})
    else:
        total_arch     = counts.get('architecture', 0)
    total_summary  = counts.get('summary', 0)
    total_code     = counts.get('code', 0)
    total_contract = counts.get('contract', 0)
    total_deps     = counts.get('dependencies', 0)
    total_health   = counts.get('health', 0)
    total_db       = counts.get('db_impact', 0)
    total_flow     = counts.get('flow', 0)
    total_errpath  = counts.get('error_path', 0)
    total_xcall    = counts.get('cross_call', 0)  # P1.3
    total_brule    = counts.get('business_rule', 0)  # Pillar 6

    print("\n" + "="*55)
    print(f"💎 CONSOLIDATED STRUCTURE: {project_name.upper()} | branch={branch} [{NOVUS_RAG_VERSION}]")
    print(f"  🕸️  Architecture communities   : {total_arch} communities ({counts.get('architecture', 0)} chunks)")
    print(f"  📝  Intents (semantic headers) : {total_summary}")
    print(f"  📦  Logical blocks (AST chunks): {total_code}")
    print(f"  🔏  Contracts (signatures)     : {total_contract}")
    print(f"  💉  Dependencies (injections)   : {total_deps}")
    print(f"  🩺  Health / technical debt     : {total_health}")
    print(f"  🗄️  DB impact (writes)          : {total_db}")
    print(f"  🔀  Flows (call sequences)      : {total_flow}")
    print(f"  ⚠️  Error Paths (try/catch)       : {total_errpath}")
    print(f"  🌉  Cross-project calls (HTTP)  : {total_xcall}")
    print(f"  🧠  Business rules (docs/)      : {total_brule}")
    _n_conv = counts.get('conventions', 0)
    if _FAST_PHASE:
        # Fase rápida: las conventions NO se saltaron por fallo, vienen de
        # camino en la continuación. El ❌ de arriba mentiría.
        print("  📐  Conventions (Pillar 5)      : ⏳ indexing in the background")
    else:
        print(f"  📐  Conventions (Pillar 5)      : {_n_conv}"
              + ("" if _n_conv else "   ❌ MISSING"))
    print(f"  🚀  TOTAL VECTORS IN THE RAG    : {total_vectors}")
    print("="*55)
    # Lo que no entro, dicho donde se lee el resumen. Un cero en
    # "Convenciones (Pillar 5)" es ambiguo: puede ser que el proyecto no de
    # para mas o que el proveedor diera 429. Aqui se distingue.
    if _PILARES_FALLIDOS:
        print(f"\n⚠️  {len(_PILARES_FALLIDOS)} OPTIONAL PHASE(S) DID NOT MAKE IT "
              "— the index you just saw does NOT include them:")
        for _n, _m in _PILARES_FALLIDOS:
            print(f"     · {_n}: {_m}")
        print("     It is not that the project lacks them: they failed. "
              "Run `novus-rag sync` again to complete them.")
    if _FASES:
        _tot = sum(_d for _, _d in _FASES)
        print(f"\n⏱️  WHERE THE TIME WENT ({_tot:.0f}s measured)")
        for _n, _d in sorted(_FASES, key=lambda x: -x[1]):
            _pct = (_d / _tot * 100) if _tot else 0
            print(f"     {_d:7.1f}s  {_pct:4.0f}%  {_n}")
        print("     (not counted here: novus-rag clean, graphify extract and "
              "repomix, which run before this process)")
    # El resumen tiene que delatar lo que falta, no solo contar lo que hay.
    # Un indexado que termina con "listo para el agente" teniendo 0
    # conventions es un exito aparente: el RAG respondera igual y esa seccion
    # se la inventara el modelo a partir del codigo, con el formato del
    # artefacto real. Asi estuvo `un proyecto React de prueba`, y solo se vio preguntandole al
    # indice a mano.
    if not _n_conv and not _FAST_PHASE:
        print(f"\n❌ {project_name} has NO indexed conventions"
              + (f" ({_CONVENTIONS_FALLO[-1]})" if _CONVENTIONS_FALLO else "")
              + ".")
        print("   The RAG will warn in every answer and infer that section")
        print("   from the code. To repair it without re-indexing everything:")
        print(f"   cd {os.getcwd()} && index_project.py --conventions-only")
    print(f"\n✅ {project_name} is ready for the agent.")

    # ── P7 — cierre del sync progresivo ──
    # Solo el SYNC TOTAL llega hasta aquí (los demás modos retornan antes).
    if _progressive and not _PROGRESSIVE_WAIT:
        # Fase rápida terminada: el índice YA es consultable. Estado + continuación.
        _pendientes = len([p for p, h in project_hashes.items() if h == ""])
        write_index_state(project_name, branch, phase="background",
                          pillars={"structural": {"status": "done"},
                                   "summaries": {"done": 0, "total": _pendientes,
                                                 "status": "running" if _pendientes else "done"},
                                   "graph": {"status": "pending"},
                                   "conventions": {"status": "pending"}},
                          pid=None, commit_sha=_COMMIT_SHA)
        _spawn_llm_continuation()
        return 0
    if _progressive and _PROGRESSIVE_WAIT:
        # El usuario pidió esperar: la fase LLM corre aquí mismo, reanudable igual.
        _FAST_PHASE = False
        print("\n⏳ [Progressive --wait] completing the LLM phases in this process...")
        return await _run_llm_continuation(project_name, branch, table, stack,
                                           all_hashes, hash_key, project_hashes)

if __name__ == "__main__":
    asyncio.run(index_project())
