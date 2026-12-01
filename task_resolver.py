"""De una tarea en lenguaje natural al código, leído del índice y sin LLM.

Cubre estos huecos:
  H1/H13  tarea -> métodos y proyecto por EVIDENCIA (no por el orden de la lista)
  H16     glosario tarea -> identificadores existentes (`tienda` -> `store`)
  H12/H18 mapa de propagación: llamadores, rutas, quién llama la ruta en otro
          proyecto (directo o vía gateway), tablas y quién más las toca,
          llamadas salientes y quién las atiende
  H14     tablas compartidas entre proyectos
  H17     conventions medidas por MAYORÍA sobre todo el proyecto
  H20/H21 código vs configuración vs infra, por proyecto
  H4/H10  cuerpos literales de los métodos clave
  H11     lo que pide la tarea (números, plazos) frente a lo que hace el código

Todo lo que sale aquí es literal del índice (`ruta:línea`) o una cuenta sobre él.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata

import naming as _naming

# ── Glosario es -> en del dominio (se amplía sin tocar la lógica) ──────────
GLOSARIO_ES_EN: dict[str, list[str]] = {
    "tienda": ["store", "shop", "package", "payment", "purchase"],
    "comprar": ["buy", "purchase", "checkout"], "compra": ["purchase", "buy", "checkout"],
    "vender": ["sell"], "venta": ["sell", "sale"], "mercado": ["market"],
    "torneo": ["tournament"], "torneos": ["tournament"], "privado": ["private"],
    "liga": ["league"], "equipo": ["team"], "equipos": ["team"], "jugador": ["player"],
    "jugadores": ["player"], "partido": ["match"], "partidos": ["match"],
    "jornada": ["matchday"], "posicion": ["position", "rank"], "posiciones": ["position", "rank"],
    "clasificacion": ["ranking", "leaderboard"], "ranking": ["ranking", "rank", "leaderboard"],
    "puntos": ["points", "score"], "prediccion": ["prediction"], "predicciones": ["prediction"],
    "respuesta": ["response", "answer", "prediction"], "respuestas": ["response", "prediction"],
    "anuncio": ["ad", "ads"], "anuncios": ["ad", "ads"], "publicidad": ["ad", "ads"],
    "estadio": ["stadium", "slot"], "cliente": ["client", "customer"], "usuario": ["user"],
    "usuarios": ["user"], "sesion": ["session", "token", "cookie"], "lesionado": ["injured", "injury"],
    "lesion": ["injury", "injured"], "suspendido": ["suspended"], "suspendidos": ["suspended"],
    "tarjeta": ["card"], "oculto": ["hidden", "disabled"], "ocultos": ["hidden", "disabled"],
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
    # Dominio de pagos (un grupo de microservicios / pasarela)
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
    "elegible": ["eligible"], "elegibles": ["eligible"], "conteo": ["count", "counts"], "fila": ["row"],
    "filas": ["row", "rows"], "seleccion": ["selection", "selected"], "mixta": ["mixed", "mix"], "mixto": ["mixed", "mix"],
    "criticidad": ["criticality"], "regla": ["rule"], "reglas": ["rule"], "umbral": ["threshold"],
    "umbrales": ["threshold"], "puntaje": ["score"], "rango": ["range"], "rangos": ["range"],
    "proveedor": ["provider"], "pasarela": ["gateway"], "saldo": ["balance"], "banco": ["bank"],
    "bancaria": ["bank", "account"], "cuenta": ["account"], "conteo": ["count"], "seleccion": ["selection"],
    "filas": ["rows"], "cancelar": ["cancel"], "activacion": ["activate", "activation"],
    "inactivar": ["deactivate", "inactive"], "reemplazar": ["replace"], "riesgo": ["risk"],
    "onboarding": ["onboarding"], "monto": ["amount"], "minimo": ["min", "minimum"],
    "maximo": ["max", "maximum"], "iva": ["iva", "tax"], "validacion": ["validation", "validate"],
    "medio": ["method"], "medios": ["method"],
    "modal": ["modal", "dialog"], "pantalla": ["page", "screen", "view"], "vista": ["view", "page"],
    "componente": ["component"], "formulario": ["form"], "tab": ["tab"], "pestana": ["tab"],
}

# Vocabulario general español→inglés de software y negocio (no de un proyecto: de la
# lengua). Sin él, en un proyecto Laravel "expediente", "cirugía", "estatus", "documento requerido"
# se buscaban en español en un código escrito en inglés (0/7 tareas, 27-nov).
for _k, _v in {
    "editar": ["edit", "update"], "edita": ["edit", "update"], "expediente": ["record", "file", "case"],
    "expedientes": ["record", "case"], "pagador": ["payer", "payable"], "pagadores": ["payer"],
    "cirugia": ["surgery"], "cirugias": ["surgery"], "estatus": ["status"], "estado": ["status", "state"],
    "estados": ["status", "state"], "secundario": ["secondary"], "primario": ["primary"],
    "subir": ["upload", "attach"], "subio": ["upload", "attach"], "sube": ["upload"], "subida": ["upload"],
    "documento": ["document", "media"], "documentos": ["document", "media"], "requerido": ["required"],
    "requeridos": ["required"], "proveedores": ["supplier", "provider", "vendor"],
    "listado": ["index", "list"], "lista": ["list", "index"], "envio": ["send", "sending", "notification"],
    "enviar": ["send", "notify"], "correo": ["mail", "email", "notification"], "correos": ["mail", "email"],
    "falla": ["fail", "failure", "error", "exception"], "fallo": ["fail", "failure", "error"],
    "save": ["save", "store"], "validez": ["valid", "validity", "validation"], "valido": ["valid"],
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
    GLOSARIO_ES_EN[_k] = list(dict.fromkeys(GLOSARIO_ES_EN.get(_k, []) + _v))
# Common words of any app's interface (generic vocabulary, nothing about one project). Measured:
# "libreta", "portapapeles" and "papelera" showed up as absent from the code that names them
# notebook, clipboard and trash.
GLOSARIO_ES_EN.update({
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
GLOSARIO_ES_EN["proveedor"] = list(dict.fromkeys(GLOSARIO_ES_EN.get("proveedor", []) + ["supplier", "provider", "vendor"]))

_STOP = set("""
el la los las un una unos unas de del al a en y o que con sin por para se su sus lo es son
the of to and or in on for with from by is are be this that it as at an
agregar anadir crear actualizar permitir cambiar nuevo nueva nuevos nuevas hacer debe deberia
puede poder solo cada todo toda todos donde cuando como mas menos ya hoy otro otros otra
queda quedan mal bien aunque veces vez siempre nunca algo antes ahora hacia hacian hace hacen hizo compararlo comparar compara comparacion comparalo diferencia
diferencias versus frente cual cuales asi
manera desde hasta entre sobre tal caso ejemplo ie etc no si ni muy bien mismo misma
solos solo sola mismos misma este esta estos estas ese esa esos esas aqui alli ahi tambien
contrarrestar automaticamente automatico partir dentro fuera hacia segun mientras luego
tener tiene tienen tenga tengan deben deberan deberian haber hay ser sea sean estar estan este esten
despues usar usando necesita necesitan
add create update change new make allow should must
""".split())

# Verbos de la tarea que no identifican dominio: pesan poco frente a los sustantivos.
_VERBOS_GENERICOS = {"calcular", "conectar", "modificar",
                     "eliminar", "limpiar", "configurar", "desplegar", "usar",
                     "save", "cargar", "filtro", "filtrar", "boton", "servicio", "endpoints", "faltantes"}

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
_TECH_EN_TAREA = {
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


def _sin_tildes(s: str) -> str:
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
                # Uploaded -> upload, Billed -> bill(ed): el participio del nombre de un
                # evento/listener (`RequiredDocumentUploaded`) no casaba con "subir"->upload.
                out.append(p[:-1] if p[-3] == "e" else p[:-2])
                out.append(p[:-2])
            if len(p) > 5 and p.endswith("ing"):
                out.append(p[:-3])  # processing -> process
    return out


def _en_glosario(base: str) -> str | None:
    """La entrada del glosario para una forma conjugada/plural: activan -> activar."""
    if base in GLOSARIO_ES_EN:
        return base
    # Formas verbales: activan/activa/activó -> activar, venden -> vender.
    for suf in ("aron", "ieron", "an", "en", "a", "e", "o", "as", "es", "ado", "ido", "ada", "ida"):
        if base.endswith(suf) and len(base) - len(suf) >= 3:
            raiz = base[: -len(suf)]
            for inf in ("ar", "er", "ir"):
                if raiz + inf in GLOSARIO_ES_EN:
                    return raiz + inf
    # Only a 6-letter prefix: with 5, "contenido" became "conteo" and "archivadas" became "archivo".
    for n in (6,):
        if len(base) > n:
            hits = [k for k in GLOSARIO_ES_EN if k[:n] == base[:n]]
            if len(set(tuple(GLOSARIO_ES_EN[k]) for k in hits)) == 1:
                return hits[0]
    return None


def terminos(task: str) -> dict[str, list[str]]:
    """{término de la tarea: [variantes a buscar]} (inglés del glosario incluido)."""
    out: dict[str, list[str]] = {}
    # Palabras compuestas escritas separadas ("power ups", "tap to phone") se juntan para
    # buscarlas también como identificador; su traducción la aprende el índice (_alias_del_indice).
    texto = re.sub(r"(?i)\b([a-z]{3,})[\s-]+(ups?|ins?|outs?)\b", r"\1\2", task or "")
    for tok in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ_][\wÁÉÍÓÚÜÑáéíóúüñ]{2,}", texto):
        base = _sin_tildes(tok).lower()
        if base in _STOP:
            continue
        clave = _en_glosario(base)
        if clave and clave != base:
            base = clave
        variantes = {base}
        variantes.update(GLOSARIO_ES_EN.get(base, []))
        if base.endswith("s") and base[:-1] in GLOSARIO_ES_EN:
            variantes.update(GLOSARIO_ES_EN[base[:-1]])
        if re.search(r"[a-z][A-Z]|_", tok):  # identificador literal en la tarea
            variantes.update(_partes(tok))
            variantes.add(tok)
        variantes = {v for v in variantes if len(v) >= 3 and v not in _STOP}
        if variantes:
            out.setdefault(base, sorted(variantes, key=len, reverse=True))
    # Una ENUMERACIÓN ("Visa, Mastercard, Diners y Amex"; "A, B y C") es UN concepto: contadas
    # por separado, un formulario que solo lista los elementos ganaba por cobertura. Se detecta
    # por la forma de la frase (3+ nombres propios separados por comas y "y/o"), no por una lista
    # fija de marcas: sirve para cualquier dominio.
    for me in re.finditer(r"((?:\b[A-Z][\w-]*,\s+){2,}[A-Z][\w-]*,?\s+(?:y|o|e|u)\s+[A-Z][\w-]*)", texto):
        items = [_sin_tildes(x).lower() for x in re.findall(r"[A-Z][\w-]*", me.group(1))]
        items = [x for x in items if x in out]
        if len(items) < 3:
            continue
        previo = re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{3,}", texto[:me.start()])
        destino = _sin_tildes(previo[-1]).lower() if previo and _sin_tildes(previo[-1]).lower() in out else items[0]
        unidas = set(out.get(destino, []))
        for b in items:
            if b != destino:
                unidas.update(out.pop(b, []))
        out[destino] = sorted(unidas, key=len, reverse=True)
    # "Tap to Phone" es un nombre, no dos conceptos.
    if "tap" in out and "phone" in out:
        out.pop("phone"); out["tap"] = ["taptophone", "tap", "phone"]
    # Término contenido en otro ("pos" ya está en "datafono"): se cuenta una vez.
    for b in list(out):
        if any(o != b and b in out and set(out[b]) < set(out[o]) for o in out):
            out.pop(b)
    return out


def _modelo_de_tabla(d: dict, tabla: str) -> str | None:
    """Modelo Eloquent de una tabla por convención (`record_required_document` ->
    `app/Models/RecordRequiredDocument.php`) o por `$table = 'x'` declarado."""
    t = tabla.lower()
    base = t[:-3] + "y" if t.endswith("ies") else (t[:-1] if t.endswith("s") and not t.endswith("ss") else t)
    modelo = "".join(x.capitalize() for x in base.split("_"))
    for c in d.get("codigo", []):
        if c["path"].endswith(f"/Models/{modelo}.php"):
            return c["path"]
    for c in d.get("codigo", []):
        if "/Models/" in c["path"] and re.search(r"\$table\s*=\s*['\"]%s['\"]" % re.escape(tabla), c["body"]):
            return c["path"]
    return None


def _observers_de_tabla(d: dict, tabla: str) -> list[str]:
    """Observer Eloquent del modelo de esa tabla (`invoices` -> `InvoiceObserver.php`)."""
    base = tabla.lower().rstrip("s")
    if tabla.lower().endswith("ies"):
        base = tabla.lower()[:-3] + "y"
    modelo = "".join(x.capitalize() for x in base.split("_"))
    return sorted({c["path"] for c in d.get("codigo", []) if c["path"].endswith(f"/{modelo}Observer.php")})


def _lectores(d: dict, tabla: str, excluir: str) -> list[str]:
    """Quién LEE una tabla. El índice solo registra escrituras (DB_IMPACT); las
    lecturas se sacan de quien usa la ENTIDAD: `Repository<X>`, `getRepository(X)`,
    un query builder sobre X. Y un salto más: quién llama a ese lector (el
    procesador de la cola que consume la configuración, una tarea real)."""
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
    rx_nom = re.compile(r"^\s*(?:public|private|protected|static|async|\s)*(?:function\s+)?([a-zA-Z_]\w*)\s*\(", re.M)
    # Fichero entero ligado a la entidad: `class XRepository extends Repository<X>`,
    # `@EntityRepository(X)`, `@InjectRepository(X)`: sus métodos no la nombran.
    rx_fich = re.compile(r"(extends\s+Repository<\s*%s\s*>|EntityRepository\(\s*%s\b|InjectRepository\(\s*%s\b)"
                         % ((re.escape(cls),) * 3))
    ligados = {c["path"] for c in d["codigo"] if rx_fich.search(c["body"])}
    res, nombres = [], []
    for c in d["codigo"]:
        if c["path"] == ent or "/entities/" in c["path"] or ".spec." in c["path"]:
            continue
        cuerpo = c["body"]
        if c["path"] not in ligados and not rx_uso.search(cuerpo) and not re.search(r"\b%s\b" % re.escape(cls), cuerpo):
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
        for ll in llamadores(d, n, pth)[:2]:
            res.append(f"⬆️ vía `{n}`: `{ll}`")
    return list(dict.fromkeys(res))


def _ruta_home(llamada: str, ruta: str) -> bool:
    """`/api/client/payment/` (+ id concatenado) casa con `/api/client/payment/{id}`."""
    a = [x for x in llamada.split("?")[0].strip("/").split("/")]
    b = [x for x in ruta.strip("/").split("/")]
    if llamada.endswith("/") and len(b) == len(a) + 1:
        a = a + ["\0"]          # id concatenado en el front: solo casa con un parámetro
    if len(a) != len(b):
        return False
    return all(y.startswith(("{", ":")) if x == "\0" else
               (x == y or y.startswith(("{", ":")) or x.startswith(("{", ":", "$")))
               for x, y in zip(a, b))




# ── Carga del índice por proyecto (rama más reciente), con caché corta ────
_CACHE: dict[str, tuple[float, dict]] = {}


_RX_MONTAJE = re.compile(r"\b\w+\.use\(\s*['\"`](/[^'\"`]*)['\"`]\s*,\s*(?:[\w.]+\s*,\s*)*(\w+)\s*\)")


def _prefijar_rutas_montadas(rutas: list[dict], codigo: list[dict]) -> None:
    """Express/Koa routers are written relative to where they are mounted:
    `app.use('/api/notes', notesRouter)` makes `GET /:id` of notes.routes.ts `GET /api/notes/:id`.
    Without the prefix a route could not be matched with the frontend call that uses it."""
    montajes: dict[str, str] = {}
    for c in codigo:
        for m in _RX_MONTAJE.finditer(c["body"]):
            base = re.sub(r"(Router|Routes|Routing|Controller|Api)$", "", m.group(2), flags=re.I).lower()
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


def cargar(table, project: str) -> dict:
    hit = _CACHE.get(project)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    if not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return {}
    filas = (table.search().where(f"project = '{project}'").limit(400000)
             .select(["path", "type", "text", "branch", "indexed_at"]).to_list())
    if not filas:
        data = {"project": project, "vacio": True}
        _CACHE[project] = (time.time(), data)
        return data
    rama = max(filas, key=lambda r: r.get("indexed_at") or "")["branch"]
    filas = [f for f in filas if f["branch"] == rama]
    metodos, rutas, bd, cruces, tests, codigo, conv = [], [], [], [], {}, [], ""
    ctor: dict[str, tuple[str, str]] = {}
    ident: list[str] = []
    eventos: list[dict] = []
    for f in filas:
        t, txt, path = f["type"], f["text"] or "", f["path"]
        # Eventos y colas (V11.9.125): quién EMITE y quién ESCUCHA cada evento. En Laravel
        # la cadena controlador -> evento -> listeners es el flujo real (un proyecto Laravel: subir
        # documento -> RequiredDocumentUploaded -> notificación + estatus secundario).
        for me in re.finditer(r"(?m)^(?:EVENT|QUEUE): (EMIT|DISPATCH|LISTEN|HANDLE|CONSUME) '?([\w.\\]+)'? "
                              r"(?:FROM|BY) ([\w.]+)[^\[\n]*\[([^\]]+)\]", txt):
            eventos.append({"kind": "emit" if me.group(1) in ("EMIT", "DISPATCH") else "listen",
                            "event": me.group(2).split("\\")[-1], "who": me.group(3).split(".")[-1]
                            if me.group(1) in ("EMIT", "DISPATCH") else me.group(3), "path": me.group(4)})
        if t == "contract":
            if txt.startswith("CONTRACT: Method "):
                m = re.match(r"CONTRACT: Method (\w+)\((.*?)\)(?: -> (.*?))? in (\S+) \[", txt, re.S)
                if m and m.group(1) == "constructor":
                    ctor.setdefault(m.group(4), (m.group(2), path))
                if m and m.group(1) != "constructor":
                    metodos.append({"name": m.group(1), "params": m.group(2)[:160], "ret": m.group(3) or "",
                                    "cls": m.group(4), "path": path})
            elif txt.startswith("CONTRACT: "):
                # PHP/Python: "CONTRACT: name(params) [path]" (sin "Method"). Antes no se
                # leía y ningún método de un monolito Symfony competía por nombre (una tarea real).
                m = re.match(r"CONTRACT: (\w+)\((.*?)\)(?:\s*:\s*(\S+))?\s*\[", txt, re.S)
                if m:
                    cls = path.rsplit("/", 1)[-1].split(".")[0]
                    if m.group(1) in ("__construct", "__init__"):
                        ctor.setdefault(cls, (m.group(2), path))
                    else:
                        metodos.append({"name": m.group(1), "params": m.group(2)[:160], "ret": m.group(3) or "",
                                        "cls": cls, "path": path})
            elif txt.startswith("ROUTES:"):
                for item in txt.split("; "):
                    mr = re.search(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(\S+)\s+en\s+(\S+?):(\d+)(?:\s+::\s+(.*))?", item)
                    if mr:
                        handlers = re.findall(r"(?:->|,)\s*([\w.]+)", mr.group(5) or "")
                        rutas.append({"verb": mr.group(1), "route": mr.group(2), "path": mr.group(3),
                                      "line": int(mr.group(4)), "handlers": [h.split(".")[-1] for h in handlers],
                                      # Clase del handler cuando la ruta la nombra (Laravel `Ctrl.method`):
                                      # dos controladores con un `list` no son la misma ruta.
                                      "clases": [h.rsplit(".", 1)[0].rsplit(".", 1)[-1] for h in handlers if "." in h],
                                      "raw": (mr.group(5) or "")[:120]})
            elif txt.startswith("TESTS: "):
                mt = re.match(r"TESTS: (\S+) cubierto por (.*)", txt, re.S)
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
            mc = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?\s+(?:TO\s+([\w.\-]+)\s+)?\[([^\]]+)\]", txt)
            if mc:
                cruces.append({"verb": mc.group(1), "route": mc.group(2), "from": mc.group(3),
                               "to": mc.group(4), "file": mc.group(5)})
        elif t == "code":
            if path.endswith(("package.json", "composer.json", "pyproject.toml")) or path.endswith("main.ts"):
                for mm in re.finditer(r'"(?:name|description)"\s*:\s*"([^"]{3,200})"|'
                                      r"set(?:Title|Description)\(\s*['\"`]([^'\"`]{3,200})|"
                                      r"(?://|\*)\s*([^\n]*\b(?:CMS|Admin|Backoffice|Panel|API)\b[^\n]*)", txt):
                    ident.append((mm.group(1) or mm.group(2) or mm.group(3) or "").strip())
            ml = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n", txt)
            codigo.append({"path": path, "line": int(ml.group(1)) if ml else 1,
                           "body": txt[ml.end():] if ml else txt})
        elif t == "conventions":
            conv = txt
    _prefijar_rutas_montadas(rutas, codigo)
    data = {"project": project, "branch": rama, "metodos": metodos, "rutas": rutas, "bd": bd,
            "cruces": cruces, "tests": tests, "codigo": codigo, "conv": conv, "ctor": ctor,
            "identidad": list(dict.fromkeys(x for x in ident if x))[:8],
            "eventos": [dict(x) for x in {(e["kind"], e["event"], e["who"], e["path"]): e for e in eventos}.values()]}
    _CACHE[project] = (time.time(), data)
    return data


# ── Puntuación de símbolos contra la tarea ────────────────────────────────
def _capa(path: str) -> str:
    try:
        import implementation_plan
        return implementation_plan.capa_de_ruta(path)
    except Exception:
        return ""


def _score(tokens: set[str], texto_ruta: str, terms: dict[str, list[str]]) -> tuple[float, list[str]]:
    score, hits = 0.0, []
    junto = re.sub(r"[^a-z]", "", texto_ruta.lower())
    for base, variantes in terms.items():
        mejor = 0.0
        for v in variantes:
            # "NotFound" es lo CONTRARIO de "venta presente": no cuenta.
            if f"not{v}" in junto or f"non{v}" in junto:
                continue
            if v in tokens:
                mejor = max(mejor, 3.0)
            elif len(v) >= 5 and v in texto_ruta:
                mejor = max(mejor, 1.5)
        if mejor:
            score += mejor * (0.4 if base in _VERBOS_GENERICOS else 1.0)
            hits.append(base)
    return score, hits


_ALIAS_CACHE: dict[tuple[str, str], list[str]] = {}
_IDENT_CACHE: dict[str, set] = {}


def _partes_del_project(d: dict) -> set:
    """Partes de todos los identificadores del proyecto (nombres de métodos, clases y rutas)."""
    k = d.get("project", "")
    if k not in _IDENT_CACHE:
        out = set()
        for m in d.get("metodos", []):
            out.update(_partes(m["name"])); out.update(_partes(m.get("cls") or ""))
        for c in d.get("codigo", []):
            for ident in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", re.sub(r"(['\"`]).*?\1|//.*|#.*", " ", c["body"])):
                out.update(_partes(ident)); out.add(ident.lower())
        _IDENT_CACHE[k] = out
    return _IDENT_CACHE[k]


def _alias_del_indice(d: dict, base: str) -> list[str]:
    """Cómo llama ESTE proyecto a un término de negocio, aprendido de su propio código.

    Si la palabra de la tarea aparece literal en textos o comentarios ("Power Ups" en una
    descripción de Swagger, un label de la UI), los identificadores de esas mismas líneas son
    su nombre en el código (`consumable`). Sustituye al glosario escrito a mano para un
    proyecto concreto: cada usuario tiene su jerga y el RAG la deduce de su índice."""
    k = (d.get("project", ""), base)
    if k in _ALIAS_CACHE:
        return _ALIAS_CACHE[k]
    if len(base) < 4:
        return []
    letras = re.escape(base[:-1]) if base.endswith("s") else re.escape(base)
    rx_lit = re.compile(r"(?i)" + r"[\s_-]?".join(list(base.rstrip("s"))) + r"s?\b")
    # La señal es la RUTA de los ficheros donde aparece (módulo, clase, migración):
    # `modules/consumables/use-consumable.dto.ts`, `AddConsumableCategories`. Las palabras
    # sueltas de alrededor (`scout`, `league`) son ruido.
    genericas = {"src", "app", "modules", "module", "dto", "dtos", "migrations", "migration", "services",
                 "service", "controllers", "controller", "infrastructure", "domain", "application",
                 "exceptions", "exception", "entities", "entity", "models", "model", "http", "api",
                 "components", "pages", "resources", "views", "tests", "test", "spec", "index", "shared",
                 "common", "utils", "helpers", "types", "interfaces", "config", "database", "lib",
                 "repository", "repositories", "add", "create", "update", "remove", "drop", "table",
                 "resource", "resources", "component", "providers", "provider", "listeners", "events",
                 "notifications", "jobs", "console", "commands", "requests", "request", "store", "show",
                 "edit", "list", "form", "modal", "page", "layout", "assets", "nova", "js", "vue", "php", "ts"}
    por_parte: dict[str, set] = {}
    ficheros = set()
    for c in d.get("codigo", []):
        if not rx_lit.search(c["body"]):
            continue
        ficheros.add(c["path"])
        for seg in re.split(r"[/.]", c["path"]):
            for parte in set(_partes(seg)) | {seg.lower()}:
                if len(parte) > 3 and parte not in genericas and parte not in _STOP and not parte.isdigit() \
                        and not rx_lit.fullmatch(parte):
                    por_parte.setdefault(parte, set()).add(c["path"])
    alias = []
    if len(ficheros) >= 2:
        minimo = max(2, -(-len(ficheros) * 2 // 5))      # en al menos el 40% de esos ficheros
        cand = sorted(((p_, len(fs)) for p_, fs in por_parte.items() if len(fs) >= minimo), key=lambda kv: -kv[1])
        alias = [p_ for p_, _ in cand[:2]]
    _ALIAS_CACHE[k] = alias
    return alias


def resolver(table, projects: list[str], task: str) -> dict:
    terms = terminos(task)
    # Jerga de cada proyecto, aprendida de su índice (sin glosario por proyecto). Solo para
    # términos que el código NO usa como identificador (viven en textos: "Power Ups"), y sin
    # alias que ya sean de otro concepto de la tarea ("billers" -> record ya es "expediente").
    for p0 in projects:
        d0 = cargar(table, p0)
        if not d0 or d0.get("vacio"):
            continue
        idents = _partes_del_project(d0)
        for b in list(terms):
            if any(v in idents for v in terms[b]):
                continue
            de_otros = {v.rstrip("s") for o, vs in terms.items() if o != b for v in vs}
            extra = [a for a in _alias_del_indice(d0, b) if a not in terms[b] and a.rstrip("s") not in de_otros]
            if extra:
                terms[b] = terms[b] + extra
    # Las palabras del NOMBRE de un proyecto que la tarea nombra ("en un microservicio NestJS")
    # son contexto, no conceptos: una palabra del nombre está en todo ese proyecto y hacía ganar a
    # cualquier método con Orders en el nombre (rejectExpiredOrders).
    _t = _sin_tildes(task or "").lower()
    _nom = {x for p in projects if re.search(r"(?<![\w-])" + re.escape(p.lower()) + r"(?![\w-])", _t)
            for x in re.split(r"[-_]", p.lower()) if len(x) > 2}
    if _nom:
        terms = {b: v for b, v in terms.items() if b not in _nom} or terms
    es_esquema = bool(set(terms) & {"tabla", "tablas", "entidad", "columna", "campo"})
    por_project = {}
    for p in projects:
        d = cargar(table, p)
        if not d or d.get("vacio"):
            continue
        cands = []
        for m in d["metodos"]:
            toks = set(_partes(m["name"])) | set(_partes(m["cls"]))
            ruta_txt = m["path"].lower()
            toks |= set(re.split(r"[/._\-]", ruta_txt))
            sc, hits = _score(toks, ruta_txt + " " + m["name"].lower(), terms)
            if sc <= 0:
                continue
            capa = _capa(m["path"])
            if es_esquema and re.search(r"\.entity\.|/entities/|/migrations?/|/Models/", m["path"]):
                # entre entidades gana la que NOMBRA los conceptos (oracle-contest-ranking.entity)
                sc += 2.0 + 2.0 * sum(1 for b, vs in terms.items()
                                      if any(v in m["path"].lower() for v in vs) and b not in ("tabla", "entidad"))
            elif capa.startswith("dominio"):
                sc += 1.0
            elif capa == "test":
                sc -= 3
            # Escribe en BD tablas que la tarea nombra -> más peso
            for b in d["bd"]:
                if b["method"] == m["name"] and b["path"] == m["path"]:
                    sc2, _ = _score(set(t for tb in b["tables"] for t in tb.split("_")),
                                    " ".join(b["tables"]), terms)
                    sc += 0.5 * sc2
            cands.append({"score": round(sc, 2), "project": p, **m, "hits": hits, "capa": capa})
        # Lo que la tarea nombra suele estar DENTRO del código, no en el nombre:
        # `'clause_increase'` en stealPlayer, `isInjured` en EditPlayerDto. Se puntúa
        # cada chunk por los términos que contiene, ponderados por rareza (IDF):
        # `clause` pesa más que `tournament`, que sale en medio proyecto.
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
        peso = {}
        for base, variantes in terms.items():
            df = sum(1 for tk in toks_ch if any(v in tk for v in variantes))
            peso[base] = 0.0 if df == 0 else 1.0 + math.log10(n_ch / df)
            if base in _VERBOS_GENERICOS:
                peso[base] *= 0.4
        idx = {(c["name"], c["path"]): c for c in cands}
        rx_sym = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:(?:public|private|protected|static|async|abstract)\s+)*"
                            r"(?:class\s+(\w+)|(?:function\s+)?([a-zA-Z_]\w*)\s*(?:=\s*(?:async\s*)?\(|\())", re.M)
        for c, tk in zip(cuerpos, toks_ch):
            hits = [b for b, vs in terms.items() if peso.get(b) and any(v in tk for v in vs)]
            # Negación en el cuerpo: si TODA aparición es "NotPresent"/"non_present",
            # el método trata lo contrario (ResourceExistsValidator: NotFound).
            low = re.sub(r"[^a-z]", "", c["body"].lower())
            hits = [b for b in hits
                    if not all(low.count(v) and low.count(v) == low.count("not" + v) + low.count("non" + v)
                               for v in terms[b] if len(v) >= 4 and v in tk)
                    or not any(len(v) >= 4 and v in tk for v in terms[b])]
            # Tarea de 1-2 conceptos ("Blindaje"): basta uno; si no, se exigen dos.
            if len(hits) < min(2, len(terms)):
                continue
            sc = sum(peso[b] for b in hits)
            ms = rx_sym.search(c["body"])
            nombre = (ms.group(1) or ms.group(2)) if ms else None
            if not nombre or nombre in ("if", "for", "while", "switch", "return", "catch", "constructor"):
                continue
            capa = _capa(c["path"])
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
        # Conceptos en la RUTA del fichero: "pantalla de editar pago" es
        # `Pages/Payments/Edit.vue`; el cuerpo del componente no repite "page/payment/edit".
        for c in cands:
            # Solo si el NOMBRE no describe nada (`data`, `__invoke`, `handle`, `edit`...):
            # entonces la ruta es su único nombre. Con nombres con contenido premiaba de más
            # (`client/configuration/...` subía componentes ajenos en una tarea real).
            if c["name"] not in _NOMBRES_GENERICOS and c["name"] not in ("data", "setup", "render", "edit", "index"):
                continue
            segs = set()
            for seg in re.split(r"[/.]", c["path"]):
                segs.update(_partes(seg))
                segs.add(seg.lower())
            en_ruta = {b for b, vs in terms.items() if b not in _VERBOS_GENERICOS and any(v in segs for v in vs)}
            if len(en_ruta) >= 2:
                c["score"] = round(c["score"] * (1 + 0.25 * len(en_ruta)), 2)
                c["hits"] = sorted(set(c["hits"]) | en_ruta)
        # Cobertura: quien reúne MÁS conceptos de la tarea gana al que solo repite uno
        # ("calcular rankings": recalculateAllRanks cubre calcular+ranking; createTeam solo rank).
        for c in cands:
            n_hits = len(set(c.get("hits") or []))
            if n_hits > 1:
                c["score"] = round(c["score"] * (1 + 0.25 * (n_hits - 1)), 2)
        # Frase de la tarea pegada en un identificador: "Venta Presente" -> validateSalePresentNetwork.
        # Dos conceptos juntos en el NOMBRE pesan más que diez sueltos por el cuerpo
        # (TransactionFiltersType lista todas las franquicias pero no es la validación).
        bases = list(terms)
        frases = {va + vb for a, b in zip(bases, bases[1:]) for va in terms[a] for vb in terms[b]
                  if len(va) > 2 and len(vb) > 2}
        # Español "scoring de criticidad" = inglés `criticalityScoring`: el orden se invierte.
        frases |= {vb + va for a, b in zip(bases, bases[1:]) for va in terms[a] for vb in terms[b]
                   if len(va) > 3 and len(vb) > 3}
        if frases:
            for c in cands:
                ident = (c["name"] + " " + (c.get("cls") or "") + " " + c["path"].rsplit("/", 1)[-1]).lower()
                n_fr = sum(1 for f in frases if f in ident)
                if n_fr:
                    c["score"] = round(c["score"] * (2.0 + 0.5 * (n_fr - 1)), 2)
                    c["frase"] = True
        # Un NOMBRE que reúne 3+ conceptos de la tarea ("evaluar regla de riesgo de onboarding"
        # -> evaluateOnboardingRiskRule) es el punto de cambio, aunque un método largo
        # (addOrUpdateAutomaticPayment) acumule más apariciones sueltas en su cuerpo.
        for c in cands:
            partes = set(_partes(c["name"]))
            # Partes DISTINTAS del nombre, no conceptos: "present" lo cubren "venta" y
            # "presente" a la vez y contaba doble (checkTerminalsPresentExist).
            en_nombre = {x for x in partes
                         if any(x in vs for b, vs in terms.items() if b not in _VERBOS_GENERICOS)}
            if len(en_nombre) >= 3:
                c["score"] = round(c["score"] * (1 + 0.3 * len(en_nombre)), 2)
            elif len(en_nombre) == 2 and c["name"][:1].isupper():
                # Componente/clase que nombra dos conceptos ("modal bulk" -> BulkConfirmModal).
                c["score"] = round(c["score"] * 1.8, 2)
        # "desde Manage", "en el módulo de pagos": si lo nombrado tras "desde/en" es una
        # CARPETA del proyecto (src/modules/api/v1/manage/), sus candidatos pesan el doble.
        # una tarea real: activateAutomatic (manage) quedaba tras el flujo del dashboard.
        t_low = _sin_tildes(task).lower()
        sitios = {m for m in re.findall(r"\b(?:desde|en el modulo de|en el modulo|modulo de|modulo)\s+(?:el\s+|la\s+)?([a-z][\w-]{2,})", t_low)}
        if sitios:
            for c in cands:
                carpetas = set(c["path"].lower().split("/")[:-1])
                if carpetas & sitios:
                    c["score"] = round(c["score"] * 2.0, 2)
        # "un botón EN CADA libreta", "on each notebook": la tarea dice DÓNDE va el cambio. El
        # componente que lleva ese sitio en su NOMBRE (NotebookManager) va por delante del que
        # solo lo menciona en el cuerpo (NoteCard lista `notebooks` como prop).
        lugares = re.findall(r"\b(?:en|a|de|para) (?:cada|todas? (?:las?|los)|el|la|los|las) ([a-z]{4,})"
                             r"|\b(?:on|in|to|for) (?:each|every|the|all) ([a-z]{4,})", t_low)
        lugares = {w for par in lugares for w in par if w}
        sitio = {b for b, vs in terms.items() if b not in _VERBOS_GENERICOS
                 and any(w == b or any(w.startswith(v) for v in vs if len(v) >= 4) for w in lugares)}
        if sitio:
            for c in cands:
                partes_n = set(_partes(c["name"])) | set(_partes(c["path"].rsplit("/", 1)[-1].split(".")[0]))
                if any(v in partes_n for b in sitio for v in terms[b]):
                    c["score"] = round(c["score"] * 2.0, 2)
                    c["sitio"] = True
        # Un DTO que encaja con la tarea arrastra a los métodos que lo RECIBEN:
        # `EditPlayerDto` (isInjured) -> `editPlayer(dto: EditPlayerDto)`, que es donde
        # se aplica, por delante de quien solo copia el campo.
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
                        cands.append({"score": round(0.9 * dsc + (1.0 if _capa(m["path"]).startswith("dominio") else 0), 2),
                                      "project": p, **m, "hits": [], "capa": _capa(m["path"])})
                        vistos_m.add((m["name"], m["path"]))
        cands.sort(key=lambda c: -c["score"])
        # El DTO que RECIBE un método fuerte también es punto de cambio (campos nuevos).
        vistos_d = {(c["name"], c["path"]) for c in cands}
        for c in cands[:5]:
            for dto in re.findall(r"\b([A-Z]\w*(?:Dto|DTO))\b", c.get("params") or ""):
                for ch in d["codigo"]:
                    if re.search(r"class\s+" + dto + r"\b", ch["body"]) and (dto, ch["path"]) not in vistos_d:
                        cands.append({"score": round(0.85 * c["score"], 2), "project": p, "name": dto, "params": "",
                                      "ret": "", "cls": "", "path": ch["path"], "hits": c["hits"],
                                      "capa": _capa(ch["path"])})
                        vistos_d.add((dto, ch["path"]))
                        break
        cands.sort(key=lambda c: -c["score"])
        # Un componente (.vue/.tsx/.jsx) tiene decenas de métodos chicos que heredan
        # los puntos del NOMBRE del fichero: 20 `data/mounted/cancel` del mismo Vue
        # tapaban el resto. Queda uno por componente, el mejor.
        vistos_comp, filtrados = set(), []
        for c in cands:
            if re.search(r"\.(vue|tsx|jsx)$", c["path"]):
                if c["path"] in vistos_comp:
                    continue
                vistos_comp.add(c["path"])
            filtrados.append(c)
        cands = filtrados
        # Un componente del front que encaja llama a SU backend: el handler de esa
        # ruta es punto de cambio aunque su cuerpo no nombre la tarea.
        # ClientPaymentMethodFormV2.vue -> POST /api/client/payment/{id} -> savePaymentMethod.
        vistos_h = {(c["name"], c["path"]) for c in cands}
        for c in list(cands[:12]):
            if not re.search(r"\.(vue|tsx|jsx)$", c["path"]):
                continue
            for x in d["cruces"]:
                if x.get("file") != c["path"]:
                    continue
                for r in d["rutas"]:
                    if r["verb"] == x["verb"] and _ruta_home(x["route"], r["route"]):
                        for h in r["handlers"]:
                            via = f"{c['path'].rsplit('/', 1)[-1]} -> {x['verb']} {r['route']}"
                            if (h, r["path"]) in vistos_h:
                                # ya era candidato por su cuerpo: dos evidencias independientes
                                # (lo que contiene + el front que la tarea nombra lo llama) se suman.
                                for o in cands:
                                    if o["name"] == h and o["path"] == r["path"] and not o.get("via"):
                                        o["score"], o["via"] = round(o["score"] + 0.9 * c["score"], 2), via
                                continue
                            vistos_h.add((h, r["path"]))
                            m = next((m for m in d["metodos"] if m["name"] == h and m["path"] == r["path"]), {})
                            cands.append({"score": round(0.9 * c["score"], 2), "project": p, "name": h,
                                          "params": m.get("params", ""), "ret": m.get("ret", ""),
                                          "cls": m.get("cls", ""), "path": r["path"], "hits": c["hits"],
                                          "capa": _capa(r["path"]),
                                          "via": f"{c['path'].rsplit('/', 1)[-1]} -> {x['verb']} {r['route']}"})
        # Navegación (Sidebar, Navbar, Menu, Breadcrumb, Layout): enumera TODAS las secciones de
        # la app y casa con casi cualquier tarea (Sidebar.tsx en una tarea real, Navbar.vue en un proyecto Laravel).
        # Solo cuenta si la tarea habla de la navegación misma.
        habla_nav = bool(set(terms) & {"menu", "sidebar", "navbar", "navegacion", "barra", "enlace"})
        if not habla_nav:
            for c in cands:
                if re.search(r"(?:^|/)(?:\w*(?:sidebar|navbar|navigation|breadcrumb|menu)\w*|layouts?)(?:/|\.\w+$)",
                             c["path"], re.I):
                    c["score"] = round(c["score"] * 0.3, 2)
        # Sigla en el nombre que la tarea no nombra (PSE, ACH, SNS...): es OTRO producto.
        # `createPSESiteConfig` subía por "config" en una tarea de franquicias de Venta Presente.
        tarea_up = {w.upper() for w in re.findall(r"[A-Za-z]{2,}", task)}
        for c in cands:
            siglas = set(re.findall(r"(?<![A-Z])([A-Z]{3,})(?=[A-Z][a-z]|\b|[^A-Za-z]|$)", c["name"]))
            if siglas and not siglas & tarea_up:
                c["score"] = round(c["score"] * 0.6, 2)
        # Cadena de EVENTOS: un candidato que escucha (o emite) un evento arrastra al que lo
        # emite y a los demás que lo escuchan. El orden de esos listeners es justo el bug de
        # "el correo falla y el estatus no se actualiza" (un proyecto Laravel un caso real).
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
                            # ya era candidato por su cuerpo: estar en la cadena del evento suma
                            for x in cands:
                                if (x["name"], x["path"]) == key and not x.get("via"):
                                    x["score"] = round(x["score"] + 0.8 * c["score"], 2)
                                    x["via"] = f"{'emite' if o['kind'] == 'emit' else 'escucha'} {e['event']}"
                            continue
                        vistos_e.add(key)
                        cands.append({"score": round(0.8 * c["score"], 2), "project": p, "name": nom,
                                      "params": "", "ret": "", "cls": "", "path": o["path"], "hits": c["hits"],
                                      "capa": _capa(o["path"]),
                                      "via": f"{'emite' if o['kind'] == 'emit' else 'escucha'} {e['event']}"})
        cands.sort(key=lambda c: -c["score"])
        top_sc0 = max((c["score"] for c in cands), default=1) or 1
        vistos_a = {(c["name"], c["path"]) for c in cands}

        def _anclar(path_f: str, nombre: str, motivo: str, peso: float = 0.95):
            ex = next((x for x in cands if x["path"] == path_f and (x["name"] == nombre or not nombre)), None)
            if ex:
                ex["score"] = round(max(ex["score"], peso * top_sc0), 2)
                ex["via"] = ex.get("via") or motivo
            elif (nombre, path_f) not in vistos_a:
                vistos_a.add((nombre, path_f))
                cands.append({"score": round(peso * top_sc0, 2), "project": p, "name": nombre or path_f.rsplit("/", 1)[-1],
                              "params": "", "ret": "", "cls": "", "path": path_f, "hits": [], "capa": _capa(path_f),
                              "via": motivo})

        # Clases que la tarea NOMBRA (`StoreSurgeryController`, `StoreSurgeryAction`): mandan.
        for cls_n in dict.fromkeys(re.findall(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b", task)):
            for c2 in d["codigo"]:
                if c2["path"].rsplit("/", 1)[-1].split(".")[0] == cls_n:
                    m_ = next((m for m in d["metodos"] if m["path"] == c2["path"]), None)
                    _anclar(c2["path"], m_["name"] if m_ else cls_n, f"la tarea nombra {cls_n}", 1.1)
                    break

        # Piezas del FRAMEWORK que una tarea nombra por su función, no por su clase.
        t_low = _sin_tildes(task).lower()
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
                    _anclar(c2["path"], "booted", "aislamiento por tenant (global scope)", 0.8)
        for rx, nom, motivo in anclas:
            for c2 in d["codigo"]:
                if re.search(rx, c2["path"]):
                    _anclar(c2["path"], nom, motivo)
                    break
        cands.sort(key=lambda c: -c["score"])
        # "Listado de facturas" = la ruta de COLECCIÓN `GET /invoices` y su handler.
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
                                      "ret": "", "cls": cls, "path": ruta_f, "hits": [], "capa": _capa(ruta_f), "via": via})
            cands.sort(key=lambda c: -c["score"])
        # Diversidad: como mucho 3 métodos del mismo fichero arriba. Los demás bajan
        # al final, no se pierden. Si no, un controlador con 6 handlers tapaba el Vue.
        por_fichero, arriba, abajo = {}, [], []
        for c in cands:
            por_fichero[c["path"]] = por_fichero.get(c["path"], 0) + 1
            (arriba if por_fichero[c["path"]] <= 3 else abajo).append(c)
        cands = arriba + abajo
        tablas = {}
        for b in d["bd"]:
            for tb in b["tables"]:
                sc, hits = _score(set(tb.split("_")), tb, terms)
                if b["kind"] == "DB_SCHEMA":
                    # las columnas cuentan: `suspendedMatches` está en `players`, no en el nombre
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
        # Cobertura: un proyecto grande acumula puntos por volumen; lo que manda es
        # cuántos conceptos de la tarea (no genéricos) cubre. un monolito Symfony (28k chunks)
        # ganaba a un microservicio en "reglas de criticidad" sin tener `criticality`.
        especificos = [b for b in terms if b not in _VERBOS_GENERICOS]
        if especificos:
            cubiertos = {h for c in cands[:30] for h in c["hits"]} | {h for v in tablas.values() for h in v["hits"]}
            evidencia *= 0.3 + 0.7 * len(set(especificos) & cubiertos) / len(especificos)
        # La IDENTIDAD declarada del proyecto (package.json, títulos de Swagger, cabecera
        # de main.ts) cuenta: "en el CMS" -> un CMS NestJS ("Admin CMS Backend").
        ident_txt = " ".join(d.get("identidad") or []).lower()
        ident_hits = [b for b, vs in terms.items()
                      if any(re.search(r"\b" + re.escape(v) + r"\b", ident_txt) for v in vs if len(v) >= 3)
                      and b in ("cms", "panel", "admin", "backoffice", "front", "api", "cache", "ingesta")]
        por_project[p] = {"cands": cands, "tablas": tablas, "rutas": rutas, "evidencia": round(evidencia, 1),
                           "identidad": d.get("identidad") or [], "ident_hits": ident_hits,
                           "terminos": sorted({h for c in cands[:30] for h in c["hits"]} |
                                              {h for v in tablas.values() for h in v["hits"]})}
    top = max((v["evidencia"] for v in por_project.values()), default=0) or 1
    for v in por_project.values():
        if v["ident_hits"]:
            v["evidencia"] = round(v["evidencia"] + 0.6 * top, 1)
    # Tarea de INTERFAZ (modal, botón, pantalla, vista, componente…): pesa el proyecto de front.
    ui = set(terms) & {"modal", "boton", "pantalla", "vista", "componente", "formulario", "tab", "pestana",
                       "front", "mostrar", "ocultar"}
    if ui:
        for p, v in por_project.items():
            d = cargar(table, p)
            rutas_c = [c["path"] for c in d.get("codigo", [])]
            n_ui = sum(1 for x in rutas_c if x.endswith((".tsx", ".vue", ".jsx")))
            if rutas_c and n_ui > 0.2 * len(rutas_c):
                # El monolito con vistas Vue (un monolito Symfony) no pesa igual que el front dedicado
                # (Manage V3) en una tarea de interfaz.
                # Un front dedicado no expone rutas HTTP; un monolito con vistas sí (499 en un monolito Symfony).
                factor = 0.4 if d.get("rutas") else 1.0
                v["evidencia"] = round(v["evidencia"] + 0.5 * top * len(ui) * factor, 1)
                v["ident_hits"] = sorted(set(v.get("ident_hits", [])) | {"interfaz"})
    # La tarea NOMBRA dónde va el cambio: "las queries ... EN un monolito Symfony por llamadas al
    # endpoint de un microservicio Laravel heredado". El proyecto tras "en" es el que se edita; el que va
    # tras "endpoint/servicio/api de" es al que se llama (ya existe). una tarea real ponía
    # de principal al microservicio por volumen de evidencia.
    sitio = _project_nombrado(task, list(por_project), r"\b(?:en|dentro de|desde)\s+(?:el\s+|la\s+)?")
    if sitio:
        por_project[sitio]["evidencia"] = round(por_project[sitio]["evidencia"] + 1.0 * top, 1)
        por_project[sitio]["ident_hits"] = sorted(set(por_project[sitio].get("ident_hits", [])) | {"la tarea lo nombra como sitio del cambio"})
    orden = sorted(por_project, key=lambda p: -por_project[p]["evidencia"])
    return {"terms": terms, "por_project": por_project, "orden": orden, "es_esquema": es_esquema}


def _project_nombrado(task: str, proyectos: list[str], prefijo: str) -> str | None:
    """Proyecto que la tarea nombra justo después de `prefijo` ("en un monolito Symfony").
    Casa por nombre completo o sin el prefijo que comparten varios proyectos."""
    t = _sin_tildes(task or "").lower()
    # Prefijo de empresa = primer segmento que comparten 2+ proyectos consultados
    # ("un grupo de microservicios-", "un grupo de servicios NestJS-"): la tarea suele omitirlo. Nada fijo en el código: el
    # RAG es de cualquier usuario y sus proyectos.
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


# ── Definición literal: ruta:línea y cuerpo ──────────────────────────────
def definicion(d: dict, nombre: str, path: str) -> tuple[int | None, str]:
    rx = re.compile(r"^\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const|readonly)\s+)*"
                    + re.escape(nombre) + r"\s*(?:=\s*(?:async\s*)?\(|[(<])")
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


def llamadores(d: dict, nombre: str, def_path: str) -> list[str]:
    rx_call = re.compile(r"(?:\.|\b)" + re.escape(nombre) + r"\s*\(")
    rx_def = re.compile(r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def)\s+)*"
                        + re.escape(nombre) + r"\s*[(<]")
    # Nombre ambiguo (`validate`, `create`, `update`... definido en varios ficheros):
    # una llamada por nombre no basta. El llamador tiene que nombrar la CLASE (o su
    # variable inyectada, o la constraint de un validador Symfony). Sin esto el
    # impacto de ResourceExistsValidator::validate listaba 15 controladores
    # que llamaban al validate() del formulario (una tarea real, medido).
    defs = {m["path"] for m in d.get("metodos", []) if m["name"] == nombre}
    ancla = None
    if len(defs) > 1 or nombre in _NOMBRES_GENERICOS:
        stem = def_path.rsplit("/", 1)[-1].split(".")[0]
        base = re.sub(r"(Validator|Service|Repository|Controller|Handler|Helper)$", "", stem) or stem
        ancla = re.compile(r"\b(%s|%s|%s)\b" % (re.escape(stem), re.escape(stem[:1].lower() + stem[1:]),
                                                 re.escape(base)))
    out = []
    for c in d.get("codigo", []):
        if ancla is not None and not ancla.search(c["body"]):
            continue
        for i, l in enumerate(c["body"].splitlines()):
            if rx_call.search(l) and not rx_def.match(l):
                out.append(f"{c['path']}:{c['line'] + i}")
    # Validador Symfony: lo invoca el framework por su constraint (`@ResourceExists`
    # en un DTO/entidad), no por nombre. Se listan los usos de la constraint.
    stem = def_path.rsplit("/", 1)[-1].split(".")[0]
    if nombre == "validate" and stem.endswith("Validator"):
        rx_c = re.compile(r"\b%s\b(?!Validator)" % re.escape(stem[:-9]))
        cons_path = def_path.replace(stem, stem[:-9])
        for c in d.get("codigo", []):
            if c["path"] in (def_path, cons_path):
                continue
            for i, l in enumerate(c["body"].splitlines()):
                if rx_c.search(l):
                    out.append(f"{c['path']}:{c['line'] + i} (constraint)")
    out = list(dict.fromkeys(out))
    return [r for r in out if not r.startswith(def_path + ":")][:12]


def _norm(r: str) -> str:
    r = re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|\$\{[^}]*\}", "{}", (r or "").split("?")[0])
    return "/" + "/".join(x for x in r.strip("/").split("/") if x)


def _coinciden(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    return min(len(a), len(b)) > 6 and (a.endswith(b) or b.endswith(a))


# ── Mapa de propagación (H12/H18/H14) ──────────────────────────────────────
def propagacion(table, projects: list[str], principal: dict, todos: list[str]) -> list[str]:
    p, nombre, path = principal["project"], principal["name"], principal["path"]
    d = cargar(table, p)
    out = [f"**`{nombre}`** (`{path}`, {principal.get('capa') or 'sin capa'}) en `{p}`:"]
    # Hacia arriba: llamadores, rutas que lo exponen, quién llama esas rutas
    calls = llamadores(d, nombre, path)
    if calls:
        out.append("- ⬆️ Lo llaman (literal): " + ", ".join(f"`{c}`" for c in calls[:8]))
    elif nombre == "validate" and path.rsplit("/", 1)[-1].split(".")[0].endswith("Validator"):
        _cons = path.rsplit("/", 1)[-1].split(".")[0][:-9]
        out.append(f"- ⬆️ Nadie lo llama por nombre: lo invoca Symfony al validar un objeto anotado con la "
                   f"constraint `@{_cons}` (en el docblock de la clase, que no se indexa). Buscar `{_cons}` "
                   f"en `src/Dto`/`src/Entity` antes de cambiar su contrato.")
    # La ruta que lo expone es la del controller cuyo handler CONTIENE la llamada:
    # la ruta declarada justo antes de la línea del llamador, en ese mismo fichero.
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
               and (not r.get("clases") or _clase_def in r["clases"])]
    for r in expone[:4]:
        out.append(f"- 🌐 Expuesto en `{r['verb']} {r['route']}` (`{r['path']}:{r['line']}`)")
        # Front del MISMO proyecto (Symfony Encore: assets/js) que llama la ruta.
        for c in (d.get("cruces") or []):
            if re.search(r"\.(vue|tsx|jsx|js|ts)$", c.get("file") or "") and c["verb"] == r["verb"] \
                    and (_ruta_home(c["route"], r["route"]) or _coinciden(c["route"], r["route"])):
                out.append(f"  - ⬆️ La llama el front: `{c['file']}` (`{c['from']}`)")
        for q in todos:
            if q == p:
                continue
            dq = cargar(table, q)
            for c in (dq.get("cruces") or []):
                if c["verb"] == r["verb"] and _coinciden(c["route"], r["route"]) and c["to"] in (None, p):
                    via = f"gateway `{c['from']}`" if c["from"].startswith("gateway:") else f"`{c['from']}`"
                    out.append(f"  - ⬆️ `{q}` llama esta ruta desde {via} (`{c['file']}`)")
    # Observer Eloquent de los modelos que recibe (`Invoice $invoice` -> InvoiceObserver):
    # el route-model binding no deja una escritura "a la tabla" que el extractor vea.
    _params = next((m["params"] for m in d.get("metodos", []) if m["name"] == nombre and m["path"] == path), "") \
        or " ".join(m["params"] for m in d.get("metodos", []) if m["path"] == path)   # símbolo = la clase
    for tipo in dict.fromkeys(re.findall(r"\b([A-Z]\w+)\s+\$\w+", _params or "")):
        _o = sorted({c["path"] for c in d.get("codigo", []) if c["path"].endswith(f"/{tipo}Observer.php")})
        if _o:
            out.append(f"- 👁️ El modelo `{tipo}` que recibe tiene observer: " + ", ".join(f"`{x}`" for x in _o)
                       + " (created/updated/deleted: saldos o estados pueden recalcularse ahí)")
    # Vista/componente: qué componentes usa en su plantilla (`<PaymentEditForm ...>`).
    if path.endswith(".vue"):
        _tags = set()
        for c in d.get("codigo", []):
            if c["path"] == path:
                _tags.update(re.findall(r"<([A-Z][A-Za-z0-9]+)", c["body"]))
        _comp = sorted({c["path"] for c in d.get("codigo", []) for t in _tags
                        if c["path"].endswith(f"/{t}.vue") and c["path"] != path})
        if _comp:
            out.append("- 🧩 Usa los componentes: " + ", ".join(f"`{x}`" for x in _comp[:8]))
    # Eventos: qué emite / escucha este fichero y quién más está en la cadena.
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
            out.append(f"- ⚡ Emite `{e['event']}`" + (f" → lo escuchan {', '.join(oyentes)}" if oyentes else
                                                      " (sin listeners indexados)"))
        if _reg:
            out.append(f"  - Registro de listeners del evento: `{_reg}` (`$listen` o auto-descubrimiento; "
                       "un registro doble ejecuta el listener dos veces)")
    # Hacia abajo: tablas que escribe/lee y quién más las toca (en todos los proyectos)
    mis = [b for b in d["bd"] if b["method"] == nombre and b["path"] == path]
    for b in mis[:3]:
        out.append(f"- ⬇️ {b['kind']} `{b['ops']}` en tablas {', '.join(f'`{t}`' for t in b['tables'])}")
        for tb in b["tables"][:4]:
            otros = []
            for q in todos:
                for b2 in cargar(table, q).get("bd") or []:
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
            _obs = _observers_de_tabla(d, tb)
            if _obs:
                out.append(f"  - `{tb}` tiene observer de modelo: " + ", ".join(f"`{o}`" for o in _obs)
                           + " (reacciona a created/updated/deleted: lógica de saldo o estado puede vivir ahí)")
            lect = _lectores(d, tb, nombre)
            if lect:
                out.append(f"  - `{tb}` la LEEN (cambiar su forma o sus valores les afecta): " + ", ".join(lect[:8]))
    # Salientes: llamadas HTTP desde el fichero/método y quién las atiende
    # Del MISMO fichero: por nombre de método, `__invoke`/`handle` casaban con las llamadas
    # de cualquier otro controlador del proyecto.
    sal = [c for c in d["cruces"] if c["file"] == path or (c["file"].endswith("/" + path.split("/")[-1]) and c["from"] == nombre)]
    for c in sal[:5]:
        atiende = ""
        for q in todos:
            if q == p:
                continue
            dq = cargar(table, q)
            for r in dq.get("rutas") or []:
                if r["verb"] == c["verb"] and _coinciden(c["route"], r["route"]):
                    atiende = f" → atiende `{q}` `{r['path']}:{r['line']}` ({', '.join(r['handlers'][:2])})"
                    # Si q es un gateway, seguir al servicio interno (segundo salto).
                    for g in dq.get("cruces") or []:
                        if g["from"].startswith("gateway:") and g["verb"] == c["verb"] and \
                                _coinciden("/" + g["from"].split(":", 1)[1], r["route"]) and g["to"]:
                            destino = cargar(table, g["to"]) if g["to"] in todos else {}
                            fin = next((x for x in destino.get("rutas") or []
                                        if x["verb"] == g["verb"] and _coinciden(g["route"], x["route"])), None)
                            atiende += (f" → `{g['to']}` `{g['verb']} {g['route']}`"
                                        + (f" (`{fin['path']}:{fin['line']}` {', '.join(fin['handlers'][:2])})" if fin else ""))
                            break
                    break
            if atiende:
                break
        out.append(f"- ➡️ Llama `{c['verb']} {c['route']}` desde `{c['from']}`{atiende}")
    # Dependencias inyectadas (H5): del constructor literal de su clase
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


# ── Convenciones por mayoría (H17) ─────────────────────────────────────────
def _reglas_php(php: dict[str, str]) -> list[str]:
    n = len(php) or 1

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


def patrones_de_nombres(d: dict) -> dict[str, dict]:
    return _naming.patrones(d.get("metodos", []))


def patrones_del_project(d: dict) -> dict:
    """Every naming pattern of the project, measured on its own index (cached with `d`),
    with the user's own conventions from Engram on top (they win)."""
    if "_patrones" in d and time.time() - d.get("_patrones_t", 0) < 30:
        return d["_patrones"]
    d["_patrones_t"] = time.time()
    esquemas = [b["raw"] for b in d.get("bd", []) if b["kind"] == "DB_SCHEMA"]
    paths = [c["path"] for c in d.get("codigo", [])] + [m["path"] for m in d.get("metodos", [])]
    d["_patrones"] = {
        "metodos": patrones_de_nombres(d),
        "bd": _naming.patron_bd(esquemas),
        "booleanas": _naming.patron_booleanas(_naming.booleanas(esquemas)),
        "ficheros": _naming.patron_ficheros(paths),
        "rutas": _naming.patron_rutas([r["route"] for r in d.get("rutas", [])]),
    }
    try:
        import novus_memory as _mem
        _naming.apply_user_rules(d["_patrones"], _mem.user_rules(d.get("project", "")))
    except Exception:
        pass  # without Engram the measured pattern is the only one
    return d["_patrones"]


