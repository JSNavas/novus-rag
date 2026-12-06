"""Deterministic Spanish -> code vocabulary bridge for retrieval.

The LLM rephrase path is useful but depends on a provider that can time out.
This module gives `ask` a cheap, local expansion: when enabled, the query is
augmented with the English/code terms that the index actually contains. It is
opt-in (`NOVUS_QUERY_GLOSSARY=1`) because a project may prefer its own terms.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path

STOP = {
    "de", "la", "el", "los", "las", "un", "una", "unos", "unas", "que", "qué",
    "como", "cómo", "donde", "dónde", "cuando", "cuándo", "por", "para", "con",
    "sin", "del", "al", "en", "se", "su", "sus", "es", "son", "y", "o", "a",
    "lo", "le", "les", "me", "mi", "nos", "si", "sí", "no", "más", "mas",
}

GLOSSARY = {
    "coseguro": "coinsurance copay",
    "expediente": "record case",
    "factura": "invoice billing",
    "facturas": "invoice billing",
    "facturación": "billing invoice",
    "pago": "payment",
    "pagos": "payment",
    "seguro": "insurance",
    "seguros": "insurance",
    "médico": "medical health",
    "médica": "medical health",
    "adjuntar": "attach",
    "saldo": "balance",
    "cirugía": "surgery",
    "cirugías": "surgery",
    "controlador": "controller",
    "exportar": "export",
    "exporta": "export",
    "imprimir": "print",
    "eliminar": "delete",
    "elimina": "delete",
    "estado": "status",
    "actualizar": "update",
    "actualizan": "update",
    "archivo": "file",
    "descargar": "download",
    "descarga": "download",
    "validar": "validate",
    "validan": "validate",
    "campos": "fields",
    "petición": "request",
    "paciente": "patient",
    "pacientes": "patient",
    "doctor": "doctor",
    "médicos": "doctor",
    "proveedor": "supplier",
    "inventario": "inventory",
    "cita": "appointment",
    "anular": "cancel void",
    "retiro": "withdrawal",
    "retiros": "withdrawal",
    "pendiente": "pending balance",
    "calcula": "calculate compute",
    "cambia": "change update",
    "guarda": "store save",
    "listado": "list",
    "borrador": "draft",
    "pagables": "payable",
    "servicio": "service",
    "conecta": "connect calls",
    "llama": "calls",
    # Common business/CRUD vocabulary. The project glossary built from the
    # index adds the project's own terms on top of these.
    "función": "function", "funcion": "function",
    "gestiona": "manage handle", "gestionan": "manage handle",
    "gestionar": "manage handle", "maneja": "handle", "manejan": "handle",
    "procesa": "process", "procesan": "process",
    "verifica": "check verify", "comprueba": "check verify",
    "crea": "create", "crean": "create", "crear": "create",
    "envía": "send", "envia": "send", "enviar": "send",
    "recibe": "receive", "recibir": "receive",
    "busca": "search find", "buscar": "search find",
    "obtiene": "get fetch", "obtener": "get fetch",
    "muestra": "show", "mostrar": "show",
    "filtra": "filter", "filtrar": "filter",
    "ordena": "sort", "ordenar": "sort",
    "genera": "generate", "generar": "generate",
    "registra": "register log", "registrar": "register log",
    "consulta": "query", "consultar": "query",
    "listar": "list", "editar": "edit", "borrar": "delete",
    "aprobar": "approve", "rechazar": "reject",
    "cancelar": "cancel", "cerrar": "close", "abrir": "open",
    "asignar": "assign", "desvincular": "detach", "sincronizar": "sync",
    "subir": "upload", "cargar": "upload", "monto": "amount",
    "importe": "amount", "depósito": "deposit", "deposito": "deposit",
    "reembolso": "refund", "comisión": "fee", "comision": "fee",
    "impuesto": "tax", "moneda": "currency", "transferencia": "transfer",
    "liquidación": "settlement", "liquidacion": "settlement",
    "póliza": "policy", "poliza": "policy", "cobertura": "coverage",
    "copago": "copay", "deducible": "deductible", "reclamo": "claim",
    "existencias": "stock", "almacén": "warehouse", "almacen": "warehouse",
    "pedido": "order", "envío": "shipment", "envio": "shipment", "detalle": "detail", "seguimiento": "tracking",
    "cliente": "customer client", "cuenta": "account",
    "contraseña": "password", "contrasena": "password",
    "sesión": "session", "sesion": "session",
    "autenticación": "authentication", "autenticacion": "authentication",
    "autorización": "authorization", "autorizacion": "authorization",
    "empresa": "company", "sucursal": "branch", "oficina": "office",
    "departamento": "department", "equipo": "team",
    "empleado": "employee", "trabajador": "worker",
    "gerente": "manager", "gestor": "manager",
    "suscripción": "subscription", "suscripcion": "subscription",
    "contrato": "contract", "acuerdo": "agreement",
    "campaña": "campaign", "campana": "campaign", "liga": "league",
    "jugador": "player", "torneo": "tournament", "partido": "match",
    "encuentro": "match", "jornada": "fixture matchday",
    "clasificación": "leaderboard ranking", "clasificacion": "leaderboard ranking",
    "paquete": "package", "consumible": "consumable",
    "anuncio": "ad advertisement", "publicidad": "advertising",
    "conciliación": "reconciliation", "conciliacion": "reconciliation",
    "anulación": "override void", "anulacion": "override void",
    "formación": "formation lineup", "formacion": "formation lineup",
    "instantánea": "snapshot", "instantanea": "snapshot",
    "mercado": "market", "entrada": "ticket", "oráculo": "oracle",
    "oraculo": "oracle", "notificación": "notification",
    "notificacion": "notification", "mensaje": "message",
    "comentario": "comment", "correo": "email", "adjunto": "attachment",
    "informe": "report", "reporte": "report", "panel": "dashboard",
    "tablero": "dashboard", "gráfico": "chart", "grafico": "chart",
    "métrica": "metric", "metrica": "metric",
    "estadística": "statistic", "estadistica": "statistic",
    "conteo": "count", "búsqueda": "search", "busqueda": "search",
    "filtro": "filter", "paginación": "pagination",
    "paginacion": "pagination", "lista": "list", "método": "method",
    "metodo": "method", "clase": "class", "interfaz": "interface",
    "evento": "event", "manejador": "handler", "repositorio": "repository",
    "modelo": "model", "vista": "view", "componente": "component",
    "página": "page", "pagina": "page", "formulario": "form",
    "campo": "field", "botón": "button", "boton": "button",
    "imagen": "image", "ubicación": "location", "ubicacion": "location",
    "dirección": "address", "direccion": "address", "contacto": "contact",
    "teléfono": "phone", "telefono": "phone", "país": "country",
    "pais": "country", "ciudad": "city", "fecha": "date",
    "hora": "time", "duración": "duration", "duracion": "duration",
    "rango": "range", "límite": "limit", "limite": "limit",
    "tamaño": "size", "tamano": "size", "grupo": "group",
    "suma": "sum", "promedio": "average", "porcentaje": "percentage",
    "tasa": "rate", "precio": "price", "costo": "cost",
    "valor": "value", "cantidad": "quantity", "peso": "weight",
    "regla": "rule", "condición": "condition", "condicion": "condition",
    "lógica": "logic", "logica": "logic", "flujo": "flow",
    "paso": "step", "disparador": "trigger", "ruta": "route path",
    "protección": "guard", "proteccion": "guard", "error": "error",
    "activo": "active", "inactivo": "inactive",
    "habilitado": "enabled", "deshabilitado": "disabled",
    "configuración": "config setting", "configuracion": "config setting",
    "ajuste": "setting", "registro": "log record",
    "auditoría": "audit", "auditoria": "audit", "historial": "history",
    "versión": "version", "version": "version",
    "migración": "migration", "migracion": "migration",
    "tabla": "table", "columna": "column", "fila": "row",
    "índice": "index", "indice": "index", "cola": "queue",
    "trabajo": "job", "tarea": "task", "plantilla": "template",
    "tema": "theme",
    # Multi-word business phrases. A single word is often ambiguous
    # ("médicos" is both doctors and medical), so the phrase wins.
    "seguro médico": "health insurance healthinsurances", "seguros médicos": "health insurance healthinsurances",
    "seguro de salud": "health insurance healthinsurances", "seguros de salud": "health insurance healthinsurances",
    "historia clínica": "medical record", "historial clínico": "medical record",
    "estado de cuenta": "account statement", "libro mayor": "ledger",
    "cuenta por pagar": "accounts payable", "cuentas por pagar": "accounts payable",
    "cuenta por cobrar": "accounts receivable", "cuentas por cobrar": "accounts receivable",
    "orden de compra": "purchase order", "órdenes de compra": "purchase order",
    "inicio de sesión": "login", "cierre de sesión": "logout",
    "base de datos": "database", "máquina de estados": "state machine",
    "gestor de casos": "case manager", "gestión de casos": "case management",
    "saldo pendiente": "pending balance", "cuenta pendiente": "pending balance",
    "factura pendiente": "pending invoice", "pago pendiente": "pending payment",
    "documento requerido": "required document", "documentos requeridos": "required document",
}


def _tokens(text: str) -> set[str]:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return {w for w in re.findall(r"[a-z0-9_]{3,}", text.lower()) if w not in STOP}


_PROJECT_CACHE: dict[tuple[str, float], dict[str, str]] = {}


def _project_glossary(project: str | None) -> dict[str, str]:
    if not project:
        return {}
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", project)
    base = Path(os.getenv("NOVUS_HOME") or Path.home() / ".novus-rag")
    path = base / "glossary" / f"{slug}.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    key = (str(path), mtime)
    if key in _PROJECT_CACHE:
        return _PROJECT_CACHE[key]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    terms = {}
    for word, value in raw.items():
        if isinstance(word, str) and isinstance(value, str) and value.strip():
            terms[word] = value.strip()
    _PROJECT_CACHE[key] = terms
    return terms


def glossary_for(project: str | None = None) -> dict[str, str]:
    """Built-in terms plus the project's own Spanish -> code vocabulary."""
    merged = dict(GLOSSARY)
    merged.update(_project_glossary(project))
    return merged


def _candidates(word: str) -> set[str]:
    """Exact token plus cheap singular/plural variants.

    A query says ``withdrawals`` but the glossary key is ``withdrawal`` (and the
    reverse). Only suffix changes are tried, so this never invents a new root.
    """
    out = {word}
    if word.endswith("ies") and len(word) > 4:
        out.add(word[:-3] + "y")
    elif word.endswith("es") and len(word) > 4:
        out.add(word[:-2])
    elif word.endswith("s") and len(word) > 3:
        out.add(word[:-1])
    else:
        out.add(word + "s")
    return out


def _norm_text(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def query_expand(text: str, project: str | None = None) -> str:
    """Return the query plus the built-in and project English/code terms."""
    words = _tokens(text)
    wanted = set()
    for word in words:
        wanted |= _candidates(word)
    normalized_text = _norm_text(text)
    extra: list[str] = []
    for word, terms in glossary_for(project).items():
        normalized = _norm_text(word)
        matched = normalized in normalized_text if " " in normalized else normalized in wanted
        if matched:
            extra.extend(str(terms).split())
    return " ".join([text, *dict.fromkeys(extra)]) if extra else text
