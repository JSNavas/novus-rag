"""From a natural-language task to the code, read from the index and without an LLM.

It covers these gaps:
  H1/H13  task -> methods and project by EVIDENCE (not by list order)
  H16     task glossary -> existing identifiers (`tienda` -> `store`)
  H12/H18 propagation map: callers, routes, who calls the route in another
          project (directly or via gateway), tables and who else touches them,
          outgoing calls and who serves them
  H14     tables shared between projects
  H17     conventions measured by MAJORITY over the whole project
  H20/H21 code vs configuration vs infra, per project
  H4/H10  literal bodies of the key methods
  H11     what the task asks for (numbers, deadlines) vs what the code does

Everything that comes out of here is literal from the index (`path:line`) or a count over it.
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import time
import tokenize
import unicodedata
from itertools import pairwise

import naming as _naming

# ── Domain glossary es -> en (extend it without touching the logic) ────────
GLOSSARY_ES_EN: dict[str, list[str]] = {
    "tienda": ["store", "shop", "package", "payment", "purchase"],
    "comprar": ["buy", "purchase", "checkout"], "compra": ["purchase", "buy", "checkout"],
    "vender": ["sell"], "mercado": ["market"],
    "torneo": ["tournament"], "torneos": ["tournament"], "privado": ["private"],
    "liga": ["league"], "equipo": ["team"], "equipos": ["team"], "jugador": ["player"],
    "jugadores": ["player"], "partido": ["match"], "partidos": ["match"],
    "jornada": ["matchday"], "posicion": ["position", "rank"], "posiciones": ["position", "rank"],
    "clasificacion": ["ranking", "leaderboard"], "ranking": ["ranking", "rank", "leaderboard"],
    "puntos": ["points", "score"], "prediccion": ["prediction"], "predicciones": ["prediction"],
    "respuesta": ["response", "answer", "prediction"], "respuestas": ["response", "prediction"],
    "anuncio": ["ad", "ads"], "anuncios": ["ad", "ads"], "publicidad": ["ad", "ads"],
    "estadio": ["stadium", "slot"], "cliente": ["client", "customer"], "usuario": ["user"],
    "usuarios": ["user"], "sesion": ["session", "token", "cookie"],
    "lesion": ["injury", "injured"], "suspendido": ["suspended"], "suspendidos": ["suspended"],
    "tarjeta": ["card"], "ocultos": ["hidden", "disabled"],
    "ocultar": ["hide", "hidden", "disabled", "ishidden", "isdisabled"], "mostrar": ["show", "visible"],
    "oculto": ["hidden", "disabled", "ishidden"], "lesionado": ["injured", "injury", "isinjured"],
    "boton": ["toggle"], "habilitar": ["enable", "enabled"], "deshabilitar": ["disable", "disabled"],
    "clausula": ["clause"], "aumento": ["increase"], "escudo": ["shield"],
    "credito": ["credit"], "creditos": ["credit"], "pago": ["payment"], "pagos": ["payment"],
    "retiro": ["withdrawal"], "retiros": ["withdrawal"], "factura": ["invoice"],
    "registro": ["register", "signup", "log"], "correo": ["email"], "validacion": ["validation", "validate"],
    "cache": ["cache", "redis"], "lectura": ["read", "reader"], "escritura": ["write", "writer"],
    "logs": ["log", "logger"], "tabla": ["table", "entity"], "tablas": ["table", "entity"],
    "columna": ["column"], "entidad": ["entity"], "servicio": ["service"], "calcular": ["calculate", "compute"],
    "codigo": ["code", "registrationcode"], "conectar": ["connect", "link"], "slot": ["slot"],
    "duracion": ["duration", "expiration", "expires"], "horas": ["hours", "expiration"],
    "activar": ["activate", "active"], "activo": ["active"], "efecto": ["effect"],
    "desactivar": ["deactivate", "expire", "expiration"], "expirar": ["expire", "expiration"],
    "vencer": ["expire", "expiration"], "penalizacion": ["penalty", "penalization"],
    "valor": ["value", "price", "valuation"], "precio": ["price", "value"],
    "durar": ["duration", "expiration"], "duran": ["duration", "expiration"],
    "cms": ["cms", "admin"], "panel": ["admin", "panel", "dashboard"], "admin": ["admin", "cms"],
    "backoffice": ["backoffice", "admin"], "front": ["frontend", "web", "app"],
    # Payments domain (a group of microservices / gateway)
    "franquicia": ["franchise", "franquicia", "paymentmethod"], "franquicias": ["franchise", "franquicia", "paymentmethod"],
    "venta": ["sale", "sell", "present"], "presente": ["present", "presencial"],
    "datafono": ["datafono", "pos", "terminal"], "abono": ["payment", "deposit", "abono"],
    "abonos": ["payment", "deposit", "abono"], "automatico": ["automatic"], "automaticos": ["automatic"],
    "configuracion": ["config", "configuration", "settings"], "metodo": ["method"], "metodos": ["method"],
    "programado": ["scheduled"], "programados": ["scheduled"], "comercio": ["client", "commerce", "merchant"],
    "red": ["network"], "redes": ["network"], "comision": ["commission", "fee"],
    "tarifa": ["tariff", "rate", "fee"], "masiva": ["bulk", "mass"], "masivas": ["bulk", "mass"],
    "procesar": ["process", "processor", "processing"], "procesa": ["process", "processor", "processing"],
    "procesan": ["process", "processor", "processing"], "procesamiento": ["process", "processing", "processor"],
    "elegible": ["eligible"], "elegibles": ["eligible"], "fila": ["row"],
    "mixta": ["mixed", "mix"], "mixto": ["mixed", "mix"],
    "criticidad": ["criticality"], "regla": ["rule"], "reglas": ["rule"], "umbral": ["threshold"],
    "umbrales": ["threshold"], "puntaje": ["score"], "rango": ["range"], "rangos": ["range"],
    "proveedor": ["provider"], "pasarela": ["gateway"], "saldo": ["balance"], "banco": ["bank"],
    "bancaria": ["bank", "account"], "cuenta": ["account"], "conteo": ["count"], "seleccion": ["selection"],
    "filas": ["rows"], "cancelar": ["cancel"], "activacion": ["activate", "activation"],
    "inactivar": ["deactivate", "inactive"], "reemplazar": ["replace"], "riesgo": ["risk"],
    "onboarding": ["onboarding"], "monto": ["amount"], "minimo": ["min", "minimum"],
    "maximo": ["max", "maximum"], "iva": ["iva", "tax"],
    "medio": ["method"], "medios": ["method"],
    "modal": ["modal", "dialog"], "pantalla": ["page", "screen", "view"], "vista": ["view", "page"],
    "componente": ["component"], "formulario": ["form"], "tab": ["tab"], "pestana": ["tab"],
}

# General Spanish→English vocabulary of software and business (not of one project: of the
# language). Without it, in a PHP project "expediente", "cirugía", "estatus", "documento requerido"
# were searched in Spanish in code written in English (0/7 tasks, Nov 27).
for _k, _v in {
    "editar": ["edit", "update"], "edita": ["edit", "update"], "expediente": ["record", "file", "case"],
    "expedientes": ["record", "case"], "pagador": ["payer", "payable"], "pagadores": ["payer"],
    "cirugia": ["surgery"], "cirugias": ["surgery"], "estatus": ["status"], "estado": ["status", "state"],
    "estados": ["status", "state"], "secundario": ["secondary"], "primario": ["primary"],
    "subir": ["upload", "attach"], "subio": ["upload", "attach"], "sube": ["upload"], "subida": ["upload"],
    "documento": ["document", "media"], "documentos": ["document", "media"], "requerido": ["required"],
    "requeridos": ["required"], "proveedores": ["supplier", "provider", "vendor"],
    "listado": ["index", "list"], "lista": ["list", "index"], "envio": ["send", "sending", "shipment", "shipping", "delivery", "notification"],
    "pedido": ["order"], "pedidos": ["order"], "detalle": ["detail"],
    "enviar": ["send", "notify"], "correo": ["mail", "email", "notification"], "correos": ["mail", "email"],
    "falla": ["fail", "failure", "error", "exception"], "fallo": ["fail", "failure", "error"],
    "save": ["save", "store"], "validez": ["valid", "validity", "validation"], "valido": ["valid"],
    # General operation verbs: the ES/EN forms of ONE act reach the same EN
    # identifiers through the EXISTING glossary and form normalization. The
    # participial state `guardado`/`guardada` is deliberately NOT a stop word:
    # it stays a queryable field/state and its lexical `save` variant does not,
    # by itself, assert a write act. No project jargon (`template`, `manager`,
    # `importnotes`) is an equivalent. No new mechanism or ranking signal.
    "guardar": ["save", "store"], "guarda": ["save", "store"],
    "validar": ["validation", "validate"],
    "persistir": ["persist", "save", "store"], "persiste": ["persist", "save", "store"],
    "persist": ["persist", "save", "store"],
    "cambia": ["change", "update"], "eliminar": ["delete", "destroy", "remove"], "borrar": ["delete", "destroy"],
    "boton": ["button"], "usuario": ["user"], "usuarios": ["user"], "permiso": ["permission", "policy", "can"],
    "permisos": ["permission", "policy", "can"], "rol": ["role"], "roles": ["role"], "pago": ["payment"],
    "pagos": ["payment"], "pendiente": ["pending"], "pendientes": ["pending"], "factura": ["invoice"],
    "facturas": ["invoice"], "facturado": ["billed", "invoiced"], "notificacion": ["notification", "notify"],
    "paciente": ["patient"], "pacientes": ["patient"], "medico": ["doctor", "physician"],
    "aseguradora": ["insurance", "payer"], "seguro": ["insurance"], "reporte": ["report"], "reportes": ["report"],
    "archivo": ["file", "media"], "archivos": ["file", "media"], "adjuntar": ["attach"], "adjunto": ["attachment"],
    "cita": ["appointment"], "citas": ["appointment"], "buscar": ["search", "find"], "busqueda": ["search"],
    "filtro": ["filter"], "filtros": ["filter"], "fecha": ["date"], "fechas": ["date"], "monto": ["amount"],
    "montos": ["amount"], "ver": ["view", "show"], "mostrar": ["show", "visible", "display"],
    "aparece": ["show", "visible"], "aparecen": ["show", "visible"], "pantalla": ["page", "screen", "view"],
    "registro": ["record", "log", "register"], "registros": ["record", "log"], "historial": ["history", "log"],
    "tenant": ["tenant", "scope"], "inquilino": ["tenant"], "empresa": ["company", "tenant"],
    "programador": ["schedule", "scheduler", "cron"], "politica": ["policy"], "politicas": ["policy"],
    "aislamiento": ["scope", "tenant"], "oyente": ["listener"], "oyentes": ["listener"], "trabajo": ["job"],
    "cola": ["queue", "job"], "evento": ["event"], "eventos": ["event"],
}.items():
    GLOSSARY_ES_EN[_k] = list(dict.fromkeys(GLOSSARY_ES_EN.get(_k, []) + _v))
# Common words of any app's interface (generic vocabulary, nothing about one project). Measured:
# "libreta", "portapapeles" and "papelera" showed up as absent from the code that names them
# notebook, clipboard and trash.
GLOSSARY_ES_EN.update({
    "libreta": ["notebook"], "libretas": ["notebook"], "cuaderno": ["notebook"], "cuadernos": ["notebook"],
    "portapapeles": ["clipboard"], "copiar": ["copy", "clipboard"], "pegar": ["paste"],
    "mover": ["move"], "papelera": ["trash", "bin"], "archivar": ["archive", "archived"],
    "archivada": ["archived", "archive"], "archivadas": ["archived", "archive"], "imprimir": ["print"],
    "contenido": ["content"], "etiqueta": ["tag", "label"], "etiquetas": ["tag", "label"],
    "plantilla": ["template"], "plantillas": ["template"], "recordatorio": ["reminder"],
    "recordatorios": ["reminder"], "fijar": ["pin", "pinned"], "fijada": ["pinned", "pin"],
    "fijadas": ["pinned", "pin"], "favorito": ["favorite"], "favorita": ["favorite"], "favoritas": ["favorite"],
    "buscar": ["search", "find"], "busqueda": ["search"], "filtro": ["filter"], "filtrar": ["filter"],
    "ordenar": ["sort", "order"], "exportar": ["export"], "importar": ["import"], "descargar": ["download"],
    "subir": ["upload"], "adjunto": ["attachment"], "adjuntos": ["attachment"], "historial": ["history"],
    "version": ["version"], "versiones": ["version"], "tarea": ["task"], "tareas": ["task", "todo"],
    "nota": ["note"], "notas": ["note"], "boton": ["button"], "tarjeta": ["card"], "lista": ["list"], "editor": ["editor"],
    "contador": ["count", "counter"], "cuantas": ["count"], "cuantos": ["count"],
    "duplicar": ["duplicate", "copy"], "restaurar": ["restore"], "borrar": ["delete", "remove"],
    "eliminar": ["delete", "remove"], "vaciar": ["empty", "clear"], "masivo": ["bulk"], "masiva": ["bulk"],
})
# General business/CRUD vocabulary ES->EN (any project, any file): rejection, approval,
# cancellation, creation/update/deletion and common finance terms. `crear` and `actualizar`
# are already `_STOP`, and existing keys are merged, never duplicated.
for _k, _v in {
    "rechazo": ["reject", "rejected", "rejection"], "rechazar": ["reject", "rejected", "rejection"],
    "rechazado": ["reject", "rejected", "rejection"],
    "aprobacion": ["approve", "approved", "approval"], "aprobar": ["approve", "approved", "approval"],
    "aprobado": ["approve", "approved", "approval"],
    "cancelacion": ["cancel", "cancelled", "canceled"], "cancelado": ["cancel", "cancelled", "canceled"],
    "creacion": ["create"], "actualizacion": ["update"], "eliminacion": ["delete", "remove"],
    "pagar": ["payment", "pay"], "sucursal": ["branch"], "prestamo": ["loan"],
    "transferencia": ["transfer"],
}.items():
    GLOSSARY_ES_EN[_k] = list(dict.fromkeys(GLOSSARY_ES_EN.get(_k, []) + _v))
GLOSSARY_ES_EN["proveedor"] = list(dict.fromkeys(GLOSSARY_ES_EN.get("proveedor", []) + ["supplier", "provider", "vendor"]))

_STOP = {"el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al", "a", "en", "y", "o", "que", "con", "sin", "por", "para", "se", "su", "sus", "lo", "es", "son", "the", "of", "to", "and", "or", "in", "on", "for", "with", "from", "by", "is", "are", "be", "this", "that", "it", "as", "at", "an", "agregar", "anadir", "crear", "actualizar", "permitir", "cambiar", "nuevo", "nueva", "nuevos", "nuevas", "hacer", "debe", "deberia", "puede", "poder", "solo", "cada", "todo", "toda", "todos", "donde", "cuando", "como", "mas", "menos", "ya", "hoy", "otro", "otros", "otra", "queda", "quedan", "mal", "bien", "aunque", "veces", "vez", "siempre", "nunca", "algo", "antes", "ahora", "hacia", "hacian", "hace", "hacen", "hizo", "compararlo", "comparar", "compara", "comparacion", "comparalo", "diferencia", "diferencias", "versus", "frente", "cual", "cuales", "asi", "manera", "desde", "hasta", "entre", "sobre", "tal", "caso", "ejemplo", "ie", "etc", "no", "si", "ni", "muy", "mismo", "misma", "solos", "sola", "mismos", "este", "esta", "estos", "estas", "ese", "esa", "esos", "esas", "aqui", "alli", "ahi", "tambien", "contrarrestar", "automaticamente", "automatico", "partir", "dentro", "fuera", "segun", "mientras", "luego", "tener", "tiene", "tienen", "tenga", "tengan", "deben", "deberan", "deberian", "haber", "hay", "ser", "sea", "sean", "estar", "estan", "esten", "despues", "usar", "usando", "necesita", "necesitan", "pudo", "pudieron", "saber", "sabia", "eso", "vuelva", "vuelve", "volver", "pasar", "add", "create", "update", "change", "new", "make", "allow", "should", "must"}

# English function words: as concepts they matched unrelated names and diluted coverage.
_STOP |= {"can", "cannot", "only", "once", "when", "whenever", "while", "more", "less", "than", "least", "most",
          "been", "being", "was", "were", "has", "have", "had", "their", "them", "they", "who", "what", "how",
          "why", "our", "your", "same", "also", "then", "else", "not", "after", "before", "upon", "its", "are",
          "may", "might", "could", "would", "will", "shall", "but", "very", "just", "each", "every"}

# Task verbs that do not identify a domain: they weigh little against the nouns.
_GENERIC_VERBS = {"calcular", "conectar", "modificar",
                     "eliminar", "limpiar", "configurar", "desplegar", "usar",
                     "save", "cargar", "filtro", "filtrar", "boton", "servicio", "endpoints", "faltantes"}

# Words that name the SHAPE of the work, not a concept of the task. Mapped to symbols they
# filled "Dónde vive cada concepto" with lines like "botón → NotebookView, NoteTaskList…"
# (measured on an internal notes project). They still score retrieval; they just do not get a glossary line.
_CONCEPT_NOISE = {
    "src", "tsx", "ts", "jsx", "js", "props", "void", "boolean", "string", "number",
    "array", "interface", "type", "componente", "componentes", "estado", "estados",
    "valor", "valores", "lista", "listas", "cliente", "clientes", "funcion", "funciones",
    "metodo", "metodos", "clase", "clases", "fichero", "ficheros", "archivo", "archivos",
    "codigo", "run", "build", "default", "ejemplo", "aparecen", "actual", "resto",
    "todas", "vaciar", "null", "get", "server", "repo", "and", "where", "check",
    "coalesce", "select", "join", "mide", "nada", "resuelve",
}

_TECH = {
    "postgres": r"typeorm|\bpg\b|postgres|DataSource",
    "reader/writer": r"replication|slaves|readerHost|DB_READ|replica",
    "redis": r"redis|ioredis|cache-manager|CacheModule",
    "mongo": r"mongoose|MongooseModule|@Schema\(|mongodb",
    "cognito": r"cognito|Cognito",
    "s3": r"\bS3\b|S3Client|@aws-sdk/client-s3|putObject|s3\.",
    "sqs": r"\bSQS\b|SQSClient|sqs",
    "cookie": r"cookie|Cookie|setCookie|fastify-cookie|@fastify/cookie",
    "logs a fichero": r"filename\s*:|DailyRotateFile|transports\.File|infoFile|errorFile",
    "stripe": r"stripe|Stripe",
    "cloudfront": r"cloudfront|CloudFront",
    "route53": r"route53|Route53",
}
_TECH_IN_TASK = {
    "postgres": r"postgres|psql|rds|aurora|base de datos|\bdb\b",
    "reader/writer": r"reader|writer|replica|lectura.*escritura",
    "redis": r"redis|\bcache\b",
    "mongo": r"mongo",
    "cognito": r"cognito",
    "s3": r"\bs3\b|bucket",
    "sqs": r"\bsqs\b|cola",
    "cookie": r"cookie",
    "logs a fichero": r"\blogs?\b|logrotate",
    "stripe": r"stripe",
    "cloudfront": r"cloudfront|cloudfont|cdn",
    "route53": r"route ?53|dns|hosted zone",
}


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _partes(ident: str) -> list[str]:
    out = []
    for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", ident):
        p = p.lower()
        if len(p) > 1:
            out.append(p)
            if len(p) > 3 and p.endswith("s") and not p.endswith("ss"):
                out.append(p[:-1])  # ranks -> rank, players -> player
            if len(p) > 5 and p.endswith("ed"):
                # Uploaded -> upload, Billed -> bill(ed): the participle in an
                # event/listener name (`RequiredDocumentUploaded`) did not match "subir"->upload.
                out.append(p[:-1] if p[-3] == "e" else p[:-2])
                out.append(p[:-2])
            if len(p) > 5 and p.endswith("ing"):
                out.append(p[:-3])  # processing -> process
    return out


def _glossary_key(base: str) -> str | None:
    """The glossary entry for a conjugated/plural form: activan -> activar."""
    if base in GLOSSARY_ES_EN:
        return base
    # Verb forms: activan/activa/activó -> activar, venden -> vender.
    for suf in ("aron", "ieron", "an", "en", "a", "e", "o", "as", "es", "ado", "ido", "ada", "ida"):
        if base.endswith(suf) and len(base) - len(suf) >= 3:
            raiz = base[: -len(suf)]
            for inf in ("ar", "er", "ir"):
                if raiz + inf in GLOSSARY_ES_EN:
                    return raiz + inf
    # Only a 6-letter prefix: with 5, "contenido" became "conteo" and "archivadas" became "archivo".
    for n in (6,):
        if len(base) > n:
            hits = [k for k in GLOSSARY_ES_EN if k[:n] == base[:n]]
            if len({tuple(GLOSSARY_ES_EN[k]) for k in hits}) == 1:
                return hits[0]
    return None


def terminos(task: str) -> dict[str, list[str]]:
    """{task term: [variants to search]} (glossary English included)."""
    out: dict[str, list[str]] = {}
    # Compound words written apart ("power ups", "tap to phone") are joined so they
    # can also be searched as an identifier; their translation is learned by the index (_alias_del_indice).
    # "orders in the panel" is a preposition, not a compound: a plural before it or a
    # determiner after it keeps the words apart.
    texto = re.sub(r"(?i)\b([a-z]{2,}[a-rt-z])[\s-]+(ups?|ins?|outs?)\b"
                   r"(?!\s+(?:the|an?|each|every|all|any|this|that|these|those|its|our|your|their)\b)",
                   r"\1\2", task or "")
    # A qualifier names the SHAPE of a value, not a domain concept. "media por
    # defecto" (EN "medium by default") must not seed `defecto`/`default` as a
    # term: the UI label "Cuaderno por defecto" would then teach `_index_alias`
    # the alias `template` and crown template symbols for a priority task. The
    # match is PHRASE-SCOPED to the two demonstrated modifier contexts only:
    # `por defecto` / `by default`. A standalone `default` (identifier,
    # `default.ts`, `default-export`, the English domain word) and a standalone
    # `defecto`/`defectos` ("gestionar defectos") stay intact. No phrase list.
    texto = re.sub(r"(?i)\b(?:por\s+defecto|by\s+default)\b", " ", texto)
    for tok in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ_][\wÁÉÍÓÚÜÑáéíóúüñ]{2,}", texto):
        base = _strip_accents(tok).lower()
        if base in _STOP:
            continue
        clave = _glossary_key(base)
        if clave and clave != base:
            base = clave
        variantes = {base}
        variantes.update(GLOSSARY_ES_EN.get(base, []))
        if base.endswith("s") and base[:-1] in GLOSSARY_ES_EN:
            variantes.update(GLOSSARY_ES_EN[base[:-1]])
        # General ES→EN morphology of -ción/-ciones: transaccion -> transaction,
        # configuraciones -> configurations (no per-word dictionary entry needed).
        if base.endswith("ciones") and len(base) > 7:
            variantes.add(base[:-6] + "tions")
        elif base.endswith("cion") and len(base) > 5:
            variantes.add(base[:-4] + "tion")
        # English participles name the same act as the method: refunded -> refundOrder.
        elif clave is None and re.fullmatch(r"[a-z]{3,}(?:ed|ing)", base) and len(base) > 6:
            stem = base[:-2] if base.endswith("ed") else base[:-3]
            variantes.update({stem, stem + "e"})
            if stem[-1] == stem[-2]:
                variantes.add(stem[:-1])  # cancelled -> cancel
        if re.search(r"[a-z][A-Z]|_", tok):  # identificador literal en la tarea
            variantes.update(_partes(tok))
            variantes.add(tok)
        variantes = {v for v in variantes if len(v) >= 3 and v not in _STOP}
        if variantes:
            out.setdefault(base, sorted(variantes, key=len, reverse=True))
    # An ENUMERATION ("Visa, Mastercard, Diners and Amex"; "A, B and C") is ONE concept: counted
    # separately, a form that only lists the items won on coverage. It is detected by the
    # shape of the sentence (3+ proper nouns separated by commas and "and/or"), not by a fixed
    # list of brands: it works for any domain.
    for me in re.finditer(r"((?:\b[A-Z][\w-]*,\s+){2,}[A-Z][\w-]*,?\s+(?:y|o|e|u)\s+[A-Z][\w-]*)", texto):
        items = [_strip_accents(x).lower() for x in re.findall(r"[A-Z][\w-]*", me.group(1))]
        items = [x for x in items if x in out]
        if len(items) < 3:
            continue
        previo = re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{3,}", texto[:me.start()])
        destino = _strip_accents(previo[-1]).lower() if previo and _strip_accents(previo[-1]).lower() in out else items[0]
        unidas = set(out.get(destino, []))
        for b in items:
            if b != destino:
                unidas.update(out.pop(b, []))
        out[destino] = sorted(unidas, key=len, reverse=True)
    # "Tap to Phone" is one name, not two concepts.
    if "tap" in out and "phone" in out:
        out.pop("phone"); out["tap"] = ["taptophone", "tap", "phone"]
    # Term contained in another ("pos" is already in "datafono"): counted once.
    for b in list(out):
        if any(o != b and b in out and set(out[b]) < set(out[o]) for o in out):
            out.pop(b)
    return out


def _table_model(d: dict, tabla: str) -> str | None:
    """Eloquent model of a table by convention (`record_required_document` ->
    `app/Models/RecordRequiredDocument.php`) or by a declared `$table = 'x'`."""
    t = tabla.lower()
    base = t[:-3] + "y" if t.endswith("ies") else (t[:-1] if t.endswith("s") and not t.endswith("ss") else t)
    modelo = "".join(x.capitalize() for x in base.split("_"))
    for c in d.get("codigo", []):
        if c["path"].endswith(f"/Models/{modelo}.php"):
            return c["path"]
    for c in d.get("codigo", []):
        if "/Models/" in c["path"] and re.search(rf"\$table\s*=\s*['\"]{re.escape(tabla)}['\"]", c["body"]):
            return c["path"]
    return None


def _table_observers(d: dict, tabla: str) -> list[str]:
    """Eloquent observer of that table's model (`invoices` -> `InvoiceObserver.php`)."""
    base = tabla.lower().rstrip("s")
    if tabla.lower().endswith("ies"):
        base = tabla.lower()[:-3] + "y"
    modelo = "".join(x.capitalize() for x in base.split("_"))
    return sorted({c["path"] for c in d.get("codigo", []) if c["path"].endswith(f"/{modelo}Observer.php")})