def _nombres(d: dict) -> list[str]:
    P = patrones_del_project(d)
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


def conventions_por_mayoria(d: dict) -> list[str]:
    por_fichero: dict[str, str] = {}
    for c in d.get("codigo", []):
        por_fichero[c["path"]] = por_fichero.get(c["path"], "") + "\n" + c["body"]
    fuentes = {p: t for p, t in por_fichero.items() if not re.search(r"\.(spec|test)\.|/migrations?/", p)}
    n = len(fuentes) or 1

    def cuenta(rx):
        return [p for p, t in fuentes.items() if re.search(rx, t)]
    php = {p: t for p, t in fuentes.items() if p.endswith(".php")}
    if len(php) * 2 >= len(fuentes):
        # Proyecto PHP (un monolito Symfony): `any` y `console.*` no aplican al backend; medirlos
        # sobre los .vue del front daba "mayoría con console.*" a un Symfony con Monolog.
        return _reglas_php(php) + _nombres(d)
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
    serv = {p: t for p, t in fuentes.items() if re.search(r"\.service\.", p)}
    serv_q = [p for p, t in serv.items() if re.search(r"createQueryBuilder|\.query\(|\bSELECT\b", t)]
    if serv:
        reglas.append(f"- **Capas:** {len(serv) - len(serv_q)} de {len(serv)} servicios no arman queries. "
                      + ("Regla: **las queries van en el repository**; el service orchestrator; el controller solo "
                         "recibe el DTO y delega." if len(serv_q) * 3 < len(serv) else
                         "Varios servicios arman queries; seguir el patrón del módulo que se toca."))
    ctrl = {p: t for p, t in fuentes.items() if re.search(r"\.controller\.", p)}
    ctrl_mal = [p for p, t in ctrl.items() if re.search(r"Repository|createQueryBuilder|\.query\(", t)]
    if ctrl:
        reglas.append(f"- **Controllers:** {len(ctrl) - len(ctrl_mal)} de {len(ctrl)} sin acceso a datos. "
                      "Regla: nada de repositorios ni queries en el controller.")
    excs = cuenta(r"throw new \w*(Exception|Error)\b")
    trycatch = cuenta(r"\btry\s*\{")
    reglas.append(f"- **Errores:** `throw new …Exception` en {len(excs)} ficheros, `try/catch` en {len(trycatch)}. "
                  + ("Regla: lanzar las excepciones del proyecto y dejar el filtro global; try/catch solo para "
                     "recursos externos." if len(excs) >= len(trycatch) else "Seguir el patrón del módulo."))
    dtos = [p for p in fuentes if re.search(r"\.dto\.", p)]
    valid = [p for p in dtos if re.search(r"@Is[A-Z]\w*\(", fuentes[p])]
    if dtos:
        reglas.append(f"- **DTOs:** {len(valid)} de {len(dtos)} con class-validator. Regla: todo DTO de entrada valida "
                      "con decoradores `@Is*` y documenta con `@ApiProperty`.")
    reglas += _nombres(d)
    return reglas


