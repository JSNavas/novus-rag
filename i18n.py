"""Idioma de salida de la guía (es | en) 

El motor arma la guía en español y la parsea por sus encabezados; la traducción se aplica AL FINAL,
sobre la respuesta ya completa, salvo que `output.language = "es"` (o NOVUS_OUTPUT_LANGUAGE=es).
Por defecto la salida va en inglés: es un producto público. Se traducen encabezados y etiquetas
fijas; el código, las rutas y los cuerpos literales no se tocan.
"""
from __future__ import annotations

import functools
import re

_ES_EN = [
    ("Guía de implementación", "Implementation guide"), ("Comparación — ", "Comparison — "),
    ("**Tarea:**", "**Task:**"), ("**Pregunta:**", "**Question:**"), ("**Rol del proyecto:**", "**Project role:**"),
    ("**Preparación:**", "**Readiness:**"), ("LISTO PARA EMPEZAR", "READY TO START"),
    ("🧭 Dónde vive cada concepto de la tarea (literal del índice)", "🧭 Where each concept of the task lives (literal from the index)"),
    ("_Usa estos nombres: el código está en inglés y lo nuevo sigue el vocabulario existente._",
     "_Use these names: the code is in English and new code follows the existing vocabulary._"),
    ("Sin rastro en el código (lógica nueva o palabra de la descripción)", "No trace in the code (new logic or a word of the description)"),
    ("(en el código:", "(in the code:"), ("🎯 Proyectos a tocar (por evidencia, no por el orden de la consulta)",
     "🎯 Projects to touch (by evidence, not by query order)"),
    ("— **principal**", "— **primary**"), ("— **afectado**", "— **affected**"), ("relación débil (verificar)", "weak relation (verify)"),
    ("🗄️ Esquema actual de las tablas de la tarea (entidades, literal)", "🗄️ Current schema of the task's tables (entities, literal)"),
    ("⚙️ ¿Código, configuración o infraestructura?", "⚙️ Code, configuration or infrastructure?"),
    ("🔁 Mapa de propagación del cambio (qué más se toca o se puede romper)", "🔁 Change propagation map (what else is touched or may break)"),
    ("_⬆️ quién lo usa · ⬇️ qué datos toca y quién más los toca · ➡️ a quién llama · 🧪 tests._",
     "_⬆️ who uses it · ⬇️ what data it touches and who else does · ➡️ what it calls · 🧪 tests._"),
    ("Lo llaman (literal)", "Called by (literal)"), ("Expuesto en", "Exposed at"), ("también la tocan", "also touched by"),
    ("la LEEN (cambiar su forma o sus valores les afecta)", "is READ by (changing its shape or values affects them)"),
    ("Escucha el evento", "Listens to event"), ("lo emite", "emitted by"), ("también lo escuchan", "also listened by"),
    ("Registro de listeners del evento", "Event listener registration"), ("Tests: ninguno registrado para este fichero (crear).",
     "Tests: none registered for this file (create them)."), ("recibe por constructor (literal)", "receives via constructor (literal)"),
    ("📌 Lo que pide la tarea frente a lo que hace hoy el código", "📌 What the task asks vs what the code does today"),
    ("📄 Cuerpos literales de los puntos de cambio (del índice, byte a byte)", "📄 Literal bodies of the change points (from the index, byte for byte)"),
    ("(medidas sobre todo el proyecto: la mayoría manda)", "(measured over the whole project: the majority rules)"),
    ("## 📏 Reglas de", "## 📏 Rules of"), ("🗺️ Plan de implementación", "🗺️ Implementation plan"),
    ("**1. Resumen:**", "**1. Summary:**"), ("**2. Símbolo principal a editar:**", "**2. Main symbol to edit:**"),
    ("**3. Archivos a modificar:**", "**3. Files to modify:**"), ("**4. Archivos a crear:**", "**4. Files to create:**"),
    ("**5. Convenciones a seguir:**", "**5. Conventions to follow:**"), ("**6. Lógica a implementar / reutilizar:**",
     "**6. Logic to implement / reuse:**"), ("**7. Impacto y regresiones:**", "**7. Impact and regressions:**"),
    ("**8. Tests sugeridos:**", "**8. Suggested tests:**"), ("**9. Pasos en orden:**", "**9. Steps in order:**"),
    ("## Contexto de feature", "## Feature context"), ("## Tests existentes localizados", "## Existing tests found"),
    ("## Reutilización y colaboradores existentes", "## Reuse and existing collaborators"),
    ("## Casos de prueba sugeridos desde el código literal", "## Test cases suggested from the literal code"),
    ("## Relaciones e impacto entre proyectos", "## Cross-project relations and impact"),
    ("⚖️ Comparación entre proyectos (cada lado por separado, literal del índice)",
     "⚖️ Comparison between projects (each side separately, literal from the index)"),
    ("Sin rastro en", "No trace in"), ("Endpoints:", "Endpoints:"), ("Tablas:", "Tables:"),
    ("capa:", "layer:"), (" — el cambio principal.", " — the main change."),
]