def _lectores(d: dict, tabla: str, excluir: str) -> list[str]:
    """Who READS a table. The index only records writes (DB_IMPACT); reads are
    derived from whoever uses the ENTITY: `Repository<X>`, `getRepository(X)`,
    a query builder over X. And one hop further: who calls that reader (the
    queue processor that consumes the configuration, a real task)."""
    ent = next((b["path"] for b in d["bd"] if b["kind"] == "DB_SCHEMA" and tabla in b["tables"]), None)
    if not ent:
        return []
    cls = None
    for c in d["codigo"]:
        if c["path"] == ent:
            m = re.search(r"class\s+(\w+)", c["body"])
            if m:
                cls = m.group(1)
                break
    if not cls:
        return []
    escritores = {b["method"] for b in d["bd"] if tabla in b["tables"] and b["kind"] != "DB_SCHEMA"}
    rx_uso = re.compile(r"(Repository<\s*%s\s*>|getRepository\(\s*%s\b|\(\s*%s\s*,|from\(\s*%s\b|%s::class)"
                        % ((re.escape(cls),) * 5))
    rx_nom = re.compile(r"^\s*(?:public|private|protected|static|async|\s)*(?:function\s+)?([a-zA-Z_]\w*)\s*\(", re.MULTILINE)
    # Whole file tied to the entity: `class XRepository extends Repository<X>`,
    # `@EntityRepository(X)`, `@InjectRepository(X)`: its methods do not name it.
    rx_fich = re.compile(r"(extends\s+Repository<\s*%s\s*>|EntityRepository\(\s*%s\b|InjectRepository\(\s*%s\b)"
                         % ((re.escape(cls),) * 3))
    ligados = {c["path"] for c in d["codigo"] if rx_fich.search(c["body"])}
    res, nombres = [], []
    for c in d["codigo"]:
        if c["path"] == ent or "/entities/" in c["path"] or ".spec." in c["path"]:
            continue
        cuerpo = c["body"]
        if c["path"] not in ligados and not rx_uso.search(cuerpo) and not re.search(rf"\b{re.escape(cls)}\b", cuerpo):
            continue
        if not re.search(r"\b(find\w*|createQueryBuilder|getMany|getOne|query|select|where)\b", cuerpo):
            continue
        m = rx_nom.search(cuerpo)
        n = m.group(1) if m else None
        if not n or n in escritores or n == excluir or n in ("constructor", "if", "for"):
            continue
        res.append(f"`{n}` (`{c['path']}:{c['line']}`)")
        nombres.append((n, c["path"]))
    for n, pth in nombres[:6]:
        for ll in callers(d, n, pth)[:2]:
            res.append(f"⬆️ vía `{n}`: `{ll}`")
    return list(dict.fromkeys(res))


def _home_route(llamada: str, ruta: str) -> bool:
    """`/api/client/payment/` (+ concatenated id) matches `/api/client/payment/{id}`."""
    a = [x for x in llamada.split("?")[0].strip("/").split("/")]
    b = [x for x in ruta.strip("/").split("/")]
    if llamada.endswith("/") and len(b) == len(a) + 1:
        a = a + ["\0"]          # id concatenated in the front: matches only a parameter
    if len(a) != len(b):
        return False
    return all(y.startswith(("{", ":")) if x == "\0" else
               (x == y or y.startswith(("{", ":")) or x.startswith(("{", ":", "$")))
               for x, y in zip(a, b))




# ── Index loading per project (latest branch), with a short cache ─────────
_CACHE: dict[str, tuple[float, dict]] = {}


_RX_MOUNT = re.compile(r"\b\w+\.use\(\s*['\"`](/[^'\"`]*)['\"`]\s*,\s*(?:[\w.]+\s*,\s*)*(\w+)\s*\)")


def _prefix_mounted_routes(rutas: list[dict], codigo: list[dict]) -> None:
    """Express/Koa routers are written relative to where they are mounted:
    `app.use('/api/notes', notesRouter)` makes `GET /:id` of notes.routes.ts `GET /api/notes/:id`.
    Without the prefix a route could not be matched with the frontend call that uses it."""
    montajes: dict[str, str] = {}
    for c in codigo:
        for m in _RX_MOUNT.finditer(c["body"]):
            base = re.sub(r"(Router|Routes|Routing|Controller|Api)$", "", m.group(2), flags=re.IGNORECASE).lower()
            if base:
                montajes.setdefault(base, m.group(1).rstrip("/"))
    if not montajes:
        return
    for r in rutas:
        stem = r["path"].rsplit("/", 1)[-1].split(".")[0].lower().replace("-", "")
        pref = montajes.get(stem)
        if pref and not r["route"].startswith(pref):
            r["route_local"] = r["route"]
            r["route"] = pref + ("" if r["route"] == "/" else r["route"])


# A ``ROUTES:`` contract joins items with ``"; "``, but the verbatim route
# source after ``::`` may contain that separator (``res.json('x; y')``) and
# call-like text. The ``ROUTES: N endpoints`` enumerator counts the renderer's
# real items, so a head-shaped string inside a literal makes heads > N: that
# mismatch is detectable ambiguity, not a route. The renderer appends ONE
# ``-> name, name`` suffix after the literal and an optional ``  // comment``
# after that; an arrow that only lives in a ``//`` comment is not a suffix.
# This reader stays inside that one format: no general-language parser, no
# name whitelist, no new field, no ranking change.
_ROUTE_HEAD_RE = re.compile(
    r"(?:(?<=;\s)|(?<=\|\s))\b(GET|POST|PUT|PATCH|DELETE)\s+(\S+)\s+en\s+(\S+?):(\d+)(?=\s|;|$)")
_ROUTE_COUNT_RE = re.compile(r"^ROUTES:\s*(\d+)\s+endpoints\b")
# The renderer's own comment delimiter is ``  // `` (two or more spaces, after
# the call suffix); a ``//`` written inside the literal is a different token.
_ROUTE_RENDER_COMMENT_RE = re.compile(r"\s{2,}//[^\n]*$")
_ROUTE_CALLS_RE = re.compile(
    r"\s+->\s+([\w.$]+(?:\s*,\s*[\w.$]+)*)\s*$")


def _routes_warn(es: str, en: str) -> None:
    """The existing ``⚠️`` stderr convention: declare non-recovery, never guess.

    One line carries both languages so it applies to either output language
    without a new i18n entry, field, tool or workflow.
    """
    print(f"⚠️ [ROUTES] {es} / {en}", file=sys.stderr)


def _parse_routes_contract(txt: str, avisos: list[str] | None = None) -> list[dict]:
    """Read the route items of one ``ROUTES:`` contract, in declaration order.

    Keeps verb, route, file:line and the renderer's ``->`` call suffix of each
    item; the ``::`` literal and its inline ``//`` text stay in ``raw``. The
    legacy format is ambiguous without escaping: when the enumerator disagrees
    with the heads, or an arrow only lives in a comment, this refuses to guess —
    the contract is rejected, or the known route is kept with empty handlers.
    The uncertainty is logged to stderr (a log, not the source of truth) and,
    in canonical Spanish, recorded in ``avisos`` so ``load_state`` carries it as
    provenance to the final guide — cold and cached. The i18n layer renders that
    note in the configured language. No new route field, no ranking change.
    """
    heads = list(_ROUTE_HEAD_RE.finditer(txt))
    count = _ROUTE_COUNT_RE.match(txt)
    if count and len(heads) > int(count.group(1)):
        es = (f"contrato ambiguo: no se recuperaron rutas "
              f"(enumerador={count.group(1)}, heads={len(heads)}); no se inventan ítems")
        _routes_warn(
            es,
            f"ambiguous contract: routes not recovered "
            f"(enumerator={count.group(1)}, heads={len(heads)}); no items guessed")
        if avisos is not None:
            avisos.append(es)
        return []
    rutas = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(txt)
        tail = txt[m.end():end]
        if i + 1 < len(heads):
            tail = tail.rstrip()
            if tail.endswith(";"):
                tail = tail[:-1].rstrip()
        payload = re.sub(r"^\s*::\s*", "", tail)
        clean = re.sub(r"\s*\[[^\]]+\]\s*$", "", payload)
        clean = _ROUTE_RENDER_COMMENT_RE.sub("", clean)
        mc = _ROUTE_CALLS_RE.search(clean)
        calls = [h.strip() for h in mc.group(1).split(",") if h.strip()] if mc else []
        if calls and re.search(r"\s//", clean[:mc.start()]):
            # An inline `//` before the arrow means the arrow may belong to a
            # comment instead of the renderer's suffix. Keep the known route
            # with no guessed handler; the comment stays in `raw`.
            es = f"anotación incierta en {m.group(3)}:{m.group(4)}: handler no recuperado"
            _routes_warn(
                es,
                f"uncertain annotation at {m.group(3)}:{m.group(4)}: handler not recovered")
            if avisos is not None:
                avisos.append(es)
            calls = []
        rutas.append({"verb": m.group(1), "route": m.group(2), "path": m.group(3),
                      "line": int(m.group(4)), "handlers": [h.split(".")[-1] for h in calls],
                      # Qualified class when the annotation names one (Laravel
                      # `Ctrl.method`): two controllers with a `list` differ.
                      "clases": [h.rsplit(".", 1)[0].rsplit(".", 1)[-1] for h in calls if "." in h],
                      "raw": payload[:120]})
    return rutas


def load_state(table, project: str) -> dict:
    hit = _CACHE.get(project)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    if not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return {}
    filas = (table.search().where(f"project = '{project}'").limit(400000)
             .select(["path", "type", "text", "branch", "indexed_at"]).to_list())
    if not filas:
        data = {"project": project, "vacio": True, "rutas_avisos": []}
        _CACHE[project] = (time.time(), data)
        return data
    rama = max(filas, key=lambda r: r.get("indexed_at") or "")["branch"]
    filas = [f for f in filas if f["branch"] == rama]
    metodos, rutas, bd, cruces, tests, codigo, conv = [], [], [], [], {}, [], ""
    # Ephemeral provenance: a rejected/uncertain ROUTES contract is not an empty
    # index. The canonical ES notes are carried to `sections()` and the final
    # guide; stderr stays only a log. No new index schema, no persisted field.
    avisos_rutas: list[str] = []
    ctor: dict[str, tuple[str, str]] = {}
    ident: list[str] = []
    eventos: list[dict] = []
    for f in filas:
        t, txt, path = f["type"], f["text"] or "", f["path"]
        # Events and queues (V11.9.125): who EMITS and who LISTENS to each event. In Laravel
        # the controller -> event -> listeners chain is the real flow (a PHP project: upload
        # document -> RequiredDocumentUploaded -> notification + secondary status).
        for me in re.finditer(r"(?m)^(?:EVENT|QUEUE): (EMIT|DISPATCH|LISTEN|HANDLE|CONSUME) '?([\w.\\]+)'? "
                              r"(?:FROM|BY) ([\w.]+)[^\[\n]*\[([^\]]+)\]", txt):
            eventos.append({"kind": "emit" if me.group(1) in ("EMIT", "DISPATCH") else "listen",
                            "event": me.group(2).split("\\")[-1], "who": me.group(3).split(".")[-1]
                            if me.group(1) in ("EMIT", "DISPATCH") else me.group(3), "path": me.group(4)})
        if t == "contract":
            if txt.startswith("CONTRACT: Method "):
                m = re.match(r"CONTRACT: Method (\w+)\((.*?)\)(?: -> (.*?))? in (\S+) \[", txt, re.DOTALL)
                if m and m.group(1) == "constructor":
                    ctor.setdefault(m.group(4), (m.group(2), path))
                if m and m.group(1) != "constructor":
                    metodos.append({"name": m.group(1), "params": m.group(2)[:160], "ret": m.group(3) or "",
                                    "cls": m.group(4), "path": path})
            elif txt.startswith("CONTRACT: "):
                # PHP/Python: "CONTRACT: name(params) [path]" (without "Method"). It was not
                # read before and no method of a Symfony monolith competed by name (a real task).
                m = re.match(r"CONTRACT: (\w+)\((.*?)\)(?:\s*:\s*(\S+))?\s*\[", txt, re.DOTALL)
                if m:
                    cls = path.rsplit("/", 1)[-1].split(".")[0]
                    if m.group(1) in ("__construct", "__init__"):
                        ctor.setdefault(cls, (m.group(2), path))
                    else:
                        metodos.append({"name": m.group(1), "params": m.group(2)[:160], "ret": m.group(3) or "",
                                        "cls": cls, "path": path})
            elif txt.startswith("ROUTES:"):
                rutas.extend(_parse_routes_contract(txt, avisos_rutas))
            elif txt.startswith("TESTS: "):
                mt = re.match(r"TESTS: (\S+) cubierto por (.*)", txt, re.DOTALL)
                if mt:
                    tests[mt.group(1)] = mt.group(2)[:600]
        elif t == "db_impact":
            md = re.match(r"(DB_IMPACT|DB_READ): (\w+) ops=\[([^\]]*)\](?:.*?tables=\[([^\]]*)\])?", txt)
            if md:
                bd.append({"kind": md.group(1), "method": md.group(2), "ops": md.group(3),
                           "tables": [x.strip() for x in (md.group(4) or "").split(",") if x.strip()],
                           "path": path, "raw": txt[:260]})
            ms = re.match(r"DB_SCHEMA: table '(\w+)'", txt)
            if ms:
                bd.append({"kind": "DB_SCHEMA", "method": "", "ops": "", "tables": [ms.group(1)],
                           "path": path, "raw": txt[:2500]})
        elif t == "cross_call":
            mc = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?"
                          r"(?:\s+TO\s+([\w.\-]+))?(?:\s+\[([^\]]+)\])?\s*$", txt)
            if mc:
                cruces.append({"verb": mc.group(1), "route": mc.group(2), "from": mc.group(3),
                               "to": mc.group(4), "file": mc.group(5) or path})
        elif t == "code":
            if path.endswith(("package.json", "composer.json", "pyproject.toml", "main.ts")):
                for mm in re.finditer(r'"(?:name|description)"\s*:\s*"([^"]{3,200})"|'
                                      r"set(?:Title|Description)\(\s*['\"`]([^'\"`]{3,200})|"
                                      r"(?://|\*)\s*([^\n]*\b(?:CMS|Admin|Backoffice|Panel|API)\b[^\n]*)", txt):
                    ident.append((mm.group(1) or mm.group(2) or mm.group(3) or "").strip())
            ml = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n", txt)
            codigo.append({"path": path, "line": int(ml.group(1)) if ml else 1,
                           "body": txt[ml.end():] if ml else txt})
        elif t == "conventions":
            conv = txt
    _prefix_mounted_routes(rutas, codigo)
    data = {"project": project, "branch": rama, "metodos": metodos, "rutas": rutas, "bd": bd,
            "cruces": cruces, "tests": tests, "codigo": codigo, "conv": conv, "ctor": ctor,
            "rutas_avisos": avisos_rutas,
            "identidad": list(dict.fromkeys(x for x in ident if x))[:8],
            "eventos": [dict(x) for x in {(e["kind"], e["event"], e["who"], e["path"]): e for e in eventos}.values()]}
    _CACHE[project] = (time.time(), data)
    return data


# ── Scoring symbols against the task ──────────────────────────────────────
def _layer(path: str) -> str:
    try:
        import implementation_plan
        return implementation_plan.route_layer(path)
    except Exception:  # noqa: BLE001 — optional module: no layer when absent
        return ""


def _coverage_factor(hits: set[str], peso_cov: dict[str, float]) -> float:
    """Multiplier for covering distinct task concepts, weighting rare ones more.

    `cov` sums the squared rarity ratio of each covered concept (1 for a single
    concept), so it grows with both breadth and rarity. Up to two concepts it
    keeps the original linear weight; beyond that, extra breadth/rarity
    compounds cubically so it dominates a high base score from repetition.
    """
    if not hits:
        return 1.0
    pesos = [peso_cov.get(b) or 1.0 for b in hits]
    min_w = min(pesos)
    cov = sum((w / min_w) ** 2 for w in pesos)
    if cov <= 1:
        return 1.0
    base = 1 + 0.25 * (cov - 1)
    if cov <= 2:
        return base
    # Past two concepts, extra breadth/rarity compounds cubically instead of
    # adding a small linear bonus that a high base score can overwhelm.
    return base * (cov / 2) ** 3


def _score(tokens: set[str], texto_ruta: str, terms: dict[str, list[str]],
           weights: dict[str, float] | None = None) -> tuple[float, list[str]]:
    score, hits = 0.0, []
    junto = re.sub(r"[^a-z]", "", texto_ruta.lower())
    for base, variantes in terms.items():
        mejor = 0.0
        for v in variantes:
            # "NotFound" is the OPPOSITE of "venta presente": it does not count.
            if f"not{v}" in junto or f"non{v}" in junto:
                continue
            if v in tokens:
                mejor = max(mejor, 3.0)
            elif len(v) >= 5 and v in texto_ruta:
                mejor = max(mejor, 1.5)
        if mejor:
            if weights:
                mejor *= weights.get(base) or 1.0
            score += mejor * (0.4 if base in _GENERIC_VERBS else 1.0)
            hits.append(base)
    return score, hits


_ALIAS_CACHE: dict[tuple[str, str], list[str]] = {}