# ── Código vs configuración vs infra (H20/H21) ────────────────────────────
_CONFIG_VARIABLE = re.compile(
    r"""process\.env\.([A-Z][A-Z0-9_]+)|get(?:<[^>]+>)?\(\s*['"]([A-Z][A-Z0-9_]+)['"]""",
)
_HTTP_ADAPTER = re.compile(r"\b(?:HttpService|HttpModule|axios|fetch|baseURL)\b")
_TECH_ENV_PREFIX = {
    "postgres": "DB|DATABASE|PG|POSTGRES", "reader/writer": "READ|REPLICA|DB",
    "redis": r"(?:^|_)REDIS(?:_|$)", "mongo": "MONGO", "cognito": "COGNITO",
    "s3": "S3|BUCKET|AWS", "sqs": "SQS|QUEUE", "cookie": "COOKIE|SESSION|JWT",
    "logs a fichero": "LOG", "stripe": "STRIPE", "cloudfront": "CLOUDFRONT|CDN",
    "route53": "DOMAIN|HOST",
}


def _config_variables(source: str) -> list[str]:
    return [first or second for first, second in _CONFIG_VARIABLE.findall(source)]


def tecnica(table, projects: list[str], task: str) -> list[str]:
    tl = _sin_tildes(task.lower())
    piezas = [k for k, rx in _TECH_EN_TAREA.items() if re.search(rx, tl)]
    if not piezas:
        return []
    out = []
    http_evidence = []
    for pieza in piezas:
        filas = []
        for p in projects:
            d = cargar(table, p)
            if not d or d.get("vacio"):
                continue
            rx = re.compile(_TECH[pieza])
            ficheros = sorted({c["path"] for c in d["codigo"] if rx.search(c["body"])})
            env_pattern = _TECH_ENV_PREFIX.get(pieza, "")
            envs = sorted({name for c in d["codigo"] if rx.search(c["body"])
                           for name in _config_variables(c["body"])
                           if env_pattern and re.search(env_pattern, name)})
            if pieza == "redis":
                for c in d["codigo"]:
                    lines = c["body"].splitlines()
                    for offset, source in enumerate(lines):
                        if not _HTTP_ADAPTER.search(" ".join(lines[max(0, offset - 2):offset + 1])):
                            continue
                        for name in _config_variables(source):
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