def traducir(texto: str, idioma: str) -> str:
    if idioma != "en" or not texto:
        return texto
    for a, b in _ES_EN:
        texto = texto.replace(a, b)
    return texto


def en_idioma(fn):
    """Decorador para herramientas async que devuelven texto: traduce al final según la config."""
    @functools.wraps(fn)
    async def envuelta(*args, **kwargs):
        out = await fn(*args, **kwargs)
        try:
            import novus_config
            return traducir(out, novus_config.output_language()) if isinstance(out, str) else out
        except Exception:
            return out
    return envuelta


# ── Mensajes de la CLI y del pack (frases fijas; las partes variables quedan igual) ──────────────
CLI_ES_EN = [
    ("NOVUS RAG — configuración efectiva", "NOVUS RAG — effective configuration"),
    ("(no existe: valores por defecto)", "(missing: using defaults)"), ("(no existe)", "(missing)"),
    ("  claves        ", "  keys          "), ("  herramientas  ", "  tools         "), ("  idioma        ", "  language      "),
    ("repomix, graphify y git presentes", "repomix, graphify and git present"), ("FALTAN: ", "MISSING: "),
    ("Eliminado: ", "Removed: "), ("Ya existe ", "Already exists: "), (": no se toca.", " (left untouched)."),
    ("# Si el cliente no hereda tu shell, añade las variables NOVUS_* de tu entorno a su registro.",
     "# If the client does not inherit your shell, NOVUS reads ~/.novus/ on its own; NOVUS_* vars in the registration win."),
    ("✅ Sin regresiones.", "✅ No regressions."), ("❌ Hay fallos: no des el cambio por bueno.", "❌ Failures: do not accept the change."),
    ("clientes: ", "clients: "), ("uso: ", "usage: "), ("seccion.clave valor", "section.key value"), ("seccion.clave", "section.key"),
    ("(desde la carpeta del proyecto)", "(from the project folder)"),
    ("ℹ️ No había MCP corriendo para el cliente", "ℹ️ No MCP running for client"), ("ℹ️ No había MCP corriendo", "ℹ️ No MCP was running"),
    ("Esto BORRA la base activa", "This DELETES the active base"),
    ("y sus caches; después hay que reindexar todos los proyectos.", "and its caches; every project must be reindexed afterwards."),
    ("Repite con --yes para confirmarlo.", "Repeat with --yes to confirm."),
    ("Error: La indexación falló. Se mantienen los archivos locales para revisión.", "Error: indexing failed. Local files are kept for review."),
    ("graphify no está instalado: se indexa sin comunidades del grafo.", "graphify is not installed: indexing without graph communities."),
    ("✅ Creado ", "✅ Created "), ("Entorno RAG-Ready. Archivos locales purgados.", "RAG-ready. Local files purged."),
    ("Mapa expuesto en la raíz: ./graph.json", "Graph exposed at the root: ./graph.json"),
    ("caches eliminados. El índice", "caches removed. The index"), ("quedó intacto: no hace falta reindexar.", "is intact: no reindex needed."),
    ("Nada que limpiar. El entorno ya estaba impecable.", "Nothing to clean."), ("No había caches que limpiar.", "No caches to clean."),
    ("La base activa es remota", "The active base is remote"), ("no se borra desde la CLI.", "it is not deleted from the CLI."),
    ("No hay repomix-output.xml aquí (genéralo con `novus-rag pack`).", "No repomix-output.xml here (create it with `novus-rag pack`)."),
    ("No se pudo detectar la rama. ¿Estás en un repo git?", "Could not detect the branch. Are you in a git repo?"),
    (" líneas", " lines"), ("MCP detenido", "MCP stopped"), ("Se relanza solo en la próxima consulta.", "It restarts on the next query."),
    ("Extrayendo mapa de: ", "Extracting graph from: "), ("Proyecto: ", "Project: "), ("Rama: ", "Branch: "),
    ("Rehaciendo grafo y comunidades", "Rebuilding graph and communities"),
    ("Hashes limpiados para re-indexación forzada", "Hashes cleared to force a reindex"),
    ("Summarizer cache eliminado (respuestas LLM del índice anterior).", "Summarizer cache removed (LLM answers from the previous index)."),
    ("y caches eliminados. Indexa de nuevo con `novus-rag sync` en cada proyecto.", "and caches removed. Reindex each project with `novus-rag sync`."),
    ("🗑️ Base ", "🗑️ Base "), ("Eliminando rastros locales (Transferred to RAG)...", "Removing local artifacts (transferred to the RAG)..."),
    ("Iniciando Sincronización Total: ", "Starting full sync: "), ("Indexando Grafo y Código...", "Indexing graph and code..."),
    ("Iniciando purga de artefactos locales...", "Purging local artifacts..."),
    ("(menos plans/, logs/ y demas descartes)", "(minus plans/, logs/ and other exclusions)"),
    ("ficheros de codigo, hermano de uno ya incluido", "code files, sibling of an included one"), ("ficheros de codigo", "code files"),
    ("omitido: el manifiesto de la raiz lo declara dependencia", "skipped: the root manifest declares it a dependency"),
    ("!= esperado", "!= expected"), ("verifica con ", "verify with "), ("Pack listo: ", "Pack ready: "),
    ("repomix fallo", "repomix failed"), ("No se indexa un pack a medias.", "A partial pack is not indexed."),
    ("repomix no está instalado", "repomix is not installed"),
    ("Documentacion del proyecto (se indexa como type=documentation):", "Project documentation (indexed as type=documentation):"),
    ("Autodetectados directorios de codigo fuera de la plantilla del stack:", "Auto-detected code directories outside the stack template:"),
    ("Detectando firma tecnológica del proyecto...", "Detecting the project's tech stack..."),
    ("Falta configurar: ", "Not configured yet: "), (" y embeddings", " and embeddings"),
    ("Ejecuta `novus-rag init` para elegir proveedor y guardar la clave (en ", "Run `novus-rag init` to pick a provider and save the key (in "),
    ("Estructura: ", "Structure: "), ("sin package.json identificable", "no identifiable package.json"), (" Detectado", " detected"), ("Empaquetando lógica vital (Inclusión Forzada): ", "Packing (forced includes): "),
    ("Firma desconocida o proyecto vacío. Aplicando Fallback total...", "Unknown stack or empty project. Packing the whole repo..."),
    ("(sin plantilla de stack: fallback total)", "(no stack template: whole repo)"), ("(todo el repo menos las exclusiones)", "(whole repo minus exclusions)"),
    ("patrones", "patterns"),
]


def cli(texto: str) -> str:
    """Traduce un mensaje de la CLI al idioma configurado (por defecto inglés)."""
    try:
        import novus_config
        if novus_config.output_language() == "es":
            return texto
    except Exception:
        pass
    for a, b in CLI_ES_EN:
        texto = texto.replace(a, b)
    return texto


def print_i18n(*args, **kwargs):
    import builtins
    builtins.print(*(cli(a) if isinstance(a, str) else a for a in args), **kwargs)