def _index_alias(d: dict, base: str) -> list[str]:
    """How THIS project names a business term, learned from its own code.

    If the task's word appears literally in texts or comments ("Power Ups" in a
    Swagger description, a UI label), the identifiers on those same lines are
    its name in the code (`consumable`). It replaces the hand-written glossary for a
    specific project: every user has their own jargon and the RAG derives it from their index."""
    k = (d.get("project", ""), base)
    if k in _ALIAS_CACHE:
        return _ALIAS_CACHE[k]
    if len(base) < 4:
        return []
    rx_lit = re.compile(r"(?i)" + r"[\s_-]?".join(list(base.rstrip("s"))) + r"s?\b")
    # The signal is the PATH of the files where it appears (module, class, migration):
    # `modules/items/use-item.dto.ts`, `AddItemCategories`. The loose
    # words around it (`scout`, `league`) are noise.
    genericas = {"src", "app", "modules", "module", "dto", "dtos", "migrations", "migration", "services",
                 "service", "controllers", "controller", "infrastructure", "domain", "application",
                 "exceptions", "exception", "entities", "entity", "models", "model", "http", "api",
                 "components", "pages", "resources", "views", "tests", "test", "spec", "index", "shared",
                 "common", "utils", "helpers", "types", "interfaces", "config", "database", "lib",
                 "repository", "repositories", "add", "create", "update", "remove", "drop", "table",
                 "resource", "component", "providers", "provider", "listeners", "events",
                 "notifications", "jobs", "console", "commands", "requests", "request", "store", "show",
                 "edit", "list", "form", "modal", "page", "layout", "assets", "nova", "js", "vue", "php", "ts"}
    # Application-tier folders are architecture, not this project's name for a
    # business concept: a UI literal under `src/client/` taught `notas`, `media`
    # and `valida` the same alias `client`, inflating their coverage with code
    # that is not about them. They join the existing genericas filter ONLY as a
    # tier directory (first segment, or right under `src`/`app`); a file name or
    # a nested domain folder (`src/domain/client/`) keeps its genuine
    # Client/Customer identifier. No global `_STOP` entry, no ranking change.
    capas = {"client", "server", "frontend", "backend"}
    raices = {"src", "app"}
    por_parte: dict[str, set] = {}
    ficheros = set()
    for c in d.get("codigo", []):
        # `terminos()` strips accents from the task, but the code writes
        # "transacción"/"sincronización". Comparing raw bodies made every
        # accented UI label invisible to this dynamic alias and forced the
        # hand-written glossary to carry every Spanish word.
        if not rx_lit.search(_strip_accents(c["body"] or "")):
            continue
        ficheros.add(c["path"])
        segmentos = c["path"].split("/")
        for i, seg in enumerate(segmentos):
            es_capa = i + 1 < len(segmentos) and (i == 0 or segmentos[i - 1].lower() in raices)
            for pieza in re.split(r"[/.]", seg):
                for parte in set(_partes(pieza)) | {pieza.lower()}:
                    if es_capa and parte in capas:
                        continue
                    if len(parte) > 3 and parte not in genericas and parte not in _STOP and not parte.isdigit() \
                            and not rx_lit.fullmatch(parte):
                        por_parte.setdefault(parte, set()).add(c["path"])
    alias = []
    if ficheros:
        # A UI string ("Sincronizando 1 transacción...") normally lives in ONE
        # component. Requiring 2+ files made that clue useless: the agent read
        # it from a screenshot, gave it to the RAG, and the resolver still
        # pointed at unrelated code. With one file the path itself is the
        # evidence, so take its parts without the 40% majority rule.
        minimo = max(2, -(-len(ficheros) * 2 // 5)) if len(ficheros) >= 2 else 1
        # Prefer the LONGEST distinctive part on ties. With one file, every
        # part has count 1 and "statusbanners" must win over "statu", which
        # points at every status service instead of the banner component.
        cand = sorted(((p_, len(fs)) for p_, fs in por_parte.items() if len(fs) >= minimo),
                      key=lambda kv: (-kv[1], -len(kv[0])))
        alias = [p_ for p_, _ in cand[:2]]
    _ALIAS_CACHE[k] = alias
    return alias


_READ_TASK_RE = re.compile(
    r"\b(show|display|expose|see|view|read|list|render|detail|mostrar|exponer|ver|listar|consultar|obtener|estado|detalle)\b",
    re.IGNORECASE,
)
_READ_NAME_RE = re.compile(r"^(?:get|list|find|fetch|read|query|search)[A-Z_]")


_BARE_READS = {"list", "find", "findAll", "findOne", "findMany", "getAll", "getOne", "getById", "findById", "index", "show"}


def _prefer_read_candidates(cands: list[dict], terms: dict[str, list[str]], task: str) -> list[dict]:
    """A read/display task is served by the GET/LIST method, not by the event/write handler.

    The shipment task named "status" and the event handler `prepareShipmentForPaidOrder`
    contained that word in its body, so it won over `getOrderShipment` even though the
    task asks to show data. Here the read verb and the concept in the NAME decide.
    """
    if not _READ_TASK_RE.search(task or ""):
        # The reverse: a rule or a write is not edited in a bare `list`/`find` accessor.
        for c in cands:
            if c.get("name") in _BARE_READS and not c.get("via"):
                c["score"] = round(float(c.get("score") or 0) * 0.4, 2)
        cands.sort(key=lambda c: -float(c.get("score") or 0))
        return cands
    for c in cands:
        name = c.get("name") or ""
        if _READ_NAME_RE.match(name):
            hits = sum(1 for variants in terms.values()
                       if any(v in name.lower() for v in variants))
            if hits:
                c["score"] = round(float(c.get("score") or 0) + 60.0 * hits, 2)
                c["via"] = (c.get("via") + "; " if c.get("via") else "") + "read task: GET/LIST names the concept"
        elif re.match(r"^(?:prepare|on|handle|mark|create|update|delete|cancel)[A-Z_]", name):
            c["score"] = round(float(c.get("score") or 0) * 0.5, 2)
    cands.sort(key=lambda c: -float(c.get("score") or 0))
    return cands


# ── Operation the task places the change in: "when creating an order" ──────
_OP_FILLER = (r"(?:(?:an?|the|any|each|every|new|un|una|unos|unas|el|la|los|las|cada|nuev[oa]s?|"
              r"existing|existente)\s+)*")
_OP_CLAUSE_EN_RE = re.compile(
    r"\b(?:when|whenever|while|on|upon|before|after)\s+([a-z]{3,})ing\s+" + _OP_FILLER + r"([a-z]{3,})(?:\s+([a-z]{3,}))?")
_OP_CLAUSE_ES_RE = re.compile(
    r"\b(?:al|antes de|despues de|tras|cuando se)\s+([a-z]{2,})\s+" + _OP_FILLER + r"([a-z]{3,})(?:\s+de\s+([a-z]{3,}))?")
_OP_RULE_EN_RE = re.compile(
    r"\b([a-z]{3,})\s+(?:can|cannot|can\s?not|can't|must|may|should|could)\s+(?:only\s+|not\s+|never\s+)*be\s+"
    r"([a-z]{3,})ed\b")
_OP_RULE_ES_RE = re.compile(
    r"\b(?:([a-z]{3,})\s+)?(?:solo|no|unicamente)\s+se\s+(?:puede|pueden|debe|deben|podra)\s+([a-z]{4,}r)\b"
    r"(?:\s+" + _OP_FILLER + r"([a-z]{3,}))?")
_OP_VERBS_ES = (("crea", ("create", "add")), ("cree", ("create", "add")), ("actualiz", ("update",)),
                ("modific", ("update", "edit")), ("edit", ("edit", "update")), ("elimin", ("delete", "remove")),
                ("borr", ("delete", "remove")), ("cancel", ("cancel",)), ("anul", ("cancel", "void")),
                ("guard", ("save",)), ("envi", ("send",)), ("registr", ("register", "create")),
                ("pag", ("pay",)), ("reembols", ("refund",)))


_ROUTE_CHANGE_RE = re.compile(
    r"\b(?:chang|renam|mov|replac|cambi|renombr|muev|reemplaz|modif)\w*\b[^.;\n]{0,40}?"
    r"\b(?:routes?|endpoints?|path|url|rutas?)\b"
    # "change X from GET /a to GET /a/all", "served at GET /a/all instead of GET /a"
    r"|\b(?:chang|renam|mov|replac|switch|cambi|renombr|muev|reemplaz|pas)\w*\b[^.;\n]{0,60}?"
    r"\b(?:from|de|desde)\s+`?(?:(?:GET|POST|PUT|PATCH|DELETE)\s+)?/[\w:{}./\-]*`?\s+(?:to|a|por)\s"
    r"|\b(?:instead\s+of|rather\s+than|en\s+lugar\s+de|en\s+vez\s+de)\s+`?(?:(?:GET|POST|PUT|PATCH|DELETE)\s+)?/",
    re.IGNORECASE)


def _route_symbol(route: dict) -> str:
    """What to call the handler of a route: its name, or the file when it is written inline."""
    return (route.get("handlers") or [route["path"].rsplit("/", 1)[-1]])[0]


def _named_route(d: dict, task: str) -> dict | None:
    """The handler of the literal route the task changes ("change the route GET /orders/:id")."""
    if not _ROUTE_CHANGE_RE.search(task or ""):
        return None
    moved = _moved_prefix(d, task)
    if moved and len({r["path"] for r in moved}) == 1:
        return {"name": _route_symbol(moved[0]), "path": moved[0]["path"],
                "verb": moved[0]["verb"], "route": moved[0]["route"]}
    for m in re.finditer(r"(?:\b(GET|POST|PUT|PATCH|DELETE)\s+)?`?(/[\w:{}./\-]+)", task):
        route = m.group(2).rstrip(".")
        found = [r for r in d.get("rutas") or [] if r.get("path")
                 and (not m.group(1) or r["verb"] == m.group(1)) and _norm(r["route"]) == _norm(route)]
        if len(found) == 1:
            return {"name": _route_symbol(found[0]), "path": found[0]["path"],
                    "verb": found[0]["verb"], "route": found[0]["route"]}
        if found:
            return None  # the same route in several places: the ranking decides
        origin = _moved_from(d, m.group(1), route) if m.group(1) else None
        if origin:
            return {"name": _route_symbol(origin), "path": origin["path"],
                    "verb": origin["verb"], "route": origin["route"]}
    return None


def _moved_prefix(d: dict, task: str) -> list[dict]:
    """The served routes that move when the task writes paths without a verb.

    "Serve X under /clients instead of /customers" moves every route below /customers.
    "Move the reviews endpoints to /product-reviews" writes only the new path: the old one
    is the only served resource the task names. A single served path stays ambiguous.
    """
    if not _ROUTE_CHANGE_RE.search(task or "") or re.search(r"\b(?:GET|POST|PUT|PATCH|DELETE)\s+`?/", task):
        return []

    def parts(route: str) -> list[str]:
        return [x for x in _norm(route).split("/") if x]

    def below(start: list[str]) -> list[dict]:
        return [r for r in d.get("rutas") or [] if start and r.get("path")
                and parts(r["route"])[:len(start)] == start]
    paths = list(dict.fromkeys(p.rstrip(".") for p in re.findall(r"(?<![\w.])/[\w:{}./\-]+", task)))
    if len(paths) > 1:
        return [r for path in paths for r in below(parts(path))]
    if len(paths) != 1 or below(parts(paths[0])):
        return []
    words = set(re.findall(r"(?<![\w/-])[a-z][\w-]+", task.lower()))
    named = {seg[0] for r in d.get("rutas") or [] if (seg := parts(r["route"])) and seg[0] in words}
    return below([named.pop()]) if len(named) == 1 else []


def _moved_from(d: dict, verb: str, route: str) -> dict | None:
    """The served route that becomes `route` when the task only writes the new one.

    "Change the endpoint that returns one order to GET /orders/:id/detail" describes GET
    /orders/:id. Same verb, same first segment and same number of parameters; the longest
    one the new route extends wins, and otherwise only a single candidate counts.
    """
    def parts(r: str) -> list[str]:
        return [x for x in _norm(r).split("/") if x]

    def params(r: str) -> int:
        return len(re.findall(r":\w+|\{[^}]*\}", r))
    target = parts(route)
    near = [r for r in d.get("rutas") or [] if r.get("path") and r["verb"] == verb
            and parts(r["route"])[:1] == target[:1] and params(r["route"]) == params(route)]
    extended = [r for r in near if target[:len(parts(r["route"]))] == parts(r["route"])]
    if extended:
        longest = max(len(parts(r["route"])) for r in extended)
        near = [r for r in extended if len(parts(r["route"])) == longest]
    return near[0] if target and len(near) == 1 else None


def literal_routes(d: dict, task: str) -> list[tuple[str, str]]:
    """The (VERB, route) pairs the task writes literally and this project really serves.

    Their consumers matter however the sentence is worded: "change the coupons list from
    GET /coupons to GET /coupons/all" breaks the same callers as "change the route".
    """
    served = {(r["verb"], _norm(r["route"])): (r["verb"], r["route"]) for r in d.get("rutas") or []}
    named = re.findall(r"\b(GET|POST|PUT|PATCH|DELETE)\s+`?(/[\w:{}./\-]*)", task or "")
    found = [served[key] for verb, route in named if (key := (verb, _norm(route.rstrip(".")))) in served]
    found += [(r["verb"], r["route"]) for r in _moved_prefix(d, task)]
    return list(dict.fromkeys(found))


def _named_operation(d: dict, task: str) -> dict | None:
    """The indexed method that performs the operation the task names as the place of the change.

    "Apply a discount when creating an order" is edited in `createOrder`, however many
    times the other words of the sentence ("paid orders") appear elsewhere. Only an
    unambiguous method counts: verb and entity in its name and nothing else.
    """
    low = _strip_accents(task or "").lower()
    clauses: list[tuple[int, set[str], str, str]] = []
    for m in _OP_CLAUSE_EN_RE.finditer(low):
        stem = m.group(1)
        verbs = {stem, stem + "e"}
        if len(stem) > 3 and stem[-1] == stem[-2]:
            verbs.add(stem[:-1])  # cancelling -> cancel
        clauses.append((m.start(), verbs, m.group(2), m.group(3) or ""))
    for m in _OP_CLAUSE_ES_RE.finditer(low):
        verb = m.group(1)
        verbs = {verb}
        for prefix, variants in _OP_VERBS_ES:
            if verb.startswith(prefix):
                verbs.update(variants)
        key = _glossary_key(verb)
        if key:
            verbs.update(GLOSSARY_ES_EN[key])
        clauses.append((m.start(), verbs, m.group(2), m.group(3) or ""))
    # A rule on an operation: "an order can only be refunded once", "no se puede cancelar un pedido".
    for m in _OP_RULE_EN_RE.finditer(low):
        stem = m.group(2)
        verbs = {stem, stem + "e"}
        if len(stem) > 3 and stem[-1] == stem[-2]:
            verbs.add(stem[:-1])
        clauses.append((m.start(), verbs, m.group(1), ""))
        clauses += [(m.start() + 1, {"create", "add", "register"}, verb, "") for verb in sorted(verbs, key=len)]
    for m in _OP_RULE_ES_RE.finditer(low):
        noun = m.group(1) or m.group(3)
        if not noun:
            continue
        verbs = {m.group(2)}
        for prefix, variants in _OP_VERBS_ES:
            if m.group(2).startswith(prefix):
                verbs.update(variants)
        clauses.append((m.start(), verbs, noun, ""))
        clauses += [(m.start() + 1, {"create", "add", "register"}, verb, "") for verb in sorted(verbs, key=len)]
    for _pos, verbs, noun, extra in sorted(clauses, key=lambda c: c[0]):
        def forms(word: str) -> set[str]:
            key = _glossary_key(word) or _glossary_key(_singular(word))
            return {_singular(v) for v in {word, *(GLOSSARY_ES_EN[key] if key else ())}}
        # "an order line" is `createOrderLine`; "an order the ..." falls back to `createOrder`.
        for entities in ([forms(noun), forms(extra)] if extra else None, [forms(noun)]):
            if not entities:
                continue
            found = []
            for method in d.get("metodos", []):
                parts = [p.lower() for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", method.get("name") or "")]
                rest = {_singular(p) for p in parts[1:]}
                if len(parts) != 1 + len(entities) or parts[0] not in verbs:
                    continue
                if all(rest & e for e in entities) and _layer(method["path"]) != "test":
                    found.append(method)
            domain = [f for f in found if _layer(f["path"]).startswith("dominio")]
            pick = domain or found
            if len({f["path"] for f in pick}) == 1:
                return pick[0]
    return None


# ── Rename/remove/type change of a literally named field ──────────────────
_FIELD_ACTION_RE = re.compile(
    r"\b(?:renam\w*|renombr\w*|remov\w*|delet\w*|elimin\w*|borr(?:ar|a|e|en)\b|"
    r"quit(?:ar|a|e|en)\b|remover\b|"
    r"change\s+(?:the\s+)?(?:type|name)|"
    r"cambi\w*\s+(?:el\s+|la\s+|the\s+)?(?:tipo|nombre)|"
    r"tipo\s+de\b|cambi\w*\s+de\s+tipo)\b"
    # "make the reason optional", "from a string to a number", "is now called"
    r"|\b(?:make|haz|hacer)\b[^.;\n]{0,50}\b(?:optional|required|nullable|mandatory|opcional(?:es)?|obligatori[oa]s?)\b"
    r"|\b(?:from|to|into|de|a)\s+(?:(?:an?|un|una)\s+)?(?:string|text|number|integer|decimal|boolean|enum|texto|numero|entero|booleano)\b"
    r"|\b(?:is|are|should\s+be|must\s+be)\s+(?:now\s+)?(?:called|named)\b"
    r"|\b(?:ahora\s+se\s+llama|pasa\s+a\s+llamarse|se\s+llamara|debe\s+llamarse)\b"
)
_CLASS_DECL_RE = re.compile(
    r"(?m)^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?"
    r"(?:class|interface|type|enum|model|struct|trait)\s+([A-Za-z_$][\w$]*)"
)


def _task_named_identifiers(task: str) -> list[str]:
    """Literal identifiers in the task: backticked, camelCase, PascalCase or snake_case."""
    s = task or ""
    found: list[tuple[int, str]] = []
    for m in re.finditer(r"`([A-Za-z_$][\w$]*)`", s):
        found.append((m.start(), m.group(1)))
    form = re.compile(
        r"\b(?:[A-Za-z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*|"
        r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)\b"
    )
    for m in form.finditer(s):
        found.append((m.start(), m.group(0)))
    found.sort(key=lambda x: x[0])
    return list(dict.fromkeys(ident for _, ident in found))


_FIELD_WORD = r"(?:fields?|columns?|property|properties|attributes?|campos?|columnas?|propiedad(?:es)?|atributos?)"
_PLAIN_FIELD_RE = re.compile(
    rf"\b([a-z][a-z0-9_]{{2,}})\s+{_FIELD_WORD}\b"                       # the stock field, the products stock field
    rf"|\b{_FIELD_WORD}\s+(?:called\s+|named\s+|llamad[oa]\s+)?['\"]?([a-z][a-z0-9_]{{2,}})")  # el campo stock


def _task_named_fields(task: str) -> list[str]:
    """Plain words the task calls a field: "the stock field of products", "el campo total".

    They only become a field when an entity really declares them (`_field_declarations`),
    so a word that merely follows "field" ("the field that...") matches nothing.
    """
    low = _strip_accents(task or "").lower()
    return list(dict.fromkeys(g for m in _PLAIN_FIELD_RE.finditer(low) for g in m.groups() if g))


# The object of a field action without the word "field": "rename the percentage of coupons",
# "rename coupon percentage to discount", "quita el motivo de los reembolsos".
_FIELD_OBJECT_RE = re.compile(
    r"\b(?:renam\w*|remov\w*|delet\w*|drop|chang\w*|make|renombr\w*|elimin\w*|borr\w*|quit\w*|cambi\w*|haz)\s+"
    r"(?:(?:the|el|la|los|las|an?)\s+)?([a-z][a-z0-9_]{2,})(?:\s+([a-z][a-z0-9_]{2,}))?")


def _task_implied_fields(d: dict, task: str) -> list[str]:
    """Words in the place of a field that the task does not call one. They count only when the
    whole entity that declares them is named too, and never when they name an entity."""
    low = _strip_accents(task or "").lower()
    # The data of an event or a function carries the same names as the column and is not the column.
    if not _FIELD_ACTION_RE.search(low) or re.search(
            r"\b(?:events?|eventos?|payloads?|messages?|mensajes?|param\w*|arguments?|argumentos?|variables?|"
            r"functions?|funcion(?:es)?|methods?|metodos?)\b", low):
        return []
    entities = {part for b in d.get("bd", []) if b.get("kind") == "DB_SCHEMA" and b.get("tables")
                for part in (_singular(b["tables"][0].lower()), _entity_stem(b.get("path") or ""))}
    words = [w for m in _FIELD_OBJECT_RE.finditer(low) for w in m.groups() if w]
    return [w for w in dict.fromkeys(words) if _singular(w) not in entities]


# Words of a file or class name that say what it is, not which entity it belongs to.
_ENTITY_NOISE = frozenset({"dto", "create", "update", "entity", "model", "schema", "request", "response",
                           "input", "output", "payload", "type", "types", "interface", "base", "new", "patch",
                           "transformer", "resource", "serializer"})

# An Eloquent model declares its columns in arrays, and it can live in `app/User.php`.
_ELOQUENT_RE = re.compile(r"\bclass\s+\w+\s+extends\s+\\?(?:[\w\\]*\\)?(?:\w*Model|Authenticatable|Pivot)\b")
# The class that decides what the API returns.
_OUTPUT_PATH_RE = re.compile(r"(?:Transformer|Resource|Serializer)\.(?:php|py|rb|ts)$|(?:^|/)(?:transformers|serializers)(?:/|\.py$)")


def _decl_category(path: str, body: str = "") -> int | None:
    """0 entity/model/schema, 1 table/migration, 2 DTO or API output; None for ordinary code."""
    if (path or "").endswith(".php") and _ELOQUENT_RE.search(body or ""):
        return 0
    if _OUTPUT_PATH_RE.search((path or "").replace("\\", "/")):
        return 2
    low = (path or "").replace("\\", "/").lower()
    base = low.rsplit("/", 1)[-1]
    if re.search(r"(?:^|/)(?:entities?|models?|schemas?)(?:/|\.|$)", low) \
            or re.search(r"\.(?:entity|model|schema)\.", low):
        return 0
    if re.search(r"(?:^|/)(?:dtos?)(?:/|\.|$)", low) or ".dto." in low \
            or re.search(r"(?:dto|request|payload)\.\w+$", base):
        return 2
    if base.endswith((".prisma", ".sql")) or re.search(r"(?:^|/)migrations?(?:/|$)", low):
        return 1
    return None


def _field_declaration_line(body: str, ident: str) -> int | None:
    """Line index where `ident` is declared as a property/column/field (not a method)."""
    lines = (body or "").splitlines()
    esc = re.escape(ident)
    rx_prop = re.compile(
        r"^\s*(?:(?:public|private|protected|readonly|static|declare|override|abstract|"
        r"final|var|val|lateinit)\s+)*"
        r"[\"'$]?" + esc + r"[\"']?\s*[!?]?\s*(?::|=|;|$)"
    )
    rx_loose = re.compile(
        r"^\s*[\"']?" + esc + r"[\"']?\s+[A-Za-z_\[][\w\[\]?\"'`|<>, ]*(?:@|$|;|//)"
    )
    rx_deco = re.compile(r"^\s*@[\w.]+\(.*[\"']" + esc + r"[\"']")
    rx_column = re.compile(r"\$table->\w+\(\s*[\"']" + esc + r"[\"']")
    rx_quoted = re.compile(r"[\"']" + esc + r"[\"']")
    in_columns = False
    for i, line in enumerate(lines):
        # Laravel: `$table->string('bio')` in a migration, `$fillable = ['bio']` in a model.
        in_columns = in_columns or bool(re.search(r"\$(?:fillable|guarded|casts|dates|hidden|attributes)\s*=", line))
        if rx_column.search(line) or (in_columns and rx_quoted.search(line)):
            return i
        if "]" in line:
            in_columns = False
        if rx_prop.match(line) or rx_loose.match(line):
            return i
        if rx_deco.search(line):
            for j in range(i + 1, min(len(lines), i + 4)):
                l2 = lines[j].strip()
                if not l2 or l2.startswith("@"):
                    continue
                if re.match(r"^[\"'$]?[A-Za-z_$][\w$]*[\"']?\s*[!?]?\s*(?::|=|;|$)", l2):
                    return j
                break
    return None


def _declaring_type(d: dict, path: str, line: int) -> str | None:
    best = first = None
    for c2 in d.get("codigo", []):
        if c2.get("path") != path:
            continue
        body = c2.get("body") or ""
        base = c2.get("line") or 1
        for m in _CLASS_DECL_RE.finditer(body):
            absline = base + body[:m.start()].count("\n")
            name = m.group(1)
            if first is None or absline < first[0]:
                first = (absline, name)
            if absline <= line and (best is None or absline >= best[0]):
                best = (absline, name)
    return (best or first or (None, None))[1]


def _enclosing_function(body: str, idx: int) -> str:
    """The last function or method that opens before line `idx` of a chunk."""
    opened = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:(?:public|private|protected|static|async)\s+)*"
                        r"(?:function\s+(\w+)|def\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\b|\(|\w+\s*=>))")
    found = [next(filter(None, m.groups())) for text in body.splitlines()[:idx + 1] if (m := opened.match(text))]
    return found[-1] if found else ""


def _entity_tokens(d: dict, path: str, cls: str | None, table: str = "") -> set[str]:
    toks: set[str] = set()
    pieces = []
    if cls:
        pieces.append(cls)
    base = (path or "").replace("\\", "/").rsplit("/", 1)[-1].split(".")[0]
    pieces.append(base)
    if table:
        pieces.append(table)
    for c2 in d.get("codigo", []):
        if c2.get("path") != path:
            continue
        for m in re.finditer(r"@(?:Entity|Table|Model)\([^)]*?[\"']([^\"']+)[\"']", c2.get("body") or ""):
            pieces.append(m.group(1))
    for pz in pieces:
        for p in re.split(r"[-_.]", pz):
            if p:
                toks.add(p.lower())
                toks.update(_partes(p))
    return {x for x in toks if len(x) > 1}


def _singular(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else tok


def _case_forms(ident: str) -> list[str]:
    """`favoritesCount` and `favorites_count`: the same field on each side of an API."""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", ident).lower() if re.search(r"[a-z][A-Z]", ident) else ident
    camel = re.sub(r"(?<=[a-z0-9])_([a-z0-9])", lambda m: m.group(1).upper(), ident) if ident.islower() else ident
    return list(dict.fromkeys([ident, snake, camel]))


def _field_declarations(d: dict, task: str, terms: dict, cands: list[dict]) -> list[dict]:
    """Candidates for the declaring entity/model/schema/DTO/table of a named field."""
    named = list(dict.fromkeys([*_task_named_identifiers(task), *_task_named_fields(task)]))
    implied = [] if named else _task_implied_fields(d, task)
    named = named or implied
    if not named:
        return []
    # The task may name the field as the API returns it (`favoritesCount`) and the code
    # declare it as `favorites_count`, or the other way round.
    named = list(dict.fromkeys(f for ident in named for f in _case_forms(ident)))
    t_norm = _strip_accents(task or "").lower()
    raw_words = re.findall(r"[a-z_][a-z0-9_]*", t_norm)
    task_toks = {_singular(x) for x in raw_words}
    for w in raw_words:
        task_toks.update(_singular(x) for x in _partes(w))
        gk = _glossary_key(w)
        for v in (GLOSSARY_ES_EN.get(gk, []) if gk else []):
            vl = str(v).lower()
            task_toks.add(_singular(vl))
            task_toks.update(_singular(x) for x in _partes(vl))
    decls: dict[tuple[str, str], dict] = {}
    written = {ident: [(c, idx) for c in d.get("codigo", [])
                       if (idx := _field_declaration_line(c.get("body") or "", ident)) is not None
                       and _layer(c.get("path") or "") != "test"] for ident in named}
    # A computed field (`favoritesCount: article.favoritedBy.length`) has no column or type:
    # the code that builds the answer is the only place that declares it.
    computed = not implied and not any(_decl_category(c.get("path") or "", c.get("body") or "") is not None
                                       for found in written.values() for c, _idx in found)
    for ident in named:
        for c, idx in written[ident]:
            path = c.get("path") or ""
            cat = _decl_category(path, c.get("body") or "")
            if cat is None:
                if not computed:
                    continue
                cat = 2
            absline = (c.get("line") or 1) + idx
            cls = _declaring_type(d, path, absline) if cat != 2 or not computed else None
            name = cls or (_enclosing_function(c.get("body") or "", idx) if computed else "") or ident
            key = (path, name)
            if key in decls:
                continue
            ent_toks = _entity_tokens(d, path, cls)
            own = {_singular(x) for x in ent_toks}
            match = bool(own & task_toks)
            # `updateorderdto` is only its pieces glued together: the pieces say the entity.
            entity = {t for t in own if sum(o != t and o in t for o in own) < 2} - _ENTITY_NOISE
            hits = sorted({b for b, vs in terms.items()
                           if any(str(v).lower() in ident.lower()
                                  or str(v).lower() in path.lower()
                                  or (cls and str(v).lower() in cls.lower())
                                  for v in vs)})
            decls[key] = {
                "path": path, "name": name, "cls": cls or "", "ident": ident,
                "category": cat, "match": match, "line": absline, "hits": hits,
                "whole": bool(entity) and entity <= task_toks,
                "project": d.get("project") or c.get("project") or "",
            }
        # Tables from the schema index when the code has no entity for them.
        if not any(x["category"] == 0 and x["ident"] == ident for x in decls.values()):
            for b in d.get("bd", []):
                if b.get("kind") != "DB_SCHEMA":
                    continue
                raw = b.get("raw") or ""
                if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(ident) + r"(?![A-Za-z0-9_])", raw, re.IGNORECASE):
                    continue
                table = (b.get("tables") or [""])[0]
                path = b.get("path") or ""
                key = (path, table or ident)
                if key in decls:
                    continue
                ent_toks = _entity_tokens(d, path, table, table)
                match = bool({_singular(x) for x in ent_toks} & task_toks)
                hits = sorted({b0 for b0, vs in terms.items()
                               if any(str(v).lower() in table.lower() for v in vs)})
                decls[key] = {
                    "path": path, "name": table or ident, "cls": table, "ident": ident,
                    "category": 1, "match": match, "line": 1, "hits": hits,
                    "project": d.get("project") or "",
                }
    if not decls:
        return []
    # "The total field of orders": invoices and order lines declare `total` too, but the
    # task names one entity. Without that name every declaration stays.
    if any(x.get("whole") and x["category"] == 0 for x in decls.values()):
        decls = {k: x for k, x in decls.items() if x.get("whole")}
    elif implied:
        return []
    ordered = sorted(decls.values(),
                     key=lambda x: (0 if x["category"] == 0 else 1 if x["category"] == 1 else 2,
                                    0 if x["match"] else 1, x["path"], x["line"]))
    max_sc = max((float(c.get("score") or 0) for c in cands), default=0.0)
    top = max_sc + 100.0
    existing = {(c.get("path"), c.get("name")): c for c in cands}
    out = []
    for i, dec in enumerate(ordered):
        cand = existing.get((dec["path"], dec["name"]))
        if cand is None:
            cand = {
                "score": 0.0, "project": dec["project"] or next(iter(terms), ""),
                "name": dec["name"], "params": "", "ret": "",
                "cls": dec["cls"], "path": dec["path"], "hits": dec["hits"],
                "capa": _layer(dec["path"]),
            }
        cand["score"] = round(top + (len(ordered) - i), 2)
        cand["hits"] = sorted(set(cand.get("hits") or []) | set(dec["hits"]))
        cand["via"] = (cand.get("via") + "; " if cand.get("via") else "") + \
            f"declaración del campo `{dec['ident']}`"
        out.append(cand)
    return out