# ── La tarea frente al código (H11) ────────────────────────────────────────
def tarea_vs_codigo(task: str, cuerpos: list[tuple[str, str]]) -> list[str]:
    nums = re.findall(r"(\d+(?:[.,]\d+)?)\s*(%|por ciento|horas?|h\b|d[ií]as?|minutos?)", task.lower())
    if not nums or not cuerpos:
        return []
    out = []
    for valor, unidad in nums:
        es_pct = "%" in unidad or "ciento" in unidad
        rx = (re.compile(r"\b\d+(?:\.\d+)?\b(?=.*(?:pct|percent|%|/ ?100|\* ?0\.\d))|(?:pct|percent)\w*\s*=.*?\b\d+", re.I)
              if es_pct else re.compile(r"\b\d+\s*\*\s*60|\bhours?\b|expir|addHours|ttl|duration", re.I))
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


def rol_por_evidencia(d: dict, todos: dict) -> str:
    """Qué es el proyecto según su código: prefijos de rutas, a quién llama y quién lo llama."""
    pref = {}
    for r in d.get("rutas", []):
        seg = [x for x in r["route"].split("/") if x and not x.startswith((":", "{"))][:1]
        if seg:
            pref[seg[0]] = pref.get(seg[0], 0) + 1
    top = sorted(pref, key=lambda k: -pref[k])[:4]
    llama = {}
    for c in d.get("cruces", []):
        for q, dq in todos.items():
            if q != d["project"] and any(r["verb"] == c["verb"] and _coinciden(c["route"], r["route"])
                                         for r in dq.get("rutas", [])):
                llama[q] = llama.get(q, 0) + 1
                break
    lo_llaman = [q for q, dq in todos.items() if q != d["project"] and any(
        any(c["verb"] == r["verb"] and _coinciden(c["route"], r["route"]) for r in d.get("rutas", []))
        for c in dq.get("cruces", []))]
    partes = []
    if top:
        partes.append("expone " + ", ".join(f"/{k} ({pref[k]})" for k in top))
    if llama:
        partes.append("llama a " + ", ".join(f"`{q}` ({n})" for q, n in llama.items()))
    if lo_llaman:
        partes.append("lo llama " + ", ".join(f"`{q}`" for q in lo_llaman))
    return "; ".join(partes) or "sin rutas ni llamadas indexadas"


# ── Ensamblado: las secciones que van ANTES del plan ───────────────────────
_RX_COMPARAR = re.compile(r"\b(compar\w*|antes\b.*\bahora|diferencia\w*|versus|vs\.?|migra\w*|frente a)\b", re.I)


def comparacion(table, res: dict, task: str) -> str:
    """Pregunta de COMPARACIÓN entre proyectos que la tarea nombra ("cómo se hacían
    antes los pedidos automáticos en un microservicio Laravel heredado frente a cómo se procesan ahora en
    un microservicio NestJS"). El agente necesita los DOS lados por separado, con su
    código literal, y saber qué concepto NO existe en uno de ellos — no una guía de
    implementación del proyecto con más evidencia."""
    pp = res.get("por_project") or {}
    t = _sin_tildes(task or "").lower()
    nombrados = [p for p in pp if re.search(r"(?<![\w-])" + re.escape(p.lower()) + r"(?![\w-])", t)]
    if len(nombrados) < 2 or not _RX_COMPARAR.search(t):
        return ""
    tokens_nombre = {x for p in nombrados for x in re.split(r"[-_]", p.lower())}
    conceptos = [b for b in res["terms"] if b not in tokens_nombre and b not in _VERBOS_GENERICOS
                 and not set(res["terms"][b]) & tokens_nombre]
    out = ["## ⚖️ Comparación entre proyectos (cada lado por separado, literal del índice)",
           "_La tarea pide comparar: abajo, lo que el índice tiene de cada proyecto. Lo que NO aparece "
           "en un lado se dice explícitamente (puede no existir allí)._\n"]
    for p in nombrados:
        d = cargar(table, p)
        v = pp[p]
        cubiertos = {h for c in v["cands"][:60] for h in c["hits"]} | {h for tv in v["tablas"].values() for h in tv["hits"]}
        faltan = [b for b in conceptos if b not in cubiertos]
        out.append(f"### `{p}`" + (f" — se declara «{v['identidad'][0]}»" if v.get("identidad") else ""))
        if faltan:
            out.append(f"- ❗ **Sin rastro en `{p}`**: {', '.join(f'*{b}*' for b in faltan)} "
                       f"(ni en nombres, cuerpos ni tablas indexadas).")
        # Lógica, no documentación: fuera decoradores Swagger y DTOs.
        logica = [c for c in v["cands"] if not re.search(r"/swagger/|\.dto\.|\.decorator\.", c["path"])
                  and not re.search(r"(Swagger|Dto|DTO)$", c["name"])]
        tops = [c for c in logica if set(c["hits"]) & set(conceptos)][:5] or logica[:5]
        for c in tops:
            ln, _ = definicion(d, c["name"], c["path"])
            rr = [r for r in d.get("rutas") or [] if c["name"] in r["handlers"] and r["path"] == c["path"]]
            out.append(f"- `{c['name']}` (`{c['path']}:{ln or 1}`)"
                       + (f" — expuesto en `{rr[0]['verb']} {rr[0]['route']}`" if rr else ""))
        # Endpoints del proyecto sobre los conceptos: cómo se expone (y se procesaba) cada cosa.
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