def resolve_symbol(table, projects: list[str], task: str) -> dict:
    terms = terminos(task)
    # Each project's jargon, learned from its index (no per-project glossary). Only for
    # terms the code does NOT use as identifiers (they live in texts: "Power Ups"), and without
    # aliases that already belong to another task concept ("billers" -> record is already "expediente").
    for p0 in projects:
        d0 = load_state(table, p0)
        if not d0 or d0.get("vacio"):
            continue
        # Only DECLARED names mean "the task already names the symbol". A
        # UI word inside JSX text ("Sincronizando ...") is neither a method
        # nor a class: treating it as one skipped the alias that would have
        # resolved it to `StatusBanners`.
        declared = {str(m.get("name") or "").lower()
                    for m in d0.get("metodos", [])} | {
                        str(m.get("cls") or "").lower()
                        for m in d0.get("metodos", [])}
        for b in list(terms):
            if any(v in declared for v in terms[b]):
                continue
            de_otros = {v.rstrip("s") for o, vs in terms.items() if o != b for v in vs}
            extra = [a for a in _index_alias(d0, b) if a not in terms[b] and a.rstrip("s") not in de_otros]
            if extra:
                terms[b] = terms[b] + extra
    # The words of a project's NAME that the task mentions ("in a NestJS microservice")
    # are context, not concepts: a word of the name is all over that project and made
    # any method with Orders in the name win (rejectExpiredOrders).
    _t = _strip_accents(task or "").lower()
    _nom = {x for p in projects if re.search(r"(?<![\w-])" + re.escape(p.lower()) + r"(?![\w-])", _t)
            for x in re.split(r"[-_]", p.lower()) if len(x) > 2}
    if _nom:
        terms = {b: v for b, v in terms.items() if b not in _nom} or terms
    es_esquema = bool(set(terms) & {"tabla", "tablas", "entidad", "columna", "campo"})
    por_project = {}
    # The project that serves the route the task changes: the change starts there.
    homes = [(p, r) for p in projects if (st := load_state(table, p)) and (r := _named_route(st, task))]
    route_home = homes[0] if len(homes) == 1 else None
    for p in projects:
        d = load_state(table, p)
        if not d or d.get("vacio"):
            continue
        # What the task names is usually INSIDE the code, not in the name:
        # `'clause_increase'` in stealPlayer, `isInjured` in EditPlayerDto. Each chunk
        # is scored by the terms it contains, weighted by rarity (IDF):
        # `clause` weighs more than `tournament`, which shows up in half the project.
        import math
        cuerpos = d["codigo"]
        n_ch = len(cuerpos) or 1
        toks_ch = []
        for c in cuerpos:
            b = c["body"]
            tk = {x.lower() for x in re.findall(r"[A-Za-z]{3,}", b)}
            for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", b):
                tk.update(_partes(ident))
                tk.update(x for x in ident.lower().split("_") if len(x) > 2)
            toks_ch.append(tk)
        idf = {}
        peso = {}
        peso_cov = {}
        for base, variantes in terms.items():
            df = sum(1 for tk in toks_ch if any(v in tk for v in variantes))
            idf[base] = 1.0 if df == 0 else 1.0 + math.log10(n_ch / df)
            peso[base] = 0.0 if df == 0 else idf[base]
            if base in _GENERIC_VERBS:
                peso[base] *= 0.4
            # Only terms present in less than half the code carry rarity into
            # coverage; common terms keep the equal-weight count behaviour.
            peso_cov[base] = idf[base] if df and df * 2 < n_ch else 1.0
        cands = []
        for m in d["metodos"]:
            toks = set(_partes(m["name"])) | set(_partes(m["cls"]))
            ruta_txt = m["path"].lower()
            toks |= set(re.split(r"[/._\-]", ruta_txt))
            sc, hits = _score(toks, ruta_txt + " " + m["name"].lower(), terms, idf)
            if sc <= 0:
                continue
            capa = _layer(m["path"])
            if es_esquema and re.search(r"\.entity\.|/entities/|/migrations?/|/Models/", m["path"]):
                # among entities, the one that NAMES the concepts wins (oracle-contest-ranking.entity)
                sc += 2.0 + 2.0 * sum(1 for b, vs in terms.items()
                                      if any(v in m["path"].lower() for v in vs) and b not in ("tabla", "entidad"))
            elif capa.startswith("dominio"):
                sc += 1.0
            elif capa == "test":
                sc -= 3
            # It writes DB tables the task names -> more weight
            for b in d["bd"]:
                if b["method"] == m["name"] and b["path"] == m["path"]:
                    sc2, _ = _score({t for tb in b["tables"] for t in tb.split("_")},
                                    " ".join(b["tables"]), terms)
                    sc += 0.5 * sc2
            cands.append({"score": round(sc, 2), "project": p, **m, "hits": hits, "capa": capa})
        idx = {(c["name"], c["path"]): c for c in cands}
        rx_sym = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:(?:public|private|protected|static|async|abstract)\s+)*"
                            r"(?:class\s+(\w+)|(?:function\s+)?([a-zA-Z_]\w*)\s*(?:=\s*(?:async\s*)?\(|\())", re.MULTILINE)
        for c, tk in zip(cuerpos, toks_ch):
            hits = [b for b, vs in terms.items() if peso.get(b) and any(v in tk for v in vs)]
            # Negation in the body: if EVERY occurrence is "NotPresent"/"non_present",
            # the method deals with the opposite (ResourceExistsValidator: NotFound).
            low = re.sub(r"[^a-z]", "", c["body"].lower())
            hits = [b for b in hits
                    if not all(low.count(v) and low.count(v) == low.count("not" + v) + low.count("non" + v)
                               for v in terms[b] if len(v) >= 4 and v in tk)
                    or not any(len(v) >= 4 and v in tk for v in terms[b])]
            # Task with 1-2 concepts ("Blindaje"): one is enough; otherwise two are required.
            if len(hits) < min(2, len(terms)):
                continue
            sc = sum(peso[b] for b in hits)
            ms = rx_sym.search(c["body"])
            nombre = (ms.group(1) or ms.group(2)) if ms else None
            if not nombre or nombre in ("if", "for", "while", "switch", "return", "catch", "constructor",
                                                "async", "function", "await"):
                continue
            capa = _layer(c["path"])
            extra = 1.0 if capa.startswith("dominio") else (-3 if capa == "test" else 0)
            if es_esquema and re.search(r"\.entity\.|/entities/|/Models/", c["path"]):
                extra += 2.0 + 2.0 * sum(1 for b, vs in terms.items()
                                         if any(v in c["path"].lower() for v in vs) and b not in ("tabla", "entidad"))
            key = (nombre, c["path"])
            if key in idx:
                idx[key]["score"] = round(idx[key]["score"] + sc, 2)
                idx[key]["hits"] = sorted(set(idx[key]["hits"]) | set(hits))
            else:
                nuevo = {"score": round(sc + extra, 2), "project": p, "name": nombre, "params": "", "ret": "",
                         "cls": "", "path": c["path"], "hits": hits, "capa": capa}
                idx[key] = nuevo
                cands.append(nuevo)
        # Concepts in the file PATH: "pantalla de editar pago" is
        # `Pages/Payments/Edit.vue`; the component body does not repeat "page/payment/edit".
        for c in cands:
            # Only if the NAME describes nothing (`data`, `__invoke`, `handle`, `edit`...):
            # then the path is its only name. With meaningful names it over-rewarded
            # (`client/configuration/...` boosted unrelated components in a real task).
            if c["name"] not in _NOMBRES_GENERICOS and c["name"] not in ("data", "setup", "render", "edit", "index"):
                continue
            segs = set()
            for seg in re.split(r"[/.]", c["path"]):
                segs.update(_partes(seg))
                segs.add(seg.lower())
            en_ruta = {b for b, vs in terms.items() if b not in _GENERIC_VERBS and any(v in segs for v in vs)}
            if len(en_ruta) >= 2:
                c["score"] = round(c["score"] * (1 + 0.25 * len(en_ruta)), 2)
                c["hits"] = sorted(set(c["hits"]) | en_ruta)
        # Coverage: whoever gathers MORE distinct task concepts wins over one that repeats
        # only one ("calcular rankings": recalculateAllRanks covers calculate+ranking;
        # createTeam only rank). Each covered concept weighs by its IDF; rare concepts
        # contribute more than common ones, without changing equal-weight scoring.
        for c in cands:
            factor = _coverage_factor(set(c.get("hits") or []), peso_cov)
            if factor > 1:
                c["score"] = round(c["score"] * factor, 2)
        # Task phrase stuck in one identifier: "Venta Presente" -> validateSalePresentNetwork.
        # Two concepts together in the NAME weigh more than ten loose ones in the body
        # (TransactionFiltersType lists all franchises but is not the validation).
        bases = list(terms)
        frases = {va + vb for a, b in pairwise(bases) for va in terms[a] for vb in terms[b]
                  if len(va) > 2 and len(vb) > 2}
        # Spanish "scoring de criticidad" = English `criticalityScoring`: the order is reversed.
        frases |= {vb + va for a, b in pairwise(bases) for va in terms[a] for vb in terms[b]
                   if len(va) > 3 and len(vb) > 3}
        if frases:
            for c in cands:
                ident = (c["name"] + " " + (c.get("cls") or "") + " " + c["path"].rsplit("/", 1)[-1]).lower()
                n_fr = sum(1 for f in frases if f in ident)
                if n_fr:
                    c["score"] = round(c["score"] * (2.0 + 0.5 * (n_fr - 1)), 2)
                    c["frase"] = True
        # A NAME that gathers 3+ task concepts ("evaluar regla de riesgo de onboarding"
        # -> evaluateOnboardingRiskRule) is the change point, even if a long method
        # (addOrUpdateAutomaticPayment) accumulates more loose occurrences in its body.
        for c in cands:
            partes = set(_partes(c["name"]))
            # DISTINCT parts of the name, not concepts: "present" is covered by "venta" and
            # "presente" at once and counted twice (checkTerminalsPresentExist).
            en_nombre = {x for x in partes
                         if any(x in vs for b, vs in terms.items() if b not in _GENERIC_VERBS)}
            if len(en_nombre) >= 3:
                c["score"] = round(c["score"] * (1 + 0.3 * len(en_nombre)), 2)
            elif len(en_nombre) == 2 and c["name"][:1].isupper():
                # Component/class that names two concepts ("modal bulk" -> BulkConfirmModal).
                c["score"] = round(c["score"] * 1.8, 2)
        # "desde Manage", "en el módulo de pagos": if what follows "desde/en" is a
        # project FOLDER (src/modules/api/v1/manage/), its candidates weigh double.
        # a real task: activateAutomatic (manage) came after the dashboard flow.
        t_low = _strip_accents(task).lower()
        sitios = {m for m in re.findall(r"\b(?:desde|en el modulo de|en el modulo|modulo de|modulo)\s+(?:el\s+|la\s+)?([a-z][\w-]{2,})", t_low)}
        if sitios:
            for c in cands:
                carpetas = set(c["path"].lower().split("/")[:-1])
                if carpetas & sitios:
                    c["score"] = round(c["score"] * 2.0, 2)
        # "un botón EN CADA libreta", "on each notebook": the task says WHERE the change goes. The
        # component that carries that place in its NAME (NotebookManager) goes ahead of the one
        # that only mentions it in the body (NoteCard lists `notebooks` as a prop).
        lugares = re.findall(r"\b(?:en|a|de|para) (?:cada|todas? (?:las?|los)|el|la|los|las) ([a-z]{4,})"
                             r"|\b(?:on|in|to|for) (?:each|every|the|all) ([a-z]{4,})", t_low)
        lugares = {w for par in lugares for w in par if w}
        sitio = {b for b, vs in terms.items() if b not in _GENERIC_VERBS
                 and any(w == b or any(w.startswith(v) for v in vs if len(v) >= 4) for w in lugares)}
        if sitio:
            for c in cands:
                partes_n = set(_partes(c["name"])) | set(_partes(c["path"].rsplit("/", 1)[-1].split(".")[0]))
                if any(v in partes_n for b in sitio for v in terms[b]):
                    c["score"] = round(c["score"] * 2.0, 2)
                    c["sitio"] = True
        # A DTO that fits the task drags along the methods that RECEIVE it:
        # `EditPlayerDto` (isInjured) -> `editPlayer(dto: EditPlayerDto)`, which is where
        # it is applied, ahead of whoever only copies the field.
        dtos = {c["name"]: c["score"] for c in cands if re.search(r"(Dto|DTO|Request|Payload)$", c["name"])}
        if dtos:
            for c in cands:
                for dn, dsc in dtos.items():
                    if dn in (c.get("params") or "") and c["name"] != dn:
                        c["score"] = round(c["score"] + 0.9 * dsc, 2)
            vistos_m = {(c["name"], c["path"]) for c in cands}
            for m in d["metodos"]:
                for dn, dsc in dtos.items():
                    if dn in m["params"] and (m["name"], m["path"]) not in vistos_m:
                        cands.append({"score": round(0.9 * dsc + (1.0 if _layer(m["path"]).startswith("dominio") else 0), 2),
                                      "project": p, **m, "hits": [], "capa": _layer(m["path"])})
                        vistos_m.add((m["name"], m["path"]))
        cands.sort(key=lambda c: -c["score"])
        # The DTO that a strong method RECEIVES is also a change point (new fields).
        vistos_d = {(c["name"], c["path"]) for c in cands}
        for c in cands[:5]:
            for dto in re.findall(r"\b([A-Z]\w*(?:Dto|DTO))\b", c.get("params") or ""):
                for ch in d["codigo"]:
                    if re.search(r"class\s+" + dto + r"\b", ch["body"]) and (dto, ch["path"]) not in vistos_d:
                        cands.append({"score": round(0.85 * c["score"], 2), "project": p, "name": dto, "params": "",
                                      "ret": "", "cls": "", "path": ch["path"], "hits": c["hits"],
                                      "capa": _layer(ch["path"])})
                        vistos_d.add((dto, ch["path"]))
                        break
        cands.sort(key=lambda c: -c["score"])
        # A component (.vue/.tsx/.jsx) has dozens of small methods that inherit
        # the score of the file NAME: 20 `data/mounted/cancel` from the same Vue
        # hid the rest. One per component is kept, the best.
        vistos_comp, filtrados = set(), []
        for c in cands:
            if re.search(r"\.(vue|tsx|jsx)$", c["path"]):
                if c["path"] in vistos_comp:
                    continue
                vistos_comp.add(c["path"])
            filtrados.append(c)
        cands = filtrados
        # A front component that fits calls ITS backend: that route's handler
        # is a change point even if its body does not name the task.
        # ClientPaymentMethodFormV2.vue -> POST /api/client/payment/{id} -> savePaymentMethod.
        vistos_h = {(c["name"], c["path"]) for c in cands}
        for c in list(cands[:12]):
            if not re.search(r"\.(vue|tsx|jsx)$", c["path"]):
                continue
            for x in d["cruces"]:
                if x.get("file") != c["path"]:
                    continue
                for r in d["rutas"]:
                    if (x["verb"] == "ALL" or r["verb"] == x["verb"]) and _home_route(x["route"], r["route"]):
                        for h in r["handlers"]:
                            via = f"{c['path'].rsplit('/', 1)[-1]} -> {x['verb']} {r['route']}"
                            if (h, r["path"]) in vistos_h:
                                # it was already a candidate by its body: two independent pieces of evidence
                                # (what it contains + the front the task names calls it) are added up.
                                for o in cands:
                                    if o["name"] == h and o["path"] == r["path"] and not o.get("via"):
                                        o["score"], o["via"] = round(o["score"] + 0.9 * c["score"], 2), via
                                continue
                            vistos_h.add((h, r["path"]))
                            m = next((m for m in d["metodos"] if m["name"] == h and m["path"] == r["path"]), {})
                            cands.append({"score": round(0.9 * c["score"], 2), "project": p, "name": h,
                                          "params": m.get("params", ""), "ret": m.get("ret", ""),
                                          "cls": m.get("cls", ""), "path": r["path"], "hits": c["hits"],
                                          "capa": _layer(r["path"]),
                                          "via": f"{c['path'].rsplit('/', 1)[-1]} -> {x['verb']} {r['route']}"})
        # Navigation (Sidebar, Navbar, Menu, Breadcrumb, Layout): it enumerates ALL app
        # sections and matches almost any task (Sidebar.tsx in a real task, Navbar.vue in a PHP project).
        # It only counts if the task talks about navigation itself.
        habla_nav = bool(set(terms) & {"menu", "sidebar", "navbar", "navegacion", "barra", "enlace"})
        if not habla_nav:
            for c in cands:
                if re.search(r"(?:^|/)(?:\w*(?:sidebar|navbar|navigation|breadcrumb|menu)\w*|layouts?)(?:/|\.\w+$)",
                             c["path"], re.IGNORECASE):
                    c["score"] = round(c["score"] * 0.3, 2)
        # Acronym in the name that the task does not mention (PSE, ACH, SNS...): it is ANOTHER product.
        # `createPSESiteConfig` rose on "config" in a Venta Presente franchise task.
        tarea_up = {w.upper() for w in re.findall(r"[A-Za-z]{2,}", task)}
        for c in cands:
            siglas = set(re.findall(r"(?<![A-Z])([A-Z]{3,})(?=[A-Z][a-z]|\b|[^A-Za-z]|$)", c["name"]))
            if siglas and not siglas & tarea_up:
                c["score"] = round(c["score"] * 0.6, 2)
        # EVENT chain: a candidate that listens to (or emits) an event drags in the one that
        # emits it and the others that listen to it. The order of those listeners is exactly the bug of
        # "the email fails and the status is not updated" (a PHP project, a real case).
        evs = d.get("eventos") or []
        if evs:
            cands.sort(key=lambda c: -c["score"])
            vistos_e = {(c["name"], c["path"]) for c in cands}
            for c in list(cands[:10]):
                for e in [e for e in evs if e["path"] == c["path"]]:
                    for o in evs:
                        if o["event"] != e["event"] or o["path"] == c["path"]:
                            continue
                        nom = o["who"].split(".")[-1] if "." in o["who"] else o["who"]
                        if o["kind"] == "listen" and "." in o["who"]:
                            nom = o["who"].split(".")[-1]
                        key = (nom, o["path"])
                        if key in vistos_e:
                            # it was already a candidate by its body: being in the event chain adds score
                            for x in cands:
                                if (x["name"], x["path"]) == key and not x.get("via"):
                                    x["score"] = round(x["score"] + 0.8 * c["score"], 2)
                                    x["via"] = f"{'emite' if o['kind'] == 'emit' else 'escucha'} {e['event']}"
                            continue
                        vistos_e.add(key)
                        cands.append({"score": round(0.8 * c["score"], 2), "project": p, "name": nom,
                                      "params": "", "ret": "", "cls": "", "path": o["path"], "hits": c["hits"],
                                      "capa": _layer(o["path"]),
                                      "via": f"{'emite' if o['kind'] == 'emit' else 'escucha'} {e['event']}"})
        cands.sort(key=lambda c: -c["score"])
        top_sc0 = max((c["score"] for c in cands), default=1) or 1
        vistos_a = {(c["name"], c["path"]) for c in cands}

        def _anchor(path_f: str, nombre: str, motivo: str, peso: float = 0.95):
            ex = next((x for x in cands if x["path"] == path_f and (x["name"] == nombre or not nombre)), None)  # noqa: B023
            if ex:
                ex["score"] = round(max(ex["score"], peso * top_sc0), 2)  # noqa: B023
                ex["via"] = ex.get("via") or motivo
            elif (nombre, path_f) not in vistos_a:  # noqa: B023
                vistos_a.add((nombre, path_f))  # noqa: B023
                cands.append({  # noqa: B023
                              "score": round(peso * top_sc0, 2), "project": p, "name": nombre or path_f.rsplit("/", 1)[-1],  # noqa: B023
                              "params": "", "ret": "", "cls": "", "path": path_f, "hits": [], "capa": _layer(path_f),
                              "via": motivo})

        # Classes the task NAMES (`StoreSurgeryController`, `StoreSurgeryAction`): they rule.
        for cls_n in dict.fromkeys(re.findall(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b", task)):
            for c2 in d["codigo"]:
                if c2["path"].rsplit("/", 1)[-1].split(".")[0] == cls_n:
                    m_ = next((m for m in d["metodos"] if m["path"] == c2["path"]), None)
                    _anchor(c2["path"], m_["name"] if m_ else cls_n, f"la tarea nombra {cls_n}", 1.1)
                    break

        # FRAMEWORK pieces that a task names by their function, not by their class.
        t_low = _strip_accents(task).lower()
        anclas = []
        if re.search(r"programador de tareas|tareas? (?:recurrente|programada|diaria)|\bcron\b|scheduler|cada (?:dia|manana|mes|noche)|diariamente|barrido diario", t_low):
            anclas += [(r"(?:^|/)app/Console/Kernel\.php$", "schedule", "programador de tareas (schedule)"),
                       (r"(?:^|/)routes/console\.php$", "", "programador de tareas (routes/console)")]
        if re.search(r"registrar (?:las )?polit|polit\w* (?:de acceso )?(?:que )?(?:existen )?(?:y )?no (?:estan )?registrad|\bpolicies\b", t_low):
            anclas += [(r"(?:^|/)app/Providers/AuthServiceProvider\.php$", "boot", "registro de policies ($policies)")]
        if re.search(r"permisos? (?:en|a) (?:las )?rutas|comprobacion de permisos|rutas de la api|middleware", t_low):
            anclas += [(r"(?:^|/)app/Http/Kernel\.php$", "", "middleware de rutas ($middlewareGroups)"),
                       (r"(?:^|/)routes/api\.php$", "", "grupo de rutas de la API")]
        if re.search(r"aislamiento|tenant|por proveedor|multi-?tenant|global scope", t_low):
            for c2 in d["codigo"]:
                if "/Models/" in c2["path"] and re.search(r"addGlobalScope\(\s*['\"]tenant|TenantScope|BelongsToTenant", c2["body"]):
                    _anchor(c2["path"], "booted", "aislamiento por tenant (global scope)", 0.8)
        for rx, nom, motivo in anclas:
            for c2 in d["codigo"]:
                if re.search(rx, c2["path"]):
                    _anchor(c2["path"], nom, motivo)
                    break
        cands.sort(key=lambda c: -c["score"])
        # "Listado de facturas" = the COLLECTION route `GET /invoices` and its handler.
        if set(terms) & {"listado", "lista", "listar", "index"}:
            otros = [vs for b, vs in terms.items() if b not in ("listado", "lista", "listar", "index")]
            top_sc = max((c["score"] for c in cands), default=1) or 1
            for r in d.get("rutas") or []:
                if r["verb"] != "GET" or "{" in r["route"].rsplit("/", 1)[-1]:
                    continue
                ult = r["route"].rstrip("/").rsplit("/", 1)[-1].lower()
                if not ult or not any(any(v in _partes(ult) or v == ult or v + "s" == ult for v in vs) for vs in otros):
                    continue
                cls = (r.get("clases") or [""])[0]
                for h in r["handlers"][:1]:
                    destino = next((m for m in d["metodos"] if m["name"] == h and (not cls or m["path"].endswith(f"/{cls}.php"))), None)
                    ruta_f = destino["path"] if destino else next((c2["path"] for c2 in d["codigo"] if cls and c2["path"].endswith(f"/{cls}.php")), None)
                    if not ruta_f:
                        continue
                    ex = next((x for x in cands if x["name"] == h and x["path"] == ruta_f), None)
                    via = f"listado: GET {r['route']}"
                    if ex:
                        ex["score"] = round(max(ex["score"], 0.95 * top_sc), 2); ex["via"] = via
                    else:
                        cands.append({"score": round(0.95 * top_sc, 2), "project": p, "name": h, "params": "",
                                      "ret": "", "cls": cls, "path": ruta_f, "hits": [], "capa": _layer(ruta_f), "via": via})
            cands.sort(key=lambda c: -c["score"])
        cands = _prefer_read_candidates(cands, terms, task)
        route = route_home[1] if route_home and route_home[0] == p else None
        if route:
            # A route change stays in its module; `getReview` shares a verb, not the change.
            module = route["path"].rsplit("/", 1)[0]
            cands = [c for c in cands if c["path"].rsplit("/", 1)[0].startswith(module)]
        elif route_home:
            # In the other projects only whoever calls that route is affected.
            calls = {(x["from"], x["file"]) for x in d["cruces"] if x["verb"] in (route_home[1]["verb"], "ALL")
                     and _norm(x["route"]) == _norm(route_home[1]["route"])}
            if calls:
                files = {file for _name, file in calls}
                cands = [c for c in cands if c["path"] in files]
                cands.sort(key=lambda c: (0 if (c["name"], c["path"]) in calls else 1, -c["score"]))
        operation = route or _named_operation(d, task)
        if operation:
            _anchor(operation["path"], operation["name"], f"la tarea ocurre en {operation['name']}", 1.1)
            for c in cands:
                if (c["name"], c["path"]) == (operation["name"], operation["path"]):
                    c["score"] = round(max(c["score"], 1.1 * max(x["score"] for x in cands)), 2)
            cands.sort(key=lambda c: -c["score"])
        # Diversity: at most 3 methods from the same file at the top. The rest go
        # to the bottom, they are not lost. Otherwise a controller with 6 handlers hid the Vue.
        por_fichero, arriba, abajo = {}, [], []
        for c in cands:
            por_fichero[c["path"]] = por_fichero.get(c["path"], 0) + 1
            (arriba if por_fichero[c["path"]] <= 3 else abajo).append(c)
        cands = arriba + abajo
        if _FIELD_ACTION_RE.search(_strip_accents(task or "").lower()):
            decl_cands = _field_declarations(d, task, terms, cands)
            if decl_cands:
                decl_keys = {(c.get("path"), c.get("name")) for c in decl_cands}
                cands = decl_cands + [c for c in cands
                                      if (c.get("path"), c.get("name")) not in decl_keys]
        tablas = {}
        for b in d["bd"]:
            for tb in b["tables"]:
                sc, hits = _score(set(tb.split("_")), tb, terms)
                if b["kind"] == "DB_SCHEMA":
                    # columns count: `suspendedMatches` is in `players`, not in the name
                    cols = b["raw"].split("COLUMNS:", 1)[-1].lower()
                    toks = {x for ident in re.findall(r"[A-Za-z_]\w+", b["raw"].split("COLUMNS:", 1)[-1])
                            for x in _partes(ident)}
                    sc2, hits2 = _score(toks, cols, terms)
                    sc, hits = sc + sc2, sorted(set(hits) | set(hits2))
                if sc:
                    e = tablas.setdefault(tb, {"score": 0, "hits": [], "lineas": []})
                    e["score"] = max(e["score"], sc)
                    e["hits"] = sorted(set(e["hits"]) | set(hits))
                    e["lineas"].append(b)
        rutas = []
        for r in d["rutas"]:
            sc, hits = _score(set(re.split(r"[/:{}\-_.]", r["route"].lower())) | {h.lower() for h in r["handlers"]},
                              r["route"].lower(), terms)
            if sc:
                rutas.append({**r, "score": sc, "hits": hits})
        rutas.sort(key=lambda r: -r["score"])
        evidencia = sum(c["score"] for c in cands[:8]) + \
            sum(sorted((v["score"] for v in tablas.values()), reverse=True)[:5]) + \
            sum(r["score"] for r in rutas[:5])
        # Coverage: a big project accumulates points by volume; what matters is
        # how many task concepts (non-generic) it covers. a Symfony monolith (28k chunks)
        # beat a microservice on "reglas de criticidad" without having `criticality`.
        especificos = [b for b in terms if b not in _GENERIC_VERBS]
        if especificos:
            cubiertos = {h for c in cands[:30] for h in c["hits"]} | {h for v in tablas.values() for h in v["hits"]}
            evidencia *= 0.3 + 0.7 * len(set(especificos) & cubiertos) / len(especificos)
        # The project's declared IDENTITY (package.json, Swagger titles, main.ts
        # header) counts: "en el CMS" -> a NestJS CMS ("Admin CMS Backend").
        ident_txt = " ".join(d.get("identidad") or []).lower()
        ident_hits = [b for b, vs in terms.items()
                      if any(re.search(r"\b" + re.escape(v) + r"\b", ident_txt) for v in vs if len(v) >= 3)
                      and b in ("cms", "panel", "admin", "backoffice", "front", "api", "cache", "ingesta")]
        por_project[p] = {"cands": cands, "tablas": tablas, "rutas": rutas, "evidencia": round(evidencia, 1),
                           "identidad": d.get("identidad") or [], "ident_hits": ident_hits,
                           # Provenance only: which ident_hits were INFERRED, never quoted from the task.
                           "ident_inferidas": [],
                           "terminos": sorted({h for c in cands[:30] for h in c["hits"]} |
                                              {h for v in tablas.values() for h in v["hits"]})}
    top = max((v["evidencia"] for v in por_project.values()), default=0) or 1
    for v in por_project.values():
        if v["ident_hits"]:
            v["evidencia"] = round(v["evidencia"] + 0.6 * top, 1)
    # INTERFACE task (modal, button, screen, view, component…): the front project weighs.
    ui = set(terms) & {"modal", "boton", "pantalla", "vista", "componente", "formulario", "tab", "pestana",
                       "front", "mostrar", "ocultar"}
    if ui:
        for p, v in por_project.items():
            d = load_state(table, p)
            rutas_c = [c["path"] for c in d.get("codigo", [])]
            n_ui = sum(1 for x in rutas_c if x.endswith((".tsx", ".vue", ".jsx")))
            if rutas_c and n_ui > 0.2 * len(rutas_c):
                # The monolith with Vue views (a Symfony monolith) does not weigh the same as the dedicated front
                # (Manage V3) in an interface task.
                # A dedicated front exposes no HTTP routes; a monolith with views does (499 in a Symfony monolith).
                factor = 0.4 if d.get("rutas") else 1.0
                v["evidencia"] = round(v["evidencia"] + 0.5 * top * len(ui) * factor, 1)
                v["ident_hits"] = sorted(set(v.get("ident_hits", [])) | {"interfaz"})
                # Inferred from UI paths, not a word the task wrote: keep the token and
                # score, but remember it is a selection signal, not a citation.
                v["ident_inferidas"] = sorted(set(v.get("ident_inferidas", [])) | {"interfaz"})
    if route_home and route_home[0] in por_project:
        home = por_project[route_home[0]]
        home["evidencia"] = round(max(v["evidencia"] for v in por_project.values()) + 1.0 * top, 1)
    # The task NAMES where the change goes: "the queries ... IN a Symfony monolith by calls to
    # the endpoint of a legacy Laravel microservice". The project after "en" is the one edited; the one after
    # "endpoint/servicio/api de" is the one called (it already exists). a real task made
    # the microservice primary by volume of evidence.
    sitio = _project_nombrado(task, list(por_project), r"\b(?:en|dentro de|desde)\s+(?:el\s+|la\s+)?")
    if sitio:
        por_project[sitio]["evidencia"] = round(por_project[sitio]["evidencia"] + 1.0 * top, 1)
        por_project[sitio]["ident_hits"] = sorted(set(por_project[sitio].get("ident_hits", [])) | {"la tarea lo nombra como sitio del cambio"})
        por_project[sitio]["ident_inferidas"] = sorted(set(por_project[sitio].get("ident_inferidas", []))
                                                       | {"la tarea lo nombra como sitio del cambio"})
    orden = sorted(por_project, key=lambda p: -por_project[p]["evidencia"])
    return {"terms": terms, "por_project": por_project, "orden": orden, "es_esquema": es_esquema}


def _project_nombrado(task: str, proyectos: list[str], prefijo: str) -> str | None:
    """Project the task names right after `prefijo` ("in a Symfony monolith").
    Matches by full name or without the prefix several projects share."""
    t = _strip_accents(task or "").lower()
    # Company prefix = first segment shared by 2+ queried projects
    # ("un grupo de microservicios-", "un grupo de servicios NestJS-"): the task usually omits it. Nothing hard-coded: the
    # RAG belongs to any user and their projects.
    primeros = [x.lower().split("-", 1)[0] for x in proyectos if "-" in x]
    comunes = {seg for seg in primeros if primeros.count(seg) >= 2}
    for p in sorted(proyectos, key=len, reverse=True):
        pl = p.lower()
        formas = {pl}
        for seg in comunes:
            if pl.startswith(seg + "-"):
                formas.add(pl[len(seg) + 1:])
            formas.add(pl.replace(seg + "-", ""))
        for f in formas:
            if len(f) >= 4 and re.search(prefijo + re.escape(f) + r"\b", t):
                return p
    return None


# ── Literal definition: path:line and body ───────────────────────────────
def definicion(d: dict, nombre: str, path: str) -> tuple[int | None, str]:
    rx = re.compile(r"^\s*(?:(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const|readonly)\s+)*"
                    + re.escape(nombre) + r"\s*(?:=\s*(?:async\s*)?\(|[(<])"
                    + r"|(?:export\s+)?(?:default\s+)?(?:abstract\s+)?"
                    r"(?:class|interface|type|enum|model|struct|trait)\s+" + re.escape(nombre) + r"\b)")
    trozos = sorted((c for c in d.get("codigo", []) if c["path"] == path), key=lambda c: c["line"])
    for k, c in enumerate(trozos):
        lines = c["body"].splitlines()
        for i, l in enumerate(lines):
            if rx.match(l):
                # Body: until the braces close (TS/PHP). A long component is split into several chunks
                # of the index; the body goes on in the next ones of the same file, so it is followed
                # across them instead of stopping where the first chunk ends (a planner got a
                # component without its render this way).
                sig = lines[i:]
                fin = c["line"] + len(lines)
                for c2 in trozos[k + 1:]:
                    l2s = c2["body"].splitlines()
                    if c2["line"] + len(l2s) <= fin:
                        continue
                    sig += l2s[max(0, fin - c2["line"]):]
                    fin = c2["line"] + len(l2s)
                prof, out = 0, []
                abierto = False
                for l2 in sig[:250]:
                    out.append(l2)
                    prof += l2.count("{") - l2.count("}")
                    abierto = abierto or "{" in l2
                    if abierto and prof <= 0:
                        break
                return c["line"] + i, "\n".join(out)
    return None, ""


_NOMBRES_GENERICOS = {"validate", "create", "update", "delete", "remove", "save", "find", "findAll", "findOne",
                      "get", "set", "handle", "execute", "run", "index", "show", "edit", "new", "process",
                      "build", "load", "store", "destroy", "all", "list", "__invoke", "invoke", "data", "mounted"}


def callers(d: dict, nombre: str, def_path: str) -> list[str]:
    rx_call = re.compile(r"(?:\.|\b)" + re.escape(nombre) + r"\s*\(")
    rx_def = re.compile(r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def)\s+)*"
                        + re.escape(nombre) + r"\s*[(<]")
    # Ambiguous name (`validate`, `create`, `update`... defined in several files):
    # a call by name is not enough. The caller has to name the CLASS (or its
    # injected variable, or a Symfony validator's constraint). Without this the
    # impact of ResourceExistsValidator::validate listed 15 controllers
    # that called the form's validate() (a real task, measured).
    defs = {m["path"] for m in d.get("metodos", []) if m["name"] == nombre}
    ancla = None
    if len(defs) > 1 or nombre in _NOMBRES_GENERICOS:
        stem = def_path.rsplit("/", 1)[-1].split(".")[0]
        base = re.sub(r"(Validator|Service|Repository|Controller|Handler|Helper)$", "", stem) or stem
        ancla = re.compile(rf"\b({re.escape(stem)}|{re.escape(stem[:1].lower() + stem[1:])}|{re.escape(base)})\b")
    out = []
    for c in d.get("codigo", []):
        if ancla is not None and not ancla.search(c["body"]):
            continue
        for i, l in enumerate(c["body"].splitlines()):
            if rx_call.search(l) and not rx_def.match(l):
                out.append(f"{c['path']}:{c['line'] + i}")
    # Symfony validator: the framework invokes it by its constraint (`@ResourceExists`
    # in a DTO/entity), not by name. The uses of the constraint are listed.
    stem = def_path.rsplit("/", 1)[-1].split(".")[0]
    if nombre == "validate" and stem.endswith("Validator"):
        rx_c = re.compile(rf"\b{re.escape(stem[:-9])}\b(?!Validator)")
        cons_path = def_path.replace(stem, stem[:-9])
        for c in d.get("codigo", []):
            if c["path"] in (def_path, cons_path):
                continue
            for i, l in enumerate(c["body"].splitlines()):
                if rx_c.search(l):
                    out.append(f"{c['path']}:{c['line'] + i} (constraint)")
    out = list(dict.fromkeys(out))
    return [r for r in out if not r.startswith(def_path + ":")][:12]