_RX_MIGRACION = re.compile(r"(^|/)(migrations?|db/migrations|database/migrations|prisma/migrations)/[^/]+$")


def _siguiente(nombre: str) -> str:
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
        rutas = sorted({c["path"] for c in d.get("codigo", []) if _RX_MIGRACION.search(c["path"])})
        if not rutas:
            continue
        carpeta = rutas[-1].rsplit("/", 1)[0]
        ultima = rutas[-1]
        crea = []
        for tb in tablas:
            rx = re.compile(r"\b(CREATE|ALTER)\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?[`\"']?%s\b|create\(\s*['\"]%s['\"]"
                            % (re.escape(tb), re.escape(tb)), re.I)
            donde = sorted({c["path"] for c in d.get("codigo", []) if c["path"] in rutas and rx.search(c["body"])})
            if donde:
                crea.append(f"`{tb}` en " + ", ".join(f"`{x}`" for x in donde[:3]))
        out.append(f"- 🧱 `{p}` cambia el esquema con **migraciones** en `{carpeta}/` ({len(rutas)}; la última "
                   f"`{ultima}`)" + (f". Tablas de la tarea: {'; '.join(crea)}" if crea else "")
                   + f". **Un cambio de columnas lleva una migración nueva** ({_siguiente(ultima.rsplit('/', 1)[-1])}) "
                   "además de la entidad.")
    return out