_CLASS_NAME_RE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+|final\s+)*"
                            r"(?:class|interface|trait|struct)\s+([A-Za-z_]\w+)", re.MULTILINE)
_COMMENT_RE = re.compile(r"\s*(?://|\*|/\*|#)")


def removed_names(old: dict[str, str], new: dict[str, str]) -> dict[str, str]:
    """{name: file} of the methods and functions a change removes or renames."""
    alive = {n for path, text in new.items() for n, _ in _naming.definidos(text, path)}
    return {n: path for path, text in old.items() if re.search(r"\.(ts|tsx|js|jsx|mjs|php|py|vue)$", path)
            for n, _ in _naming.definidos(text, path)
            if n not in alive and n not in _NOMBRES_GENERICOS and len(n) > 3}


def removed_symbol_findings(d: dict, old: dict[str, str], new: dict[str, str], root: str) -> list[str]:
    """Callers in this project of a method or function the change removed or renamed.

    `old`/`new`: path -> text of the changed files before and after. The compiler only checks
    the edited files, so a caller elsewhere breaks in silence. Few false alarms matter more
    than completeness: the name must be defined nowhere else, and the caller must still call it
    on disk and name the file or a class of the file that defined it.
    """
    elsewhere: dict[str, set[str]] = {}
    for m in d.get("metodos") or []:
        elsewhere.setdefault(m["name"], set()).add(m["path"])
    out = []
    for name, source in removed_names(old, new).items():
        if elsewhere.get(name, set()) - set(old) - {source}:
            continue
        call = re.compile(r"(?<![\w$])" + re.escape(name) + r"\s*\(")
        stem = re.sub(r"\.\w+$", "", source.rsplit("/", 1)[-1])
        anchors = re.compile(r"\b(?:" + "|".join(map(re.escape, [stem, *_CLASS_NAME_RE.findall(old[source])])) + r")\b")
        # Other files first: the compiler already points at the ones inside the edited file.
        files = dict.fromkeys(p for p in [*(c["path"] for c in d.get("codigo") or [] if call.search(c["body"])), *new]
                              if p != source)
        files[source] = None
        where = []
        for path in files:
            text = new.get(path)
            if text is None:
                try:
                    with open(os.path.join(root, path), encoding="utf-8", errors="ignore") as fh:
                        text = fh.read()
                except OSError:
                    continue
            if not call.search(text) or (path != source and not anchors.search(text)):
                continue
            lines = [str(i) for i, line in enumerate(text.splitlines(), 1)
                     if call.search(line) and not _COMMENT_RE.match(line)]
            if lines:
                where.append(f"`{path}:{lines[0]}`" + (f" (+{len(lines) - 1})" if lines[1:] else ""))
        if where:
            more = f" … (+{len(where) - 5})" if len(where) > 5 else ""
            out.append(f"- ⚠️ `{source}`: `{name}` ya no existe y lo siguen llamando: {', '.join(where[:5])}{more} "
                       "— actualízalos o conserva el nombre.")
    return out


def _norm(r: str) -> str:
    r = re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|\$\{[^}]*\}", "{}", (r or "").split("?")[0])
    return "/" + "/".join(x for x in r.strip("/").split("/") if x)


def _routes_match(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    return min(len(a), len(b)) > 6 and (a.endswith(b) or b.endswith(a))


# ── Propagation map (H12/H18/H14) ──────────────────────────────────────────
def propagacion(table, projects: list[str], principal: dict, todos: list[str]) -> list[str]:
    p, nombre, path = principal["project"], principal["name"], principal["path"]
    d = load_state(table, p)
    out = [f"**`{nombre}`** (`{path}`, {principal.get('capa') or 'sin capa'}) en `{p}`:"]
    # Upwards: callers, routes that expose it, who calls those routes
    calls = callers(d, nombre, path)
    if calls:
        out.append("- ⬆️ Lo llaman (literal): " + ", ".join(f"`{c}`" for c in calls[:8]))
    elif nombre == "validate" and path.rsplit("/", 1)[-1].split(".")[0].endswith("Validator"):
        _cons = path.rsplit("/", 1)[-1].split(".")[0][:-9]
        out.append(f"- ⬆️ Nadie lo llama por nombre: lo invoca Symfony al validar un objeto anotado con la "
                   f"constraint `@{_cons}` (en el docblock de la clase, que no se indexa). Buscar `{_cons}` "
                   f"en `src/Dto`/`src/Entity` antes de cambiar su contrato.")
    # The route that exposes it is the controller's whose handler CONTAINS the call:
    # the route declared just before the caller's line, in that same file.
    expone = []
    for cref in calls:
        cpath, cline = cref.rsplit(":", 1)
        previas = [r for r in d["rutas"] if r["path"] == cpath and r["line"] <= int(cline)]
        if previas:
            r = max(previas, key=lambda r: r["line"])
            if r not in expone:
                expone.append(r)
    _clase_def = path.rsplit("/", 1)[-1].split(".")[0]
    expone += [r for r in d["rutas"] if r["handlers"][:1] == [nombre] and r not in expone
               and (not r.get("clases") or _clase_def in r["clases"] or r["path"] == path)]
    for r in expone[:4]:
        out.append(f"- 🌐 Expuesto en `{r['verb']} {r['route']}` (`{r['path']}:{r['line']}`)")
        # Front of the SAME project (Symfony Encore: assets/js) that calls the route.
        for c in (d.get("cruces") or []):
            if re.search(r"\.(vue|tsx|jsx|js|ts)$", c.get("file") or "") and c["verb"] == r["verb"] \
                    and (_home_route(c["route"], r["route"]) or _routes_match(c["route"], r["route"])):
                out.append(f"  - ⬆️ La llama el front: `{c['file']}` (`{c['from']}`)")
        for q in todos:
            if q == p:
                continue
            dq = load_state(table, q)
            for c in (dq.get("cruces") or []):
                if c["verb"] == r["verb"] and _routes_match(c["route"], r["route"]) and c["to"] in (None, p):
                    via = f"gateway `{c['from']}`" if c["from"].startswith("gateway:") else f"`{c['from']}`"
                    out.append(f"  - ⬆️ `{q}` llama esta ruta desde {via} (`{c['file']}`)")
    # Eloquent observer of the models it receives (`Invoice $invoice` -> InvoiceObserver):
    # route-model binding leaves no "write to the table" that the extractor can see.
    _params = next((m["params"] for m in d.get("metodos", []) if m["name"] == nombre and m["path"] == path), "") \
        or " ".join(m["params"] for m in d.get("metodos", []) if m["path"] == path)   # symbol = the class
    for tipo in dict.fromkeys(re.findall(r"\b([A-Z]\w+)\s+\$\w+", _params or "")):
        _o = sorted({c["path"] for c in d.get("codigo", []) if c["path"].endswith(f"/{tipo}Observer.php")})
        if _o:
            out.append(f"- 👁️ El modelo `{tipo}` que recibe tiene observer: " + ", ".join(f"`{x}`" for x in _o)
                       + " (created/updated/deleted: saldos o estados pueden recalcularse ahí)")
    # View/component: which components it uses in its template (`<PaymentEditForm ...>`).
    if path.endswith(".vue"):
        _tags = set()
        for c in d.get("codigo", []):
            if c["path"] == path:
                _tags.update(re.findall(r"<([A-Z][A-Za-z0-9]+)", c["body"]))
        _comp = sorted({c["path"] for c in d.get("codigo", []) for t in _tags
                        if c["path"].endswith(f"/{t}.vue") and c["path"] != path})
        if _comp:
            out.append("- 🧩 Usa los componentes: " + ", ".join(f"`{x}`" for x in _comp[:8]))
    # Events: what this file emits / listens to and who else is in the chain.
    clase_evento = principal.get("cls") or ""
    _reg = next((c["path"] for c in d.get("codigo", []) if c["path"].endswith("EventServiceProvider.php")), None)
    for e in [e for e in d.get("eventos") or [] if e["path"] == path][:4]:
        otros = [o for o in d.get("eventos") or [] if o["event"] == e["event"] and o["path"] != path]
        emisores = [f"`{o['who']}` (`{o['path']}`)" for o in otros if o["kind"] == "emit"][:3]
        oyentes = [f"`{o['who']}` (`{o['path']}`)" for o in otros if o["kind"] == "listen"][:5]
        if e["kind"] == "listen":
            out.append(f"- ⚡ Escucha el evento `{e['event']}`"
                       + (f"; lo emite {', '.join(emisores)}" if emisores else "")
                       + (f"; también lo escuchan {', '.join(oyentes)} (el orden de registro importa: "
                          "si uno lanza una excepción, los siguientes no corren)" if oyentes else ""))
        else:
            # The event belongs to the method that emits it, not to its neighbours in the file.
            otro = e["who"] if e["who"] and e["who"] not in (nombre, clase_evento) else ""
            out.append((f"- ⚡ En este fichero, `{otro}` emite" if otro else "- ⚡ Emite")
                       + f" `{e['event']}`" + (f" → lo escuchan {', '.join(oyentes)}" if oyentes else
                                                      " (sin listeners indexados)"))
        if _reg:
            out.append(f"  - Registro de listeners del evento: `{_reg}` (`$listen` o auto-descubrimiento; "
                       "un registro doble ejecuta el listener dos veces)")
    # Downwards: tables it writes/reads and who else touches them (in every project)
    mis = [b for b in d["bd"] if b["method"] == nombre and b["path"] == path]
    for b in mis[:3]:
        out.append(f"- ⬇️ {b['kind']} `{b['ops']}` en tablas {', '.join(f'`{t}`' for t in b['tables'])}")
        for tb in b["tables"][:4]:
            otros = []
            for q in todos:
                for b2 in load_state(table, q).get("bd") or []:
                    if tb in b2["tables"] and not (q == p and b2["method"] == nombre):
                        if b2["kind"] == "DB_SCHEMA":
                            if q != p:
                                otros.append(f"{q}: entidad `{tb}` (misma tabla definida allí)")
                            continue
                        otros.append(f"{'' if q == p else q + ': '}`{b2['method']}` ({b2['kind']})")
            otros = list(dict.fromkeys(otros))
            if otros:
                compart = " — **tabla compartida entre proyectos**" if any(":" in o.split("`")[0] for o in otros) else ""
                out.append(f"  - `{tb}` también la tocan: " + ", ".join(otros[:8]) + compart)
            _obs = _table_observers(d, tb)
            if _obs:
                out.append(f"  - `{tb}` tiene observer de modelo: " + ", ".join(f"`{o}`" for o in _obs)
                           + " (reacciona a created/updated/deleted: lógica de saldo o estado puede vivir ahí)")
            lect = _lectores(d, tb, nombre)
            if lect:
                out.append(f"  - `{tb}` la LEEN (cambiar su forma o sus valores les afecta): " + ", ".join(lect[:8]))
    # Outgoing: HTTP calls from the file/method and who serves them
    # From the SAME file: by method name, `__invoke`/`handle` matched calls
    # from any other controller in the project.
    sal = [c for c in d["cruces"] if c["file"] == path or (c["file"].endswith("/" + path.split("/")[-1]) and c["from"] == nombre)]
    for c in sal[:5]:
        atiende = ""
        for q in todos:
            if q == p:
                continue
            dq = load_state(table, q)
            for r in dq.get("rutas") or []:
                if r["verb"] == c["verb"] and _routes_match(c["route"], r["route"]):
                    atiende = f" → atiende `{q}` `{r['path']}:{r['line']}` ({', '.join(r['handlers'][:2])})"
                    # If q is a gateway, follow to the internal service (second hop).
                    for g in dq.get("cruces") or []:
                        if g["from"].startswith("gateway:") and g["verb"] == c["verb"] and \
                                _routes_match("/" + g["from"].split(":", 1)[1], r["route"]) and g["to"]:
                            destino = load_state(table, g["to"]) if g["to"] in todos else {}
                            fin = next((x for x in destino.get("rutas") or []
                                        if x["verb"] == g["verb"] and _routes_match(g["route"], x["route"])), None)
                            atiende += (f" → `{g['to']}` `{g['verb']} {g['route']}`"
                                        + (f" (`{fin['path']}:{fin['line']}` {', '.join(fin['handlers'][:2])})" if fin else ""))
                            break
                    break
            if atiende:
                break
        out.append(f"- ➡️ Llama `{c['verb']} {c['route']}` desde `{c['from']}`{atiende}")
    # Injected dependencies (H5): from its class's literal constructor
    clase = principal.get("cls") or ""
    if not clase:
        clase = next((k for k, (_pr, pth) in d.get("ctor", {}).items() if pth == path), "")
    if clase in d.get("ctor", {}):
        params = d["ctor"][clase][0]
        deps = re.findall(r"(\w+)\s*:\s*([A-Z]\w*(?:<[^>]*>)?)", params)
        if deps:
            out.append(f"- 🔌 `{clase}` recibe por constructor (literal): "
                       + ", ".join(f"`{n}: {t}`" for n, t in deps[:10]))
    # Tests
    t = d["tests"].get(path)
    out.append(f"- 🧪 Tests: {t[:300]}" if t else "- 🧪 Tests: ninguno registrado para este fichero (crear).")
    return out


# ── Conventions by majority (H17) ──────────────────────────────────────────
def _php_rules(php: dict[str, str]) -> list[str]:
    def cuenta(rx, sobre=None):
        return [p for p, t in (sobre or php).items() if re.search(rx, t)]
    reglas = []
    firmas = re.findall(r"function\s+\w+\s*\(([^)]*)\)\s*(:\s*\??[\w\\]+)?", "\n".join(php.values()))
    params = [x.strip() for f, _ in firmas for x in f.split(",") if x.strip()]
    tipados = [x for x in params if re.match(r"\??[\w\\]+\s+(&\s*)?\$", x)]
    con_ret = [r for _, r in firmas if r]
    if params:
        reglas.append(f"- **Tipado PHP:** {len(tipados)} de {len(params)} parámetros con tipo, {len(con_ret)} de "
                      f"{len(firmas)} métodos con tipo de retorno. "
                      + ("Regla: **parámetros y retorno tipados** (`int $id`, `): JsonResponse`)."
                         if len(tipados) * 2 >= len(params) else "Mayoría sin tipo; tipar lo nuevo igualmente."))
    laravel = any("/Http/Controllers/" in p for p in php)
    log = cuenta(r"\$this->(logger|\w*[Ll]ogger)->(info|error|warning|debug|notice)\(|LoggerInterface|\bLog::\w+\(|\blogger\(\)")
    crudo = cuenta(r"\b(error_log|var_dump|print_r|dump|dd)\s*\(")
    reglas.append(f"- **Logging:** {'`Log::`/`logger()`' if laravel else '`LoggerInterface`/`$this->logger`'} en "
                  f"{len(log)} ficheros, `error_log`/`var_dump`/`dump` en {len(crudo)}. "
                  + (("Regla: **`Log::` de Laravel** (`Log::warning`, `Log::error` con contexto); nada de `dd`/`dump`."
                      if laravel else
                      "Regla: **inyectar `LoggerInterface`** (canal del módulo, p. ej. `$clientsLogger`); nada de "
                      "`var_dump`/`dump`.") if len(log) >= len(crudo) else "Seguir el patrón del módulo."))
    if laravel:
        ctrl = {p: t for p, t in php.items() if "/Http/Controllers/" in p}
        ctrl_q = cuenta(r"::(where|create|find|query)\(|DB::table\(|->save\(\)", ctrl) if ctrl else []
        capas = {k: sum(1 for p in php if f"/{k}/" in p) for k in
                 ("Actions", "Services", "Repositories", "Listeners", "Observers", "Jobs", "Policies", "Events")}
        ddd = sum(1 for p in php if re.search(r"(?:^|/)src/\w+Context/", p))
        reglas.append(f"- **Capas (Laravel):** {len(ctrl_q)} de {len(ctrl)} controladores consultan/escriben con Eloquent "
                      "directamente; " + ", ".join(f"{k} {v}" for k, v in capas.items() if v)
                      + (f"; {ddd} ficheros DDD en `src/*Context/` (Application/Domain/Infrastructure)" if ddd else "")
                      + ". Regla: seguir la capa del módulo que se toca (Action/Service o comando DDD), "
                        "efectos secundarios en Listeners/Observers, permisos en Policies.")
        excs = cuenta(r"throw new \w*(Exception|Error)\b")
        trycatch = cuenta(r"\btry\s*\{")
        reglas.append(f"- **Errores:** `throw new …Exception` en {len(excs)} ficheros, `try/catch` en {len(trycatch)}. "
                      "Seguir el patrón del módulo.")
        ids = re.findall(r"(?:function\s+|\$)([a-zA-Z_]\w+)", "\n".join(php.values()))
        es = [i for i in ids if re.search(r"(cion|mient|usuario|cliente|precio|nombre|fecha|monto|cuenta)", i.lower())]
        if ids:
            reglas.append(f"- **Idioma:** {len(ids) - len(es)} de {len(ids)} identificadores en inglés. Regla: "
                          "**nombres en inglés**, usando el vocabulario existente (ver glosario).")
        return reglas
    ctrl = {p: t for p, t in php.items() if "/Controller/" in p}
    ctrl_em = cuenta(r"EntityManagerInterface|->persist\(|->flush\(|createQueryBuilder", ctrl) if ctrl else []
    serv = {p: t for p, t in php.items() if "/Service/" in p}
    if ctrl:
        reglas.append(f"- **Capas (Symfony):** {len(ctrl_em)} de {len(ctrl)} controladores persisten o consultan "
                      f"directamente; hay {len(serv)} servicios en `src/Service`. "
                      + ("Regla: lógica nueva en un **servicio** (`src/Service`), el controlador recibe la "
                         "petición y delega; las consultas en el **repositorio** (`src/Repository`)."
                         if serv else "Seguir el patrón del controlador que se toca."))
    rutas = cuenta(r"@Route\(|#\[Route\(")
    seg = cuenta(r"@Security\(|@IsGranted\(|#\[IsGranted\(|denyAccessUnlessGranted")
    if rutas:
        reglas.append(f"- **Rutas y permisos:** {len(rutas)} ficheros con `@Route`, {len(seg)} con `@Security`/"
                      "`@IsGranted`. Regla: todo endpoint nuevo declara `@Route` con `name` y `methods`, y su "
                      "permiso con `@Security(\"is_granted('ROLE_...')\")` como sus vecinos.")
    excs = cuenta(r"throw new \w*(Exception|Error)\b")
    trycatch = cuenta(r"\btry\s*\{")
    reglas.append(f"- **Errores:** `throw new …Exception` en {len(excs)} ficheros, `try/catch` en {len(trycatch)}. "
                  "Seguir el patrón del módulo.")
    ids = re.findall(r"(?:function\s+|\$)([a-zA-Z_]\w+)", "\n".join(php.values()))
    es = [i for i in ids if re.search(r"(cion|mient|usuario|cliente|precio|nombre|fecha|monto|cuenta)", i.lower())]
    if ids:
        reglas.append(f"- **Idioma:** {len(ids) - len(es)} de {len(ids)} identificadores en inglés. Regla: "
                      "**nombres en inglés**, usando el vocabulario existente (ver glosario).")
    return reglas


def naming_patterns(d: dict) -> dict[str, dict]:
    return _naming.patterns(d.get("metodos", []))


def _project_config_dir(project: str, project_dir: str | None = None) -> str | None:
    """Directory used to resolve `[conventions]` of a project.

    The caller's known repo root wins; otherwise the current directory only
    when its basename is that project (never another project's config).
    """
    if project_dir:
        return project_dir
    try:
        cwd = os.getcwd()
    except OSError:
        return None
    return cwd if os.path.basename(os.path.normpath(cwd)) == project else None


def project_patterns(d: dict, project_dir: str | None = None) -> dict:
    """Every naming pattern of the project, measured on its own index (cached with `d`),
    with the user's own conventions from `[conventions]` config on top (they win)."""
    cfg_dir = _project_config_dir(str(d.get("project") or ""), project_dir)
    if ("_patrones" in d and time.time() - d.get("_patrones_t", 0) < 30
            and d.get("_patrones_dir") == cfg_dir):
        return d["_patrones"]
    d["_patrones_t"] = time.time()
    d["_patrones_dir"] = cfg_dir
    esquemas = [b["raw"] for b in d.get("bd", []) if b["kind"] == "DB_SCHEMA"]
    paths = [c["path"] for c in d.get("codigo", [])] + [m["path"] for m in d.get("metodos", [])]
    d["_patrones"] = {
        "metodos": naming_patterns(d),
        "bd": _naming.db_pattern(esquemas),
        "booleanas": _naming.booleans_pattern(_naming.booleanas(esquemas)),
        "ficheros": _naming.files_pattern(paths),
        "rutas": _naming.routes_pattern([r["route"] for r in d.get("rutas", [])]),
    }
    try:
        import novus_config as _cfg
        reglas = _cfg.conventions_rules(cfg_dir) if cfg_dir else {}
        if _cfg.memory_enabled():
            # Rules earlier versions kept in Engram still count; the config file wins.
            import novus_engram as _mem
            reglas = {**_mem.user_rules(str(d.get("project") or "")), **reglas}
        if reglas:
            _naming.apply_user_rules(d["_patrones"], reglas)
    except Exception:  # noqa: S110, BLE001 — invalid rules leave the measured pattern in charge
        pass
    return d["_patrones"]


def _names(d: dict, project_dir: str | None = None) -> list[str]:
    P = project_patterns(d, project_dir)
    pats = P["metodos"]
    varios = len(pats) > 1
    out: list[str] = []
    for fam, pat in pats.items():
        out += _naming.instrucciones(pat, fam if varios else None)
    out += _naming.instrucciones_bd(P["bd"])
    b = P["booleanas"]
    if b and b["share"] >= 0.7:
        out.append(f"- **Columnas booleanas:** {b['value'] if b['value'] != 'sin prefijo' else 'sin prefijo'} "
                   f"({b['share']:.0%}), p. ej. " + ", ".join(f"`{e}`" for e in b["examples"]) + ".")
    for fam, st in P["ficheros"]["styles"].items():
        if st["n"] >= 5 and st["share"] >= 0.7 and fam != "other":
            out.append(f"- **Ficheros{f' ({fam})' if len(P['ficheros']['styles']) > 1 else ''}:** "
                       f"{st['value']} ({st['share']:.0%}).")
    sufs = P["ficheros"]["suffixes"]
    if sufs:
        out.append("- **Sufijo por carpeta:** " + ", ".join(f"`{k}/` → `*.{v}.*`" for k, v in list(sufs.items())[:8])
                   + (" …" if len(sufs) > 8 else "") + ".")
    r = P["rutas"]
    if r and r["share"] >= 0.7:
        out.append(f"- **Rutas HTTP:** segmentos en {r['value']} ({r['share']:.0%}), p. ej. "
                   + ", ".join(f"`{e}`" for e in r["examples"][:2]) + ".")
    return out


_JS_SOURCE_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue")
_SWAGGER_DECL = re.compile(
    r"(?m)^\s*@Api(?:Property|Operation|Response|Body|Tags?|Param|Query|Header|BearerAuth)\w*\b")
_SWAGGER_IMPORT = re.compile(
    r"(?m)^\s*(?:import\b[^\n]*['\"]@nestjs/swagger['\"]"
    r"|const\s+\w+\s*=\s*require\(['\"]@nestjs/swagger['\"]\))")


def _source_without_literals(text: str) -> str:
    """Strip comments and template literals before looking for declarations."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"`(?:\\.|[^`\\])*`", "", text, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", text)


def conventions_por_mayoria(d: dict, project_dir: str | None = None) -> list[str]:
    por_fichero: dict[str, str] = {}
    for c in d.get("codigo", []):
        por_fichero[c["path"]] = por_fichero.get(c["path"], "") + "\n" + c["body"]
    fuentes = {p: t for p, t in por_fichero.items() if not re.search(r"\.(spec|test)\.|/migrations?/", p)}
    php = {p: t for p, t in fuentes.items() if p.endswith(".php")}
    if len(php) * 2 >= len(fuentes):
        # PHP project (a Symfony monolith): `any` and `console.*` do not apply to the backend; measuring them
        # over the front .vue files gave "majority with console.*" to a Symfony app with Monolog.
        return _php_rules(php) + _names(d, project_dir)
    # FQ.3: framework rules only vote on sources where that framework is real
    # code; naming Swagger/NestJS in a Python prompt is not evidence (Q1-2).
    js = {p: t for p, t in fuentes.items() if p.lower().endswith(_JS_SOURCE_EXT)}
    if not js:
        return _names(d, project_dir)
    n = len(js)

    def cuenta(rx):
        return [p for p, t in js.items() if re.search(rx, t)]

    reglas = []
    con_any = cuenta(r":\s*any\b|\bas any\b|<any>")
    reglas.append(f"- **Tipado:** {len(con_any)} de {n} ficheros usan `any` ({100 * len(con_any) // n}%). "
                  + ("Regla: **tipado fuerte, sin `any`**; los que lo usan son deuda — no imitar"
                     + (f" (p. ej. `{con_any[0]}`)" if con_any else "") + "."
                     if len(con_any) * 4 < n else "El proyecto usa `any` con frecuencia; aun así, preferir tipos."))
    consola = cuenta(r"\bconsole\.(log|error|warn|info)\(")
    logger = cuenta(r"\b(this\.logger|Logger|AppLogger|logger\.(info|error|warn))\b")
    if consola or logger:
        reglas.append(f"- **Logging:** logger del proyecto en {len(logger)} ficheros, `console.*` en {len(consola)}. "
                      + ("Regla: usar el **logger del proyecto**; `console.*` es deuda." if len(logger) >= len(consola)
                         else "Mayoría con `console.*`; si existe un logger, preferirlo."))
    serv = {p: t for p, t in js.items() if re.search(r"\.service\.", p)}
    serv_q = [p for p, t in serv.items() if re.search(r"createQueryBuilder|\.query\(|\bSELECT\b", t)]
    if serv:
        reglas.append(f"- **Capas:** {len(serv) - len(serv_q)} de {len(serv)} servicios no arman queries. "
                      + ("Regla: **las queries van en el repository**; el service orchestrator; el controller solo "
                         "recibe el DTO y delega." if len(serv_q) * 3 < len(serv) else
                         "Varios servicios arman queries; seguir el patrón del módulo que se toca."))
    ctrl = {p: t for p, t in js.items() if re.search(r"\.controller\.", p)}
    ctrl_mal = [p for p, t in ctrl.items() if re.search(r"Repository|createQueryBuilder|\.query\(", t)]
    if ctrl:
        reglas.append(f"- **Controllers:** {len(ctrl) - len(ctrl_mal)} de {len(ctrl)} sin acceso a datos. "
                      "Regla: nada de repositorios ni queries en el controller.")
    excs = cuenta(r"throw new \w*(Exception|Error)\b")
    trycatch = cuenta(r"\btry\s*\{")
    reglas.append(f"- **Errores:** `throw new …Exception` en {len(excs)} ficheros, `try/catch` en {len(trycatch)}. "
                  + ("Regla: lanzar las excepciones del proyecto y dejar el filtro global; try/catch solo para "
                     "recursos externos." if len(excs) >= len(trycatch) else "Seguir el patrón del módulo."))
    dtos = [p for p in js if re.search(r"\.dto\.", p)]
    valid = [p for p in dtos if re.search(r"@Is[A-Z]\w*\(", _source_without_literals(js[p]))]
    if dtos:
        reglas.append(f"- **DTOs:** {len(valid)} de {len(dtos)} con class-validator. Regla: todo DTO de entrada valida "
                      "con decoradores `@Is*`.")
    # P9-B/FQ.3: measured on every TS/JS source, but a decorator must be a
    # declaration, not a token inside a prompt, string or comment.
    swagger = [p for p, t in js.items()
               if _SWAGGER_DECL.search(_source_without_literals(t))
               or _SWAGGER_IMPORT.search(t)]
    if swagger:
        reglas.append(f"- **Swagger:** sí — {len(swagger)} fichero(s) usan decoradores o `@nestjs/swagger` "
                      f"(p. ej. `{swagger[0]}`). Regla: documentar DTOs/endpoints nuevos con "
                      "`@ApiProperty`/`@ApiOperation`.")
    else:
        reglas.append("- **Swagger:** no se detectó `@ApiProperty`/`@ApiOperation`/`@nestjs/swagger` en ningún "
                      "fichero TS/JS indexado; no añadir decoradores Swagger si el proyecto no los usa.")
    reglas += _names(d, project_dir)
    return reglas


# ── Code vs configuration vs infra (H20/H21) ──────────────────────────────
_CONFIG_VAR = re.compile(
    r"""process\.env\.([A-Z][A-Z0-9_]+)|get(?:<[^>]+>)?\(\s*['"]([A-Z][A-Z0-9_]+)['"]""",
)
_HTTP_CLIENT = re.compile(r"\b(?:HttpService|HttpModule|axios|fetch|baseURL)\b")
_TECH_ENV_PREFIX = {
    "postgres": "DB|DATABASE|PG|POSTGRES", "reader/writer": "READ|REPLICA|DB",
    "redis": r"(?:^|_)REDIS(?:_|$)", "mongo": "MONGO", "cognito": "COGNITO",
    "s3": "S3|BUCKET|AWS", "sqs": "SQS|QUEUE", "cookie": "COOKIE|SESSION|JWT",
    "logs a fichero": "LOG", "stripe": "STRIPE", "cloudfront": "CLOUDFRONT|CDN",
    "route53": "DOMAIN|HOST",
}


def _config_vars(source: str) -> list[str]:
    return [first or second for first, second in _CONFIG_VAR.findall(source)]


def tecnica(table, projects: list[str], task: str) -> list[str]:
    tl = _strip_accents(task.lower())
    piezas = [k for k, rx in _TECH_IN_TASK.items() if re.search(rx, tl)]
    if not piezas:
        return []
    out = []
    http_evidence = []
    for pieza in piezas:
        filas = []
        for p in projects:
            d = load_state(table, p)
            if not d or d.get("vacio"):
                continue
            rx = re.compile(_TECH[pieza])
            ficheros = sorted({c["path"] for c in d["codigo"] if rx.search(c["body"])})
            env_pattern = _TECH_ENV_PREFIX.get(pieza, "")
            envs = sorted({name for c in d["codigo"] if rx.search(c["body"])
                           for name in _config_vars(c["body"])
                           if env_pattern and re.search(env_pattern, name)})
            if pieza == "redis":
                for c in d["codigo"]:
                    lines = c["body"].splitlines()
                    for offset, source in enumerate(lines):
                        if not _HTTP_CLIENT.search(" ".join(lines[max(0, offset - 2):offset + 1])):
                            continue
                        for name in _config_vars(source):
                            http_evidence.append(f"  - `{p}`: cliente HTTP consume `{name}` en "
                                                  f"`{c['path']}:{c['line'] + offset}`.")
            config = [f for f in ficheros if re.search(r"config|data-source|main\.ts|module\.ts|\.env|logger", f)]
            if ficheros:
                filas.append(f"  - `{p}`: usa {pieza} en {len(ficheros)} ficheros"
                             + (f"; configuración en {', '.join(f'`{c}`' for c in config[:4])}" if config else "")
                             + (f"; variables {', '.join(f'`{e}`' for e in envs[:6])}" if envs else ""))
            else:
                filas.append(f"  - `{p}`: no aparece {pieza} en el código → no aplica (o se haría desde cero)")
        usados = [f for f in filas if "usa " in f]
        if not usados:
            veredicto = ("**solo infraestructura/AWS**: ningún proyecto lo referencia en código. Si existe un repo "
                         "de IaC (Terraform/CDK) no está indexado y no se puede verificar desde aquí.")
            if pieza in ("redis", "cookie", "reader/writer", "logs a fichero"):
                veredicto = ("**código nuevo**: ningún proyecto lo implementa todavía; hay que añadir el módulo/"
                             "configuración en cada proyecto que lo necesite.")
        else:
            veredicto = ("**configuración + código existente**: ya está en el código de "
                         + ", ".join(f.split("`")[1] for f in usados)
                         + "; el cambio va en sus ficheros de configuración y variables de entorno, más la infra.")
        out.append(f"- **{pieza}** → {veredicto}")
        out.extend(filas)
    if http_evidence:
        out.append("- **Configuración del cliente HTTP (evidencia literal)**")
        out.extend(list(dict.fromkeys(http_evidence))[:8])
    return out


# ── The task against the code (H11) ────────────────────────────────────────
def task_code_gap(task: str, cuerpos: list[tuple[str, str]]) -> list[str]:
    nums = re.findall(r"(\d+(?:[.,]\d+)?)\s*(%|por ciento|horas?|h\b|d[ií]as?|minutos?)", task.lower())
    if not nums or not cuerpos:
        return []
    out = []
    for valor, unidad in nums:
        es_pct = "%" in unidad or "ciento" in unidad
        rx = (re.compile(r"\b\d+(?:\.\d+)?\b(?=.*(?:pct|percent|%|/ ?100|\* ?0\.\d))|(?:pct|percent)\w*\s*=.*?\b\d+", re.IGNORECASE)
              if es_pct else re.compile(r"\b\d+\s*\*\s*60|\bhours?\b|expir|addHours|ttl|duration", re.IGNORECASE))
        hallado = []
        for ref, body in cuerpos:
            base_path, base_line = ref.rsplit(":", 1)
            for i, l in enumerate(body.splitlines()):
                if rx.search(l):
                    hallado.append(f"`{base_path}:{int(base_line) + i}` → `{l.strip()[:110]}`")
        if hallado:
            out.append(f"- La tarea pide **{valor}{unidad if es_pct else ' ' + unidad}**; en el código hoy:")
            out += [f"  - {h}" for h in hallado[:4]]
        else:
            out.append(f"- La tarea pide **{valor} {unidad}**; no hay nada equivalente en los métodos clave → es "
                       "lógica nueva (dónde va: ver plan).")
    return out


def role_by_evidence(d: dict, todos: dict) -> str:
    """What the project is according to its code: route prefixes, who it calls and who calls it."""
    pref = {}
    for r in d.get("rutas", []):
        seg = [x for x in r["route"].split("/") if x and not x.startswith((":", "{"))][:1]
        if seg:
            pref[seg[0]] = pref.get(seg[0], 0) + 1
    top = sorted(pref, key=lambda k: -pref[k])[:4]
    llama = {}
    for c in d.get("cruces", []):
        for q, dq in todos.items():
            if q != d["project"] and any(r["verb"] == c["verb"] and _routes_match(c["route"], r["route"])
                                         for r in dq.get("rutas", [])):
                llama[q] = llama.get(q, 0) + 1
                break
    lo_llaman = [q for q, dq in todos.items() if q != d["project"] and any(
        any(c["verb"] == r["verb"] and _routes_match(c["route"], r["route"]) for r in d.get("rutas", []))
        for c in dq.get("cruces", []))]
    partes = []
    if top:
        partes.append("expone " + ", ".join(f"/{k} ({pref[k]})" for k in top))
    if llama:
        partes.append("llama a " + ", ".join(f"`{q}` ({n})" for q, n in llama.items()))
    if lo_llaman:
        partes.append("lo llama " + ", ".join(f"`{q}`" for q in lo_llaman))
    return "; ".join(partes) or "sin rutas ni llamadas indexadas"


# ── Assembly: the sections that go BEFORE the plan ─────────────────────────
_RX_COMPARE = re.compile(r"\b(compar\w*|antes\b.*\bahora|diferencia\w*|versus|vs\.?|migra\w*|frente a)\b", re.IGNORECASE)


def comparison(table, res: dict, task: str) -> str:
    """COMPARISON question between projects the task names ("how automatic orders
    used to be made in a legacy Laravel microservice vs how they are processed now in
    a NestJS microservice"). The agent needs BOTH sides separately, with their
    literal code, and to know which concept does NOT exist in one of them — not an
    implementation guide of the project with the most evidence."""
    pp = res.get("por_project") or {}
    t = _strip_accents(task or "").lower()
    nombrados = [p for p in pp if re.search(r"(?<![\w-])" + re.escape(p.lower()) + r"(?![\w-])", t)]
    if len(nombrados) < 2 or not _RX_COMPARE.search(t):
        return ""
    tokens_nombre = {x for p in nombrados for x in re.split(r"[-_]", p.lower())}
    conceptos = [b for b in res["terms"] if b not in tokens_nombre and b not in _GENERIC_VERBS
                 and not set(res["terms"][b]) & tokens_nombre]
    out = ["## ⚖️ Comparación entre proyectos (cada lado por separado, literal del índice)",
           ("_La tarea pide comparar: abajo, lo que el índice tiene de cada proyecto. Lo que NO aparece "
            "en un lado se dice explícitamente (puede no existir allí)._\n")]
    for p in nombrados:
        d = load_state(table, p)
        v = pp[p]
        cubiertos = {h for c in v["cands"][:60] for h in c["hits"]} | {h for tv in v["tablas"].values() for h in tv["hits"]}
        faltan = [b for b in conceptos if b not in cubiertos]
        out.append(f"### `{p}`" + (f" — se declara «{v['identidad'][0]}»" if v.get("identidad") else ""))
        if faltan:
            out.append(f"- ❗ **Sin rastro en `{p}`**: {', '.join(f'*{b}*' for b in faltan)} "
                       f"(ni en nombres, cuerpos ni tablas indexadas).")
        # Logic, not documentation: Swagger decorators and DTOs are out.
        logica = [c for c in v["cands"] if not re.search(r"/swagger/|\.dto\.|\.decorator\.", c["path"])
                  and not re.search(r"(Swagger|Dto|DTO)$", c["name"])]
        tops = [c for c in logica if set(c["hits"]) & set(conceptos)][:5] or logica[:5]
        for c in tops:
            ln, _ = definicion(d, c["name"], c["path"])
            rr = [r for r in d.get("rutas") or [] if c["name"] in r["handlers"] and r["path"] == c["path"]]
            out.append(f"- `{c['name']}` (`{c['path']}:{ln or 1}`)"
                       + (f" — expuesto en `{rr[0]['verb']} {rr[0]['route']}`" if rr else ""))
        # Project endpoints on the concepts: how each thing is exposed (and used to be processed).
        vars_c = {x for b in conceptos for x in res["terms"][b] if len(x) > 3}
        eps = [r for r in d.get("rutas") or [] if any(x in r["route"].lower() for x in vars_c)][:8]
        if eps:
            out.append("- Endpoints: " + "; ".join(f"`{r['verb']} {r['route']}` → {', '.join(r['handlers'][:1]) or '?'}"
                                                   f" (`{r['path']}:{r['line']}`)" for r in eps))
        tbs = sorted(v["tablas"].items(), key=lambda kv: -kv[1]["score"])[:5]
        if tbs:
            out.append("- Tablas: " + ", ".join(f"`{tb}`" for tb, _ in tbs))
        for c in tops[:2]:
            ln, body = definicion(d, c["name"], c["path"])
            if body:
                lin = body.splitlines()
                ext = "php" if c["path"].endswith(".php") else "ts"
                out.append(f"\n`{c['path']}:{ln}` — `{c['name']}`\n```{ext}\n" + "\n".join(lin[:40])
                           + ("\n// … (sigue)" if len(lin) > 40 else "") + "\n```")
        out.append("")
    return "\n".join(out)


_RX_MIGRATION = re.compile(r"(^|/)(migrations?|db/migrations|database/migrations|prisma/migrations)/[^/]+$")


def _next_migration_name(nombre: str) -> str:
    """The name the next migration would take, from the last one's numbering."""
    m = re.match(r"(\d+)", nombre)
    if not m:
        return "con el mismo formato de nombre"
    num = m.group(1)
    if len(num) >= 8:            # a timestamp (Laravel, Prisma, TypeORM): same format, newer date
        return "con el mismo formato de fecha en el nombre"
    return f"`{str(int(num) + 1).zfill(len(num))}_…`"


def migraciones_de(datos: dict, proyectos: list[str], tablas: list[str]) -> list[str]:
    """How each project changes its schema: the migration folder, the last migration and which
    migration creates each table of the task. Without this a model that only reads the entity
    adds the column there and forgets the migration (measured with a small model)."""
    out = []
    for p in proyectos:
        d = datos.get(p) or {}
        rutas = sorted({c["path"] for c in d.get("codigo", []) if _RX_MIGRATION.search(c["path"])})
        if not rutas:
            continue
        carpeta = rutas[-1].rsplit("/", 1)[0]
        ultima = rutas[-1]
        crea = []
        for tb in tablas:
            rx = re.compile(rf"\b(CREATE|ALTER)\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?[`\"']?{re.escape(tb)}\b|create\(\s*['\"]{re.escape(tb)}['\"]",
                            re.IGNORECASE)
            donde = sorted({c["path"] for c in d.get("codigo", []) if c["path"] in rutas and rx.search(c["body"])})
            if donde:
                crea.append(f"`{tb}` en " + ", ".join(f"`{x}`" for x in donde[:3]))
        out.append(f"- 🧱 `{p}` cambia el esquema con **migraciones** en `{carpeta}/` ({len(rutas)}; la última "
                   f"`{ultima}`)" + (f". Tablas de la tarea: {'; '.join(crea)}" if crea else "")
                   + f". **Un cambio de columnas lleva una migración nueva** ({_next_migration_name(ultima.rsplit('/', 1)[-1])}) "
                   "además de la entidad.")
    return out


# ── What the task stores: a column lives in the entity AND in a migration ──
_STORE_RE = re.compile(
    r"\b(?:store|save|persist|record)\b[^.;\n]{0,80}?\b(?:on|in|into|for|with)\s+(?:the|each|every|an?|its)\s+([a-z_]{3,})"
    r"|\b(?:guard|almacen|registr)\w*\b[^.;\n]{0,80}?\b(?:en|con)\s+(?:el|la|los|las|cada|un|una|su)\s+([a-z_]{3,})")
_NEW_COLUMN_RE = re.compile(
    r"\b(?:add|new|anad\w*|agreg\w*|nuev[oa])\b[^.;\n]{0,60}?\b(?:field|column|attribute|property|campo|columna|atributo|propiedad)\b"
    r"[^.;\n]{0,60}?\b(?:to|on|in|of|a|al|en|de|del)\s+(?:(?:the|each|every|an?|el|la|los|las|cada)\s+)?([a-z_]{3,})")


def storage_change(d: dict, task: str, cands: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """(entities to modify, migrations to create) when the task changes what is stored.

    Two cases: the task stores something new on an entity, or it renames, removes or
    retypes a declared field (`cands` starts with its declaration). Projects without
    migrations return no migration; the entity alone is still reported.
    """
    schemas = [b for b in d.get("bd", []) if b["kind"] == "DB_SCHEMA" and b.get("tables")]
    if not schemas:
        return [], []
    low = _strip_accents(task or "").lower()
    tables: list[tuple[str, str]] = []   # (table, path of its entity)
    for rx in (_STORE_RE, _NEW_COLUMN_RE):
        for m in rx.finditer(low):
            word = next(g for g in m.groups() if g)
            key = _glossary_key(word) or _glossary_key(_singular(word))
            names = {_singular(v) for v in {word, *(GLOSSARY_ES_EN[key] if key else ())}}
            tables += [(b["tables"][0], b["path"]) for b in schemas if _singular(b["tables"][0].lower()) in names]
    if _FIELD_ACTION_RE.search(low):
        declared = {c["path"] for c in cands or [] if "declaración del campo" in (c.get("via") or "")}
        # A Laravel table is declared in its migration and its model is another file.
        owners = {_entity_stem(p) for p in declared if not _RX_MIGRATION.search(p)}
        tables += [(b["tables"][0], b["path"]) for b in schemas
                   if b["path"] in declared or (_RX_MIGRATION.search(b["path"]) and _singular(_kebab(b["tables"][0])) in owners)]
    entities, creates = [], []
    migrations = sorted({c["path"] for c in d.get("codigo", []) if _RX_MIGRATION.search(c["path"])})
    for table, path in dict.fromkeys(tables):
        if not _RX_MIGRATION.search(path) and path not in entities:
            entities.append(path)
        if migrations:
            folder, last = migrations[-1].rsplit("/", 1)
            line = (f"- Migración nueva en `{folder}/` ({_next_migration_name(last)}) para la tabla `{table}`: "
                    "las migraciones existentes no se editan.")
            if line not in creates:
                creates.append(line)
    return entities[:2], creates[:2]


def field_uses(table, projects: list[str], task: str, cands: list[dict] | None = None, callers=None) -> dict:
    """Every literal use of the field a task renames, removes or retypes, in every project.

    {"fields": [names], "uses": {project: {path: [lines]}}, "check": same shape}; empty when
    the task does not change a declared field. The column form counts too (`isPaid` is
    `is_paid` in SQL). `check` holds the same name outside the files of the entity that
    declares it: `total` exists in orders and in invoices, and only one of them changes.
    `callers(path)` gives the (project, file) pairs that call the endpoints next to a declaration.
    """
    if not _FIELD_ACTION_RE.search(_strip_accents(task or "").lower()):
        return {}
    declared = {m for c in cands or [] for m in re.findall(r"declaración del campo `([^`]+)`", c.get("via") or "")}
    if not declared:
        return {}
    forms = {f for x in declared for f in _case_forms(x)}
    rx = re.compile(r"(?<![\w$])(?:" + "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True)) + r")(?![\w$])")
    states = {p: load_state(table, p) or {} for p in projects}
    owners = {_entity_stem(c["path"]) for c in cands or []
              if c.get("path") and "declaración del campo" in (c.get("via") or "")}
    entities = {_entity_stem(b["path"]) for d in states.values() for b in d.get("bd", [])
                if b.get("kind") == "DB_SCHEMA" and not _RX_MIGRATION.search(b.get("path") or "")}
    names = "|".join(re.escape(o) for o in sorted(owners))
    own_path = re.compile(rf"(?:^|[/._-])(?:{names})(?:e?s)?(?=[/._-]|$)")
    # `order-line` is another entity even though it starts with `order`.
    longer = "|".join(re.escape(e) for e in sorted(entities) if any(e.startswith(o + "-") for o in owners))
    other_path = re.compile(rf"(?:^|[/._-])(?:{longer})(?:e?s)?(?=[/._-]|$)") if longer else None
    linked = {pair for c in cands or [] if callers and c.get("path") and "declaración del campo" in (c.get("via") or "")
              for pair in callers(c["path"])}
    # `currentUser.image` and `user.image` are the same field.
    own_access = re.compile(rf"(?:\b|(?<=[a-z]))(?:{names})\w*[?!]?\.(?:" + "|".join(map(re.escape, forms)) + r")\b", re.IGNORECASE)

    def _declares_owner(body: str) -> bool:
        """The field sits in a type named after the entity (`interface InventoryMovement`),
        whatever the file is called (`src/api/inventory.ts`)."""
        current = ""
        for text in body.splitlines():
            if m := _CLASS_DECL_RE.match(text):
                parts = _kebab(m.group(1)).split("-")
                current = _singular("-".join(x for x in parts if x not in _ENTITY_NOISE))
            if current in owners and rx.search(text):
                return True
        return False

    def _belongs(path: str, body: str) -> bool:
        kebab = _kebab(path)
        if not owners or own_access.search(body) or _declares_owner(body):
            return True
        return bool(own_path.search(kebab)) and not (other_path and other_path.search(kebab))

    uses: dict[str, dict[str, list[int]]] = {}
    check: dict[str, dict[str, list[int]]] = {}
    for p, d in states.items():
        found: dict[str, list[int]] = {}
        sure: set[str] = set()
        for c in d.get("codigo", []):
            body = c.get("body") or ""
            lines = [(c.get("line") or 1) + i for i, text in enumerate(body.splitlines()) if rx.search(text)]
            if lines:
                known = found.setdefault(c["path"], [])
                known += [n for n in lines if n not in known]
                if (p, c["path"]) in linked or _belongs(c["path"], body):
                    sure.add(c["path"])
        for path in sorted(found):
            (uses if path in sure else check).setdefault(p, {})[path] = sorted(found[path])
    return {"fields": sorted(declared), "uses": uses, "check": check}


def _kebab(text: str) -> str:
    """`src/views/OrderDetail.vue` -> `src/views/order-detail.vue`."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", text or "").lower().replace("_", "-")


def _entity_stem(path: str) -> str:
    """The entity a file declares, singular and in kebab-case: `order-line.entity.ts` -> `order-line`."""
    stem = _kebab((path or "").rsplit("/", 1)[-1]).split(".", 1)[0]
    return _singular(re.sub(r"(?<=[a-z])-(?:transformer|resource|serializer)s?$", "", stem))


_EXPIRY_CALL = re.compile(
    r"\b(?:p?expire(?:at)?|setex|psetex|ttl|expires?At|expires?In|expiration)\b"
    r"""|['"](?:EXAT|PXAT|EX|PX)['"]""", re.IGNORECASE,
)


# ── Rule A: structural selection of a resource's write operations ──────────
# The read/write values are the glossary CRUD values (novus_glossary.py),
# describing ACTS. A task never seeds this selection with its own CRUD words:
# tokens come only from the task + the existing glossary, and the indexed table
# catalog is never added to them. Ordering is a separate structural key: it
# never enters `_score` and adds no bonus, synonym, weight or cap.
_OPS_READ = frozenset({"query", "list", "get", "fetch", "find", "show", "filter", "sort", "search", "read"})
_OPS_WRITE = frozenset({"create", "edit", "delete", "send", "register", "manage", "handle",
                        "process", "generate", "assign", "upload", "approve", "reject", "cancel", "sync"})
_OPS_SQL_WRITE = frozenset({"insert", "update", "delete", "save", "upsert", "create", "remove"})


def _op_module_stem(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]


def _op_singular(table: str) -> str:
    return table.lower().rstrip("s")


def _op_tokens(task: str) -> set[str]:
    """Tokens from the task + the existing glossary only; never the table catalog."""
    raw = set(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ_]{4,}", _strip_accents(task).lower()))
    for variants in terminos(task).values():
        raw |= {v for v in variants if len(v) >= 4 and v not in _STOP}
    return raw


def _op_crud_values(task: str) -> set[str]:
    values = set()
    for base, variants in terminos(task).items():
        values.add(base)
        values |= set(variants)
    return {v.lower() for v in values}


def _op_read_only(task: str) -> bool:
    """A task naming only read acts promotes no write operation."""
    values = _op_crud_values(task) | _op_tokens(task)
    return bool(values & _OPS_READ) and not bool(values & _OPS_WRITE)


def _op_write_ops(data: dict) -> set[str]:
    """Write verbs derived from the index's SQL evidence, not from task words."""
    found: set[str] = set()
    for row in data.get("bd", []):
        if row["kind"] != "DB_IMPACT" or not row.get("tables"):
            continue
        raw = (row.get("raw") or "").lower()
        if re.search(r"create table|alter table|drop table", raw):
            continue
        if not re.search(r"insert|update|delete|save|upsert", raw):
            continue
        for tok in re.split(r"[,|\s\[\]]+", (row.get("ops") or "").lower()):
            if tok in _OPS_SQL_WRITE:
                found.add(tok)
    return found


def _op_primary_table(row: dict) -> str:
    return row["tables"][0] if row.get("tables") else ""


def _op_explicit_modules(task: str, data: dict) -> set[str]:
    """An explicit file (with extension) or exact PascalCase symbol fixes a module."""
    low = _strip_accents(task).lower()
    stems: set[str] = set()
    for chunk in data.get("codigo", []):
        rel = chunk["path"].replace("\\", "/").rsplit("/", 1)[-1]
        if len(rel) >= 5 and re.search(re.escape(rel.lower()), low):
            stems.add(rel.rsplit(".", 1)[0])
    for sym in re.findall(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b", task):
        for method in data.get("metodos", []):
            if method.get("name") == sym:
                stems.add(_op_module_stem(method["path"]))
    return stems


def _op_choose_resource(task: str, data: dict) -> tuple[str | None, str | None, str]:
    """(table, module|None, mode); table None means ambiguous — promote nothing."""
    explicit = _op_explicit_modules(task, data)
    if explicit:
        stems = sorted(explicit)
        if len(stems) != 1:
            return None, None, "explicit-ambiguous"
        module = stems[0]
        counts: dict[str, int] = {}
        for row in data.get("bd", []):
            if row["kind"] != "DB_IMPACT" or not _op_primary_table(row):
                continue
            if _op_module_stem(row["path"]) == module:
                table = _op_singular(_op_primary_table(row))
                counts[table] = counts.get(table, 0) + 1
        if not counts:
            return None, module, "explicit-no-primary-table"
        top = max(counts.values())
        winners = sorted(t for t, n in counts.items() if n == top)
        if len(winners) != 1:
            return None, module, "explicit-ambiguous-primary"
        return winners[0], module, "explicit"
    tokens = _op_tokens(task)
    low = _strip_accents(task).lower()
    counts = {}
    for row in data.get("bd", []):
        if row["kind"] != "DB_IMPACT" or not _op_primary_table(row):
            continue
        table = _op_singular(_op_primary_table(row))
        # Exact singular/plural only: "notebooks" must not match "note".
        if any(v == table or v == table + "s" or table == v + "s" for v in tokens):
            counts[table] = counts.get(table, 0) + 1
    if not counts:
        return None, None, "none"
    top = max(counts.values())
    winners = sorted(t for t, n in counts.items() if n == top)
    if len(winners) > 1:
        def position(table: str) -> int:
            hits = [low.find(x) for x in (table, table + "s") if low.find(x) >= 0]
            return min(hits) if hits else 10 ** 6
        winners.sort(key=position)
        if position(winners[0]) == position(winners[1]):
            return None, None, "ambiguous"
    table = winners[0]
    modules = sorted({_op_module_stem(row["path"]) for row in data.get("bd", [])
                      if row["kind"] == "DB_IMPACT" and _op_singular(_op_primary_table(row)) == table})
    return table, (modules[0] if len(modules) == 1 else None), "dominant"


def _op_eligible(data: dict, table: str | None, module: str | None) -> list[dict]:
    writes = _op_write_ops(data)
    handlers = {h for r in data.get("rutas", []) for h in r.get("handlers", [])
                if h not in ("res", "async", "next")}
    found: list[dict] = []
    declared = {(m["name"], m["path"]): m.get("cls", "") for m in data.get("metodos", [])}
    for row in data.get("bd", []):
        if row["kind"] != "DB_IMPACT" or not _op_primary_table(row):
            continue
        if _op_singular(_op_primary_table(row)) != table:
            continue
        if module and _op_module_stem(row["path"]) != module:
            continue
        # Only a method that is a handler of an existing route qualifies:
        # an unrouted write (notes.repo.ts.update:107) stays out — union with
        # every DB_IMPACT row would over-promote. No weights, no new cap.
        if row["method"] not in handlers:
            continue
        ops = {t for t in re.split(r"[,|\s\[\]]+", (row.get("ops") or "").lower()) if t in writes}
        if not ops:
            continue
        path = row["path"].replace("\\", "/").lower()
        if path.startswith("src/client/") or path.endswith((".tsx", ".vue", ".jsx")):
            continue
        line, body = definicion(data, row["method"], row["path"])
        cls = declared.get((row["method"], row["path"]), "")
        if not line and (row["method"], row["path"]) not in declared:
            continue
        found.append({"method": row["method"], "path": row["path"], "cls": cls,
                      "ops": sorted(ops), "tables": row["tables"], "line": line, "body": body})
    return found


def _op_order(ops: list[dict], task: str) -> list[dict]:
    """Structural key (token matches in method/path, then path, then method)."""
    tokens = _op_tokens(task)

    def key(op: dict) -> tuple[int, str, str]:
        hits = sum(1 for x in re.findall(r"[A-Za-z]{4,}", op["method"] + " " + op["path"].lower())
                   if x.lower() in tokens)
        return (-hits, op["path"], op["method"])

    return sorted(ops, key=key)


def _structural_operations(data: dict, task: str) -> list[dict]:
    """Rule A operations, ordered; empty when read-only or ambiguous.

    The resource and its verbs come from the index, never from ticket CRUD
    words. This is a separate structural ranking: `_score` is untouched.
    """
    if _op_read_only(task):
        return []
    table, module, _mode = _op_choose_resource(task, data)
    if not table:
        return []
    return _op_order(_op_eligible(data, table, module), task)


def _structural_operation_evidence(project: str, data: dict, task: str,
                                   ops: list[dict] | None = None) -> list[str]:
    """Emit Rule A operations in `_operation_evidence`'s format.

    Promoted operations are emitted as `Cuerpo completo:` pointers. The first
    two recoverable ones also take the existing `cuerpos[:2]` literal-body
    slots in `sections()`, so the guide's change points are the writes, not a
    component that only renders them. No new cap, no change to `_score`.
    """
    entries: list[str] = []
    for op in (ops if ops is not None else _structural_operations(data, task)):
        ref = f"{op['path']}:{op['line']}" if op["line"] else op["path"]
        qualified = f"{op['cls']}.{op['method']}" if op["cls"] else op["method"]
        detail = "; ".join(f"{verb} → {', '.join(op['tables'])}" for verb in op["ops"])
        if op["body"]:
            detail += " · Cuerpo completo: " + _body_query(project, qualified, op["path"])
        else:
            detail += " · **[CUERPO NO INDEXADO]** · Lanzar: " + _body_query(project, qualified, op["path"])
        entries.append(f"- `{project}` · `{qualified}` · `{ref}` {detail}".rstrip())
    return entries


def _operation_evidence(res: dict, data: dict, task: str = "") -> list[str]:
    entries, expirations, expiry_inputs = [], [], []
    for project in res["orden"]:
        candidates = res["por_project"][project]
        indexed = data[project]
        routes = candidates["rutas"][:8]
        write_paths = {r["path"] for r in routes if r["verb"] in {"POST", "PUT", "PATCH", "DELETE"}}
        related = [r for r in indexed.get("rutas", [])
                   if r["path"] in write_paths and r["verb"] in {"POST", "PUT", "PATCH", "DELETE"}]
        route_keys = {(r["verb"], r["route"], r["path"]) for r in routes}
        routes = routes + [r for r in related if (r["verb"], r["route"], r["path"]) not in route_keys][:6]
        handlers = {handler for route in routes for handler in route["handlers"]}
        matches = [c for c in candidates["cands"] if c["name"] in handlers]
        matches += [c for c in indexed.get("metodos", []) if c["name"] in handlers
                    and any(c["path"].rsplit("/", 1)[0] == path.rsplit("/", 1)[0] for path in write_paths)]
        if candidates["cands"]:
            score = candidates["cands"][0]["score"]
            matches += [c for c in candidates["cands"][:12] if c["score"] >= score * 0.55]
        for route in routes:
            entries.append(f"- `{project}` · `{route['verb']} {route['route']}` "
                           f"→ `{', '.join(dict.fromkeys(route['handlers']))}` · `{route['path']}:{route['line']}`")
        # Rule A: a structural ranking separate from the lexical one below.
        structural = _structural_operations(indexed, task)
        entries.extend(_structural_operation_evidence(project, indexed, task, structural))
        seen = {(op["method"], op["path"]) for op in structural}
        for c in matches:
            name, path = c["name"], c["path"]
            if (name, path) in seen or not re.fullmatch(r"\w+", name) or name == c.get("cls"):
                continue
            seen.add((name, path))
            line, body = definicion(indexed, name, path)
            qualified = f"{c['cls']}.{name}" if c.get("cls") else name
            ref = f"{path}:{line}" if line else path
            operations = [f"{item['ops']} → {', '.join(item['tables'])}"
                          for item in indexed.get("bd", [])
                          if item["kind"] == "DB_IMPACT" and item["method"] == name and item["path"] == path]
            detail = "; ".join(operations)
            if body:
                detail += " · Cuerpo completo: " + _body_query(project, qualified, path)
            else:
                detail += " · **[CUERPO NO INDEXADO]** · Lanzar: " + _body_query(project, qualified, path)
            entries.append(f"- `{project}` · `{qualified}` · `{ref}` {detail}".rstrip())
            lines = body.splitlines()
            guards = [i for i, source in enumerate(lines)
                      if re.search(r"\bif\b", source)
                      and re.search(r"\b(?:throw|raise)\b", " ".join(lines[i:i + 3]))][:2]
            for i in guards:
                entries.append(f"  - Restricción literal · `{path}:{line + i}` · `{lines[i].strip()}`")
            for offset, source in enumerate(lines):
                if _EXPIRY_CALL.search(source):
                    expirations.append(f"- `{project}` · `{path}:{line + offset}` · `{source.strip()}`")
        if re.search(r"\b(?:ttl|expir\w*|caduc\w*)\b", task, re.IGNORECASE):
            for chunk in indexed.get("codigo", []):
                for offset, source in enumerate(chunk["body"].splitlines()):
                    if re.search(r"\b(?:endDate|endsAt|expiresAt|expirationDate)\??\s*:\s*(?:Date|datetime)\b", source) \
                            and any(term.lower() in chunk["path"].lower()
                                    for terms in res.get("terms", {}).values() for term in terms if len(term) >= 4):
                            expiry_inputs.append(f"- `{project}` · `{chunk['path']}:{chunk['line'] + offset}` "
                                                 f"· `{source.strip()}`")
    ttl = "\n".join(dict.fromkeys(expirations)) or "NO_DATA: no se recuperó evidencia directa de expiración."
    if expiry_inputs:
        ttl += ("\n\nFechas indexadas para calcular el TTL solicitado; verifica cuál corresponde al contador:\n"
                + "\n".join(list(dict.fromkeys(expiry_inputs))[:8]))
    return [
        "## Puntos de entrada alternativos y operaciones por proyecto\n\n"
        + ("\n".join(dict.fromkeys(entries)) or "NO_DATA: no se recuperaron operaciones para este alcance."),
        "## Expiración y TTL\n\n" + ttl,
    ]


def _body_query(project: str, qualified: str, path: str) -> str:
    query = json.dumps(f"show me the snippet of {qualified} in {path}")
    return f'`search_novus_knowledge({query}, type_filter="code", projects=[{json.dumps(project)}])`'


def sections(table, res: dict, primary: str, projects: list[str], task: str,
             project_dir: str | None = None) -> str:
    pp = res.get("por_project") or {}
    if not pp:
        return ""
    out: list[str] = []
    cmp_ = comparison(table, res, task)
    if cmp_:
        out.append(cmp_)
    top_ev = max((v["evidencia"] for v in pp.values()), default=0) or 1
    datos = {p: load_state(table, p) for p in pp}
    # P57b — the uncertainty of a rejected ROUTES contract is provenance, not
    # absence: it is emitted even when ANOTHER contract of the same project
    # yielded valid routes. Canonical ES here; `in_language` translates it with
    # the existing i18n mechanism, and it is snapshotted in the cached guide.
    avisos_rutas = [
        f"- ⚠️ `{p}`: {aviso}"
        for p in res["orden"]
        for aviso in (datos[p].get("rutas_avisos") or [])
    ]

    def ref(c):
        ln, _ = definicion(datos[c["project"]], c["name"], c["path"])
        return f"{c['path']}:{ln}" if ln else c["path"]

    # 1. Where each concept lives (H13/H16)
    glos, ausentes = [], []
    for base, variantes in res["terms"].items():
        if base in _CONCEPT_NOISE:
            continue
        # Pick the best candidate for THIS concept from the whole list, not
        # from the global top 40. A UI label learned from the index ("Sincronizando
        # 1 transacción...") points at one component that generic words can push
        # far down the global ranking; the concept still deserves its own line.
        raw = [c for p in res["orden"] for c in pp[p]["cands"] if base in c["hits"]]
        # A concept is not "where the code lives" when its only hits are SQL plumbing
        # (`check`, `coalesce`, `and`) or a migration that merely mentions the word: on
        # flask every task word pointed at `supabase/migrations` (`round`, `count`, `when`).
        hits = [c for c in raw
                if str(c.get("name", "")).split(".")[-1] not in _CONCEPT_NOISE
                and "/migrations/" not in str(c.get("path", "")).replace("\\", "/")
                and not str(c.get("path", "")).lower().endswith(".sql")]
        # A concept whose learned alias is LITERALLY in the symbol's name or
        # path beats a high-scoring body mention. The UI label "Sincronizando
        # 1 transacción..." resolves to `StatusBanners` this way, even though
        # a generic scorer ranks notification services above the component.
        def _named(c: dict, variantes=variantes) -> bool:
            toks = set(_partes(str(c.get("name") or "")))
            toks |= set(re.split(r"[/._\-]", str(c.get("path") or "").lower()))
            # `frontend` is a directory, not the concept: counting it made
            # every frontend candidate look like an exact name match.
            genericas = {"frontend", "backend", "src", "app", "components",
                         "layout", "services", "controllers", "modules",
                         "utils", "common", "shared", "pages", "types"}
            return any(v in toks for v in variantes if v not in genericas)
        hits.sort(key=lambda c: (not _named(c), -c["score"]))
        tablas = [tb for p in res["orden"] for tb, v in pp[p]["tablas"].items() if base in v["hits"]]
        if not hits and not tablas:
            if not raw:
                ausentes.append(base)
            continue
        partes = [f"`{c['name']}` ({c['project']}, `{ref(c)}`)" for c in hits[:3]]
        rts = [(p, r) for p in res["orden"][:2] for r in datos[p].get("rutas") or []
               if any(len(v) > 3 and v in r["route"].lower() for v in variantes)][:3]
        if rts:
            partes.append("rutas " + ", ".join(f"`{r['verb']} {r['route']}` (`{r['path']}:{r['line']}`)" for p, r in rts))
        if tablas:
            _tb_txt = []
            for t in dict.fromkeys(tablas[:4]):
                _m = next((_table_model(datos[p], t) for p in res["orden"][:2] if _table_model(datos[p], t)), None)
                _tb_txt.append(f"`{t}`" + (f" (modelo `{_m}`)" if _m else ""))
            partes.append("tablas " + ", ".join(_tb_txt))
        en = [v for v in variantes if v != base][:3]
        # Task in English: the term is shown as the task wrote it, not by its glossary key.
        _palabras = set(re.findall(r"[a-z]{3,}", _strip_accents(task or "").lower()))
        etiqueta = base if base in _palabras else next(
            (w for w in sorted(_palabras) if any(w.startswith(v) for v in variantes if len(v) >= 4)), base)
        if etiqueta != base:
            en = [v for v in en if v != etiqueta]
        glos.append(f"- **{etiqueta}**" + (f" (en el código: {', '.join(en)})" if en else "") + " → " + "; ".join(partes))
    if ausentes:
        glos.append("- Sin rastro en el código (lógica nueva o palabra de la descripción): "
                    + ", ".join(f"*{a}*" for a in ausentes))
    if glos:
        out.append("## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
                   "_Usa estos nombres: el código está en inglés y lo nuevo sigue el vocabulario existente._\n\n"
                   + "\n".join(glos))

    # 2. Which projects to touch (H13/H21), with their role BY EVIDENCE (H15)
    filas = []
    for p in res["orden"]:
        v = pp[p]
        if v["evidencia"] <= 0:
            filas.append(f"- `{p}` — **sin evidencia en el código para esta tarea: no tocar** salvo que la "
                         "técnica (abajo) diga lo contrario.")
            continue
        rol = ("**principal**" if p == primary else
               "**afectado**" if v["evidencia"] >= 0.45 * top_ev else "relación débil (verificar)")
        syms = ", ".join(f"`{c['name']}` (`{ref(c)}`)" for c in v["cands"][:3])
        tbs = ", ".join(f"`{t}`" for t, _v in sorted(v["tablas"].items(),
                                                       key=lambda kv: (-len(kv[1]["hits"]), -kv[1]["score"]))[:4])
        rts = ", ".join(f"`{r['verb']} {r['route']}`" for r in v["rutas"][:3])
        # Not every ident_hit is a quote: UI/sitio hits are inferred by the resolver.
        inferidas = set(v.get("ident_inferidas") or [])
        literales = [h for h in v.get("ident_hits", []) if h not in inferidas]
        senales = [h for h in v.get("ident_hits", []) if h in inferidas]
        atrib = []
        if literales:
            atrib.append(f"la tarea dice {', '.join(literales)}")
        if senales:
            atrib.append(f"señales de selección: {', '.join(senales)}")
        ident = ""
        if v.get("identidad"):
            ident = f" — se declara «{v['identidad'][0]}»"
            if atrib:
                ident += f" ({'; '.join(atrib)})"
        filas.append(f"- `{p}` — {rol} (evidencia {v['evidencia']}){ident} — {role_by_evidence(datos[p], datos)}: {syms}"
                     + (f"; tablas {tbs}" if tbs else "") + (f"; rutas {rts}" if rts else ""))
    roles = []
    for p, v in pp.items():
        if not v.get("ident_hits") or not v.get("identidad"):
            continue
        inferidas = set(v.get("ident_inferidas") or [])
        literales = [h for h in v["ident_hits"] if h not in inferidas]
        senales = [h for h in v["ident_hits"] if h in inferidas]
        if literales:
            cabeza = f"- La tarea dice **{', '.join(literales)}**"
            extra = f" (señales de selección: {', '.join(senales)})" if senales else ""
        else:
            cabeza = f"- Señales de selección: **{', '.join(senales)}**"
            extra = ""
        roles.append(cabeza + f" → es `{p}`, que se declara «{v['identidad'][0]}»"
                     + (f" ({v['identidad'][1]})" if len(v['identidad']) > 1 and v['identidad'][1] != v['identidad'][0] else "")
                     + extra
                     + (". La interfaz que lo usa no está indexada; su API sí." if "interfaz" not in v["ident_hits"] else "."))
    out.append("## 🎯 Proyectos a tocar (por evidencia, no por el orden de la consulta)\n\n"
               + ("\n".join(roles) + "\n" if roles else "") + "\n".join(filas))

    if avisos_rutas:
        out.append("## 🛣️ Rutas no recuperadas del índice (procedencia del parse)\n\n"
                   + "\n".join(dict.fromkeys(avisos_rutas)))

    # 2b. Current schema of the task tables (H7), in every project
    esq = []
    for p in res["orden"]:
        orden_t = sorted(pp[p]["tablas"].items(), key=lambda kv: (-len(kv[1]["hits"]), -kv[1]["score"]))
        max_hits = max((len(v["hits"]) for _t, v in orden_t), default=0)
        for tb, v in orden_t[:6]:
            if max_hits > 1 and len(v["hits"]) < max_hits:
                continue  # when tables gather several concepts, single-concept ones are noise
            for b in v["lineas"]:
                if b["kind"] == "DB_SCHEMA":
                    raw = b["raw"]
                    if len(raw) > 700:
                        # it is cut, but the columns the task names are always kept
                        cab, cols = (raw.split("COLUMNS:", 1) + [""])[:2]
                        partes = [c.strip() for c in cols.split(";")]
                        clave = [c for c in partes if any(h in c.lower() for x in v["hits"]
                                                          for h in res["terms"].get(x, [x]))]
                        raw = cab + "COLUMNS: " + "; ".join(dict.fromkeys(partes[:8] + clave)) + " …"
                    esq.append(f"- `{p}` · {raw}")
    if esq and (res.get("es_esquema") or len(esq) <= 6):
        compart = {}
        for l in esq:
            mt = re.search(r"table '(\w+)'", l)
            if mt:
                compart.setdefault(mt.group(1), set()).add(l.split("`")[1])
        notas = [f"- ⚠️ `{t}` está definida en {len(ps)} proyectos ({', '.join(sorted(ps))}): **base compartida** — "
                 "un cambio de columnas se aplica en las entidades de todos." for t, ps in compart.items() if len(ps) > 1]
        notas += migraciones_de(datos, res["orden"], list(compart))
        out.append("## 🗄️ Esquema actual de las tablas de la tarea (entidades, literal)\n\n"
                   + "\n".join(dict.fromkeys(esq[:10] + notas)))

    if not cmp_:
        out.extend(_operation_evidence(res, datos, task))

    # 3. Code vs configuration vs infra (H20/H21)
    tec = tecnica(table, projects, task)
    if tec:
        out.append("## ⚙️ ¿Código, configuración o infraestructura?\n\n" + "\n".join(tec))

    # 4. Propagation map (H12/H14/H18)
    # The first 2 DISTINCT FILES and, if among the first 6 there is one in
    # an event chain, that one too: the bug is usually in the listener order.
    claves, _vf = [], set()
    for c in pp.get(primary, {}).get("cands", [])[:6]:
        if c["path"] in _vf:
            continue
        # 3 distinct files: in a real task the third (OrderPaymentTypeService) is the
        # one that carries the chain a Symfony monolith -> gateway -> microservice.
        if len(claves) < 3:
            claves.append(c); _vf.add(c["path"])
    for p in res["orden"]:
        if p != primary and pp[p]["evidencia"] >= 0.45 * top_ev and pp[p]["cands"]:
            claves.append(pp[p]["cands"][0])
    mapa = []
    for c in claves[:4]:
        mapa += propagacion(table, projects, c, list(pp))
        mapa.append("")
    if mapa:
        out.append("## 🔁 Mapa de propagación del cambio (qué más se toca o se puede romper)\n\n"
                   "_⬆️ quién lo usa · ⬇️ qué datos toca y quién más los toca · ➡️ a quién llama · 🧪 tests._\n\n"
                   + "\n".join(mapa).rstrip())

    # 5. The task against the code (H11) and literal bodies (H4/H10)
    cuerpos = []
    # Rule A: when the ticket names a resource, its write points are the
    # change points. They take the existing `cuerpos[:2]` slots first; a
    # component that only renders them no longer displaces them.
    structural = _structural_operations(datos.get(primary) or {}, task) if primary in datos else []
    structural_keys: set[tuple[str, str]] = set()
    body_slots = 0
    for op in structural:
        if body_slots >= 2:
            break
        ln, body = definicion(datos[primary], op["method"], op["path"])
        if not (ln and body):
            continue
        structural_keys.add((op["method"], op["path"]))
        cuerpos.append((f"{op['path']}:{ln}", body,
                        {"project": primary, "name": op["method"],
                         "path": op["path"], "score": 0}))
        body_slots += 1
    for c in claves[:3]:
        if (c["name"], c["path"]) in structural_keys:
            continue
        ln, body = definicion(datos[c["project"]], c["name"], c["path"])
        if ln and body:
            cuerpos.append((f"{c['path']}:{ln}", body, c))
    tvc = task_code_gap(task, [(r, b) for r, b, _ in cuerpos])
    if tvc:
        out.append("## 📌 Lo que pide la tarea frente a lo que hace hoy el código\n\n" + "\n".join(tvc))
    if cuerpos:
        bloques = []
        for i_c, (r, b, c) in enumerate(cuerpos[:2]):
            lineas = b.splitlines()
            # The main change point is where the new code goes: a planner needed one more query because
            # NotebookManager came cut at line 60, before its row buttons. The second one is context.
            tope = 160 if i_c == 0 else 60
            # A cut body must say exactly what is missing: a planner judged a feature absent from the
            # first 60 lines of a component whose render (line 172) already had it.
            ruta, ini = r.rsplit(":", 1)
            ini = int(ini) if ini.isdigit() else 1
            txt = "\n".join(lineas[:tope]) + (
                f"\n// … RECORTADO: faltan las líneas {ini + tope}-{ini + len(lineas) - 1} ({ruta})."
                if len(lineas) > tope else "")
            follow_up = ("\nLanzar: " + _body_query(c["project"], c["name"], ruta)
                         if len(lineas) > tope else "")
            # `r` is "path:line": endswith(".php") never matched and everything came out as ```ts.
            ext = ("php" if ".php:" in r else "python" if ".py:" in r else "vue" if ".vue:" in r
                   else "tsx" if ".tsx:" in r else "ts")
            bloques.append(f"`{r}` — `{c['name']}` ({c['project']})\n```{ext}\n{txt}\n```{follow_up}")
        out.append("## 📄 Cuerpos literales de los puntos de cambio (del índice, byte a byte)\n\n" + "\n\n".join(bloques))

    # 6. Project rules by majority (H17)
    if primary in datos:
        nombres = _names(datos[primary], project_dir)
        if nombres:
            out.append(f"## ✍️ Cómo nombrar lo que crees en `{primary}` (patrón medido en su propio código)\n\n"
                       + "\n".join(nombres)
                       + "\n- Cada método nuevo sigue este patrón; `review_change` lo comprueba y señala el que no.")
        reglas = [r for r in conventions_por_mayoria(datos[primary], project_dir) if r not in nombres]
        test_convention = re.search(r"(?m)^TESTS: .+$", datos[primary].get("conv") or "")
        if test_convention:
            reglas.append(f"- {test_convention.group()}")
        if reglas:
            out.append(f"## 📏 Reglas de `{primary}` (medidas sobre todo el proyecto: la mayoría manda)\n\n"
                       + "\n".join(reglas))
    return "\n\n".join(out) + "\n"


# ── Reviewing a change before submitting it (H17) ──────────────────────────


_LITERAL_VALUE = re.compile(r"""^(?:-?\d+(?:\.\d+)?|true|false|null|undefined|None|True|False|''|""|\[\]|\{\}|'[^']*'|"[^"]*")$""")


def _python_signature_lines(texto: str) -> set[int]:
    """Line numbers of complete Python `def` headers, tokenized so strings and
    comments do not count as parentheses. An incomplete header adds nothing:
    the rest of the input is still inspected instead of being swallowed."""
    lines: set[int] = set()
    start: int | None = None
    seen_paren = False
    parens = 0
    brackets = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(texto).readline):
            if tok.type == tokenize.NAME and tok.string == "def":
                start = tok.start[0]
                seen_paren = False
                parens = 0
                brackets = 0
                continue
            if start is None or tok.type != tokenize.OP:
                continue
            s = tok.string
            if not seen_paren:
                if s == "(":
                    seen_paren = True
                    parens = 1
            elif parens:
                if s == "(":
                    parens += 1
                elif s == ")":
                    parens -= 1
            elif s == "[":
                brackets += 1
            elif s == "]":
                brackets = max(0, brackets - 1)
            elif s == ":" and brackets == 0:
                lines.update(range(start, tok.end[0] + 1))
                start = None
    except (tokenize.TokenError, IndentationError, SyntaxError):
        # Incomplete input: keep completed headers and inspect the lines after it.
        return lines
    return lines


def duplicate_fields(texto: str) -> list[tuple[int, str, str]]:
    """Keys of one object literal that get the very same value (`a: x.y, b: x.y`).

    An agent that does not know which name the code expects tends to return the
    same value under several names; it compiles and follows the naming pattern,
    so nothing else catches it. Only property reads count: literals and shared
    variables (`createdAt: now, updatedAt: now`) repeat for good reasons. Returns (line, key, key it repeats)."""
    out: list[tuple[int, str, str]] = []
    bloque: dict[str, str] = {}
    py_sig = (_python_signature_lines(texto)
              if re.search(r"(?m)^\s*(?:async\s+)?def\b", texto) else set())
    for i, l in enumerate(texto.splitlines(), 1):
        # Python signatures use `name: Type` lines inside the parameter list;
        # those are annotations, not fields of an object literal. Skip only the
        # lines of a complete header and reset the block at every Python scope
        # boundary so two functions never compare their parameters as fields.
        if re.match(r"^\s*(?:async\s+)?(?:def|class)\b", l):
            bloque = {}
        if i in py_sig:
            continue
        m = re.match(r"^\s*([A-Za-z_$][\w$]*)\s*:\s*(.+?)\s*,?\s*$", l)
        if not m or m.group(2).endswith((";", "{", "(", "[")) or "=>" in m.group(2):
            if re.search(r"[{}]", l):
                bloque = {}
            continue
        clave, valor = m.group(1), re.sub(r"\s+", "", m.group(2))
        # Only a property read (`streak.current`, `row.total`) under two names is the smell:
        # a shared variable (`createdAt: now, updatedAt: now`) or a literal repeats for a reason.
        if _LITERAL_VALUE.match(valor) or not re.fullmatch(r"[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)+", valor):
            continue
        if valor in bloque:
            out.append((i, clave, bloque[valor]))
        else:
            bloque[valor] = clave
    return out


_TEST_FILE = re.compile(r"\.(spec|test|e2e)\.|/(tests?|__tests__|e2e)/|/test_\w+\.py$|_test\.(py|go)$|/conftest\.py$")


def revisar(table, project: str, archivos: dict[str, str],
            project_dir: str | None = None) -> list[str]:
    """Compares the edited files with the project's majority rules and
    with its impact map. Returns findings with `path:line`."""
    d = load_state(table, project)
    if not d or d.get("vacio"):
        return [f"⚠️ `{project}` no está indexado: no hay reglas contra las que revisar."]
    por_fichero: dict[str, str] = {}
    for c in d["codigo"]:
        por_fichero[c["path"]] = por_fichero.get(c["path"], "") + "\n" + c["body"]
    fuentes = {p: t for p, t in por_fichero.items() if not re.search(r"\.(spec|test)\.|/migrations?/", p)}
    n = len(fuentes) or 1
    pocos_any = sum(1 for t in fuentes.values() if re.search(r":\s*any\b|\bas any\b", t)) * 4 < n
    logger_may = (sum(1 for t in fuentes.values() if re.search(r"\b(this\.logger|AppLogger|Logger)\b", t))
                  >= sum(1 for t in fuentes.values() if re.search(r"\bconsole\.\w+\(", t)))
    serv = [t for p, t in fuentes.items() if ".service." in p]
    serv_sin_q = sum(1 for t in serv if not re.search(r"createQueryBuilder|\.query\(", t))
    repo_rule = serv and serv_sin_q * 3 >= len(serv) * 2
    pats = project_patterns(d, project_dir)["metodos"]
    existentes = {m["name"] for m in d.get("metodos", [])}
    conocidos = {c["path"] for c in d.get("codigo", [])}
    tablas_existentes = {t for b in d.get("bd", []) if b["kind"] == "DB_SCHEMA" for t in b["tables"]}
    hallazgos: list[str] = []
    for path, texto in archivos.items():
        rel = path
        lineas = texto.splitlines()
        es_ts = path.endswith((".ts", ".tsx", ".js"))
        for i, l in enumerate(lineas, 1):
            s = l.strip()
            if s.startswith(("//", "*", "/*")):
                continue
            if es_ts and pocos_any and re.search(r":\s*any\b|\bas any\b|<any>", l):
                hallazgos.append(f"- ❌ `{rel}:{i}` usa `any`; el proyecto tipa fuerte (la mayoría no usa `any`). → `{s[:90]}`")
            if es_ts and logger_may and re.search(r"\bconsole\.(log|error|warn|info)\(", l):
                hallazgos.append(f"- ❌ `{rel}:{i}` usa `console.*`; el proyecto usa su logger. → `{s[:90]}`")
            if ".controller." in path and re.search(r"Repository\b|createQueryBuilder|\.query\(|getRepository", l):
                hallazgos.append(f"- ❌ `{rel}:{i}` acceso a datos en el controller; va en service/repository.")
            if ".service." in path and repo_rule and re.search(r"createQueryBuilder|\.query\(", l):
                hallazgos.append(f"- ⚠️ `{rel}:{i}` query en el service; en este proyecto las queries van en el repository.")
        for ln, clave, otra in duplicate_fields(texto):
            hallazgos.append(f"- ❌ `{rel}:{ln}` `{clave}` repite el valor de `{otra}` en el mismo objeto: un dato, "
                             "un campo. Quita el duplicado y usa el nombre que ya existe (o uno solo nuevo).")
        P = project_patterns(d, project_dir)
        if rel not in conocidos:
            for f in _naming.review_file(rel, P["ficheros"]):
                hallazgos.append(f"- ❌ {f}")
        # The project's own names: not the ones a test invents, nor code kept inside a string.
        is_test = bool(_TEST_FILE.search("/" + rel))
        declared = "" if is_test else _naming.without_embedded_code(texto, rel)
        tablas_n, cols_n = _naming.bd_nuevas(declared)
        for t, ln in tablas_n:
            if t not in tablas_existentes:
                for f in _naming.review_table(t, P["bd"]):
                    hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for c, ln in cols_n:
            for f in _naming.review_column(c, P["bd"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for c, ln in _naming.booleanas_nuevas(declared):
            for f in _naming.revisar_booleana(c, P["booleanas"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for r, ln in _naming.new_routes(declared):
            for f in _naming.review_route(r, P["rutas"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        pat = pats.get(_naming.familia(path)) or pats.get("other")
        # In a test file the names are not the project's to choose: the runner names the tests and a
        # double carries the name of what it replaces (`merge_insert`).
        if pat and not is_test:
            for nombre, linea in _naming.definidos(texto, path):
                if nombre in existentes:
                    continue  # already in the index: renaming it is a different change
                for f in _naming.review_name(nombre, pat):
                    hallazgos.append(f"- ❌ `{rel}:{linea}` {f}")
        if ".dto." in path:
            props = re.findall(r"^\s*(\w+)\s*[?!]?\s*:\s*[^;]+;", texto, re.MULTILINE)
            if props and not re.search(r"@Is[A-Z]\w*\(", texto):
                hallazgos.append(f"- ❌ `{rel}`: DTO sin validación `@Is*` (el proyecto valida los DTOs de entrada).")
        # Impact: methods defined in the file -> callers outside the edited files
        # Definitions only (the old regex also took calls like `print(f"{x}")` for one).
        linea_de: dict[str, int] = {}
        for n, ln in _naming.definidos(texto, path):
            linea_de.setdefault(n, ln)
        for nombre, ln_def in linea_de.items():
            if nombre in ("if", "for", "while", "switch", "constructor", "catch"):
                continue
            fuera = [c for c in callers(d, nombre, rel) if c.rsplit(":", 1)[0] not in archivos]
            if fuera:
                hallazgos.append(f"- 🔎 `{nombre}` (en `{rel}:{ln_def}`) lo llaman también: " + ", ".join(f"`{c}`" for c in fuera[:5])
                                 + " — revisa que sigan funcionando con el cambio.")
        t = d["tests"].get(rel)
        if t:
            specs = re.findall(r"(\S+\.(?:spec|test)\.\w+)", t)
            if specs and not any(sp in archivos for sp in specs):
                hallazgos.append(f"- 🧪 `{rel}` tiene tests ({', '.join(f'`{x}`' for x in specs[:2])}) y no se tocaron: "
                                 "actualízalos para cubrir el cambio.")
    try:
        import novus_config as _cfg
        if _cfg.memory_enabled():
            import novus_engram as _mem
            hallazgos += _mem.files_warning(project, list(archivos))
    except Exception:  # noqa: S110, BLE001 — without Engram nothing is remembered about these files
        pass
    return hallazgos or ["- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes."]


def config_files(table, projects: list[str], task: str) -> list[tuple[str, str]]:
    """(project, file) of configuration for the technical pieces the task names."""
    out = []
    for l in tecnica(table, projects, task):
        m = re.match(r"\s+- `([\w.\-]+)`: usa .*?configuración en (.*?)(?:; variables|$)", l)
        if m:
            for f in re.findall(r"`([^`]+)`", m.group(2)):
                out.append((m.group(1), f))
    return list(dict.fromkeys(out))