_EXPIRY_CALL = re.compile(
    r"\b(?:p?expire(?:at)?|setex|psetex|ttl|expires?At|expires?In|expiration)\b"
    r"""|['"](?:EXAT|PXAT|EX|PX)['"]""", re.IGNORECASE,
)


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
        seen = set()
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
                detail += " · Cuerpo completo: " + _query_body(project, qualified, path)
            else:
                detail += " · **[CUERPO NO INDEXADO]** · Lanzar: " + _query_body(project, qualified, path)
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
                    if re.search(r"\b(?:endDate|endsAt|expiresAt|expirationDate)\??\s*:\s*(?:Date|datetime)\b", source):
                        if any(term.lower() in chunk["path"].lower()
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


def _query_body(project: str, qualified: str, path: str) -> str:
    query = json.dumps(f"show me the snippet of {qualified} in {path}")
    return f'`search_novus_knowledge({query}, type_filter="code", projects=[{json.dumps(project)}])`'


def secciones(table, res: dict, primary: str, projects: list[str], task: str) -> str:
    pp = res.get("por_project") or {}
    if not pp:
        return ""
    out: list[str] = []
    cmp_ = comparacion(table, res, task)
    if cmp_:
        out.append(cmp_)
    top_ev = max((v["evidencia"] for v in pp.values()), default=0) or 1
    datos = {p: cargar(table, p) for p in pp}

    def ref(c):
        ln, _ = definicion(datos[c["project"]], c["name"], c["path"])
        return f"{c['path']}:{ln}" if ln else c["path"]

    # 1. Dónde vive cada concepto (H13/H16)
    glos, ausentes = [], []
    for base, variantes in res["terms"].items():
        hits = [c for p in res["orden"] for c in pp[p]["cands"][:40] if base in c["hits"]]
        hits.sort(key=lambda c: -c["score"])
        tablas = [tb for p in res["orden"] for tb, v in pp[p]["tablas"].items() if base in v["hits"]]
        if not hits and not tablas:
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
                _m = next((_modelo_de_tabla(datos[p], t) for p in res["orden"][:2] if _modelo_de_tabla(datos[p], t)), None)
                _tb_txt.append(f"`{t}`" + (f" (modelo `{_m}`)" if _m else ""))
            partes.append("tablas " + ", ".join(_tb_txt))
        en = [v for v in variantes if v != base][:3]
        # Tarea en inglés: el término se muestra como lo escribió la tarea, no por su clave del glosario.
        _palabras = set(re.findall(r"[a-z]{3,}", _sin_tildes(task or "").lower()))
        etiqueta = base if base in _palabras else next(
            (w for w in sorted(_palabras) if any(w.startswith(v) for v in variantes if len(v) >= 4)), base)
        if etiqueta != base:
            en = [v for v in en if v != etiqueta]
        glos.append(f"- **{etiqueta}**" + (f" (en el código: {', '.join(en)})" if en else "") + " → " + "; ".join(partes))
    if ausentes:
        glos.append("- Sin rastro en el código (lógica nueva o palabra de la descripción): "
                    + ", ".join(f"*{a}*" for a in ausentes))
    out.append("## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n\n"
               "_Usa estos nombres: el código está en inglés y lo nuevo sigue el vocabulario existente._\n\n"
               + "\n".join(glos))

    # 2. Qué proyectos tocar (H13/H21), con su rol POR EVIDENCIA (H15)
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
        ident = (f" — se declara «{v['identidad'][0]}»" + (f" (la tarea dice {', '.join(v['ident_hits'])})"
                 if v.get("ident_hits") else "")) if v.get("identidad") else ""
        filas.append(f"- `{p}` — {rol} (evidencia {v['evidencia']}){ident} — {rol_por_evidencia(datos[p], datos)}: {syms}"
                     + (f"; tablas {tbs}" if tbs else "") + (f"; rutas {rts}" if rts else ""))
    roles = [f"- La tarea dice **{', '.join(v['ident_hits'])}** → es `{p}`, que se declara «{v['identidad'][0]}»"
             + (f" ({v['identidad'][1]})" if len(v['identidad']) > 1 and v['identidad'][1] != v['identidad'][0] else "")
             + (". La interfaz que lo usa no está indexada; su API sí." if "interfaz" not in v["ident_hits"] else ".")
             for p, v in pp.items() if v.get("ident_hits") and v.get("identidad")]
    out.append("## 🎯 Proyectos a tocar (por evidencia, no por el orden de la consulta)\n\n"
               + ("\n".join(roles) + "\n" if roles else "") + "\n".join(filas))

    # 2b. Esquema actual de las tablas de la tarea (H7), en todos los proyectos
    esq = []
    for p in res["orden"]:
        orden_t = sorted(pp[p]["tablas"].items(), key=lambda kv: (-len(kv[1]["hits"]), -kv[1]["score"]))
        max_hits = max((len(v["hits"]) for _t, v in orden_t), default=0)
        for tb, v in orden_t[:6]:
            if max_hits > 1 and len(v["hits"]) < max_hits:
                continue  # con tablas que reúnen varios conceptos, las de uno solo son ruido
            for b in v["lineas"]:
                if b["kind"] == "DB_SCHEMA":
                    raw = b["raw"]
                    if len(raw) > 700:
                        # se recorta, pero las columnas que nombra la tarea se quedan siempre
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

    # 3. Código vs configuración vs infra (H20/H21)
    tec = tecnica(table, projects, task)
    if tec:
        out.append("## ⚙️ ¿Código, configuración o infraestructura?\n\n" + "\n".join(tec))

    # 4. Mapa de propagación (H12/H14/H18)
    # Los 2 primeros FICHEROS distintos y, si entre los 6 primeros hay uno que está en
    # una cadena de eventos, también ese: el bug suele estar en el orden de los listeners.
    claves, _vf = [], set()
    for c in pp.get(primary, {}).get("cands", [])[:6]:
        if c["path"] in _vf:
            continue
        # 3 ficheros distintos: en una tarea real el tercero (OrderPaymentTypeService) es el
        # que lleva la cadena un monolito Symfony -> gateway -> microservicio.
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

    # 5. La tarea frente al código (H11) y cuerpos literales (H4/H10)
    cuerpos = []
    for c in claves[:3]:
        ln, body = definicion(datos[c["project"]], c["name"], c["path"])
        if ln and body:
            cuerpos.append((f"{c['path']}:{ln}", body, c))
    tvc = tarea_vs_codigo(task, [(r, b) for r, b, _ in cuerpos])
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
            follow_up = ("\nLanzar: " + _query_body(c["project"], c["name"], ruta)
                         if len(lineas) > tope else "")
            # `r` es "path:línea": endswith(".php") nunca casaba y todo salía como ```ts.
            ext = ("php" if ".php:" in r else "python" if ".py:" in r else "vue" if ".vue:" in r
                   else "tsx" if ".tsx:" in r else "ts")
            bloques.append(f"`{r}` — `{c['name']}` ({c['project']})\n```{ext}\n{txt}\n```{follow_up}")
        out.append("## 📄 Cuerpos literales de los puntos de cambio (del índice, byte a byte)\n\n" + "\n\n".join(bloques))

    # 6. Reglas del proyecto por mayoría (H17)
    if primary in datos:
        nombres = _nombres(datos[primary])
        if nombres:
            out.append(f"## ✍️ Cómo nombrar lo que crees en `{primary}` (patrón medido en su propio código)\n\n"
                       + "\n".join(nombres)
                       + "\n- Cada método nuevo sigue este patrón; `review_change` lo comprueba y señala el que no.")
        reglas = [r for r in conventions_por_mayoria(datos[primary]) if r not in nombres]
        test_convention = re.search(r"(?m)^TESTS: .+$", datos[primary].get("conv") or "")
        if test_convention:
            reglas.append(f"- {test_convention.group()}")
        if reglas:
            out.append(f"## 📏 Reglas de `{primary}` (medidas sobre todo el proyecto: la mayoría manda)\n\n"
                       + "\n".join(reglas))
    return "\n\n".join(out) + "\n"


# ── Revisión de un cambio antes de subirlo (H17) ───────────────────────────


_LITERAL = re.compile(r"""^(?:-?\d+(?:\.\d+)?|true|false|null|undefined|None|True|False|''|""|\[\]|\{\}|'[^']*'|"[^"]*")$""")


def campos_repetidos(texto: str) -> list[tuple[int, str, str]]:
    """Keys of one object literal that get the very same value (`a: x.y, b: x.y`).

    An agent that does not know which name the code expects tends to return the
    same value under several names; it compiles and follows the naming pattern,
    so nothing else catches it. Only property reads count: literals and shared
    variables (`createdAt: now, updatedAt: now`) repeat for good reasons. Returns (line, key, key it repeats)."""
    out: list[tuple[int, str, str]] = []
    bloque: dict[str, str] = {}
    for i, l in enumerate(texto.splitlines(), 1):
        m = re.match(r"^\s*([A-Za-z_$][\w$]*)\s*:\s*(.+?)\s*,?\s*$", l)
        if not m or m.group(2).endswith((";", "{", "(", "[")) or "=>" in m.group(2):
            if re.search(r"[{}]", l):
                bloque = {}
            continue
        clave, valor = m.group(1), re.sub(r"\s+", "", m.group(2))
        # Only a property read (`streak.current`, `row.total`) under two names is the smell:
        # a shared variable (`createdAt: now, updatedAt: now`) or a literal repeats for a reason.
        if _LITERAL.match(valor) or not re.fullmatch(r"[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)+", valor):
            continue
        if valor in bloque:
            out.append((i, clave, bloque[valor]))
        else:
            bloque[valor] = clave
    return out


def revisar(table, project: str, archivos: dict[str, str]) -> list[str]:
    """Compara los ficheros editados con las reglas por mayoría del proyecto y
    con su mapa de impacto. Devuelve hallazgos con `ruta:línea`."""
    d = cargar(table, project)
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
    pats = patrones_del_project(d)["metodos"]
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
        for ln, clave, otra in campos_repetidos(texto):
            hallazgos.append(f"- ❌ `{rel}:{ln}` `{clave}` repite el valor de `{otra}` en el mismo objeto: un dato, "
                             "un campo. Quita el duplicado y usa el nombre que ya existe (o uno solo nuevo).")
        P = patrones_del_project(d)
        if rel not in conocidos:
            for f in _naming.revisar_fichero(rel, P["ficheros"]):
                hallazgos.append(f"- ❌ {f}")
        tablas_n, cols_n = _naming.bd_nuevas(texto)
        for t, ln in tablas_n:
            if t not in tablas_existentes:
                for f in _naming.revisar_tabla(t, P["bd"]):
                    hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for c, ln in cols_n:
            for f in _naming.revisar_columna(c, P["bd"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for c, ln in _naming.booleanas_nuevas(texto):
            for f in _naming.revisar_booleana(c, P["booleanas"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        for r, ln in _naming.rutas_nuevas(texto):
            for f in _naming.revisar_ruta(r, P["rutas"]):
                hallazgos.append(f"- ❌ `{rel}:{ln}` {f}")
        pat = pats.get(_naming.familia(path)) or pats.get("other")
        if pat:
            for nombre, linea in _naming.definidos(texto, path):
                if nombre in existentes:
                    continue  # already in the index: renaming it is a different change
                if nombre.startswith(("test_", "Test")) and re.search(r"(\.(spec|test)\.|(^|/)tests?/|test_\w+\.py$)", rel):
                    continue  # the test runner names tests, not the project's pattern
                for f in _naming.revisar_nombre(nombre, pat):
                    hallazgos.append(f"- ❌ `{rel}:{linea}` {f}")
        if ".dto." in path:
            props = re.findall(r"^\s*(\w+)\s*[?!]?\s*:\s*[^;]+;", texto, re.M)
            if props and not re.search(r"@Is[A-Z]\w*\(", texto):
                hallazgos.append(f"- ❌ `{rel}`: DTO sin validación `@Is*` (el proyecto valida los DTOs de entrada).")
        # Impacto: métodos definidos en el fichero -> llamadores fuera de los editados
        # Definitions only (the old regex also took calls like `print(f"{x}")` for one).
        linea_de: dict[str, int] = {}
        for n, ln in _naming.definidos(texto, path):
            linea_de.setdefault(n, ln)
        for nombre in linea_de:
            if nombre in ("if", "for", "while", "switch", "constructor", "catch"):
                continue
            fuera = [c for c in llamadores(d, nombre, rel) if c.rsplit(":", 1)[0] not in archivos]
            if fuera:
                hallazgos.append(f"- 🔎 `{nombre}` (en `{rel}:{linea_de[nombre]}`) lo llaman también: " + ", ".join(f"`{c}`" for c in fuera[:5])
                                 + " — revisa que sigan funcionando con el cambio.")
        t = d["tests"].get(rel)
        if t:
            specs = re.findall(r"(\S+\.(?:spec|test)\.\w+)", t)
            if specs and not any(sp in archivos for sp in specs):
                hallazgos.append(f"- 🧪 `{rel}` tiene tests ({', '.join(f'`{x}`' for x in specs[:2])}) y no se tocaron: "
                                 "actualízalos para cubrir el cambio.")
    try:
        import novus_memory as _mem
        hallazgos += _mem.files_warning(project, list(archivos))
    except Exception:
        pass  # without Engram there is nothing remembered about these files
    return hallazgos or ["- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes."]


def ficheros_de_configuracion(table, projects: list[str], task: str) -> list[tuple[str, str]]:
    """(proyecto, fichero) de configuración de las piezas técnicas que nombra la tarea."""
    out = []
    for l in tecnica(table, projects, task):
        m = re.match(r"\s+- `([\w.\-]+)`: usa .*?configuración en (.*?)(?:; variables|$)", l)
        if m:
            for f in re.findall(r"`([^`]+)`", m.group(2)):
                out.append((m.group(1), f))
    return list(dict.fromkeys(out))
