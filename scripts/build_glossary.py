"""Build a Spanish -> English project glossary from the code index.

The code is English; the questions can be Spanish. The glossary bridges exactly
that direction: if the code contains ``withdrawal``, a question with ``retiros``
finds it even though the Spanish word never appears in the project.

It is deterministic: it reads the project's own code identifiers and paths,
adds plurals and common verb forms, and writes the result to
``~/.novus-rag/glossary/<project>.json`` (or ``--out``). No LLM, no quota.

    python -m bench.build_glossary --db <lancedb> --project dcscare
"""
from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path

# English code term -> Spanish business terms. It is intentionally curated and
# broad: the builder only emits a pair when at least one side appears in the
# project, so a large dictionary does not create noise.
PAIRS: dict[str, tuple[str, ...]] = {
    # money / billing
    "withdrawal": ("retiro", "retirada", "retirar"),
    "withdraw": ("retirar", "retiro"),
    "payout": ("pago", "retiro", "desembolso"),
    "deposit": ("depósito", "depositar", "ingreso"),
    "disbursement": ("desembolso", "pago"),
    "balance": ("saldo", "balance"),
    "ledger": ("libro mayor", "registro contable", "libro"),
    "invoice": ("factura",),
    "billing": ("facturación", "facturar"),
    "payment": ("pago", "pagar"),
    "refund": ("reembolso", "devolución", "devolver"),
    "charge": ("cargo", "cobro", "cobrar"),
    "fee": ("comisión", "tarifa"),
    "tax": ("impuesto",),
    "currency": ("moneda",),
    "amount": ("monto", "importe", "cantidad"),
    "subtotal": ("subtotal",),
    "discount": ("descuento",),
    "credit": ("crédito",),
    "debit": ("débito",),
    "transaction": ("transacción",),
    "transfer": ("transferencia", "transferir"),
    "settlement": ("liquidación", "liquidar"),
    "claim": ("reclamo", "solicitud", "reclamar"),
    "policy": ("póliza", "política"),
    "coverage": ("cobertura",),
    "coinsurance": ("coseguro",),
    "copay": ("copago",),
    "deductible": ("deducible",),
    "insurance": ("seguro",),
    # health / records
    "patient": ("paciente",),
    "doctor": ("médico", "doctor"),
    "hospital": ("hospital",),
    "record": ("expediente", "registro"),
    "case": ("caso",),
    "surgery": ("cirugía", "operación"),
    "appointment": ("cita",),
    "schedule": ("agenda", "horario", "programar"),
    "calendar": ("calendario",),
    "clinical": ("clínico",),
    "diagnosis": ("diagnóstico",),
    "treatment": ("tratamiento",),
    "prescription": ("receta",),
    "document": ("documento",),
    "required": ("requerido", "obligatorio"),
    "optional": ("opcional",),
    # inventory / commerce
    "supplier": ("proveedor",),
    "inventory": ("inventario",),
    "stock": ("existencias", "stock"),
    "product": ("producto",),
    "category": ("categoría",),
    "warehouse": ("almacén",),
    "purchase": ("compra", "comprar"),
    "order": ("pedido", "orden", "ordenar"),
    "shipment": ("envío", "enviar"),
    "customer": ("cliente",),
    "client": ("cliente",),
    "provider": ("proveedor", "prestador"),
    "payer": ("pagador",),
    # identity / access
    "user": ("usuario",),
    "role": ("rol",),
    "permission": ("permiso",),
    "account": ("cuenta",),
    "login": ("inicio de sesión", "ingresar"),
    "logout": ("cerrar sesión", "salir"),
    "password": ("contraseña",),
    "session": ("sesión",),
    "authentication": ("autenticación",),
    "authorization": ("autorización",),
    "admin": ("administrador",),
    "tenant": ("inquilino", "tenant"),
    "company": ("empresa",),
    "organization": ("organización",),
    "branch": ("sucursal", "rama"),
    "office": ("oficina",),
    "department": ("departamento",),
    "team": ("equipo",),
    "member": ("miembro",),
    "employee": ("empleado",),
    "worker": ("trabajador",),
    "manager": ("gerente", "gestor"),
    "plan": ("plan",),
    "subscription": ("suscripción",),
    "contract": ("contrato",),
    "agreement": ("acuerdo",),
    "campaign": ("campaña",),
    "league": ("liga",),
    "player": ("jugador",),
    "tournament": ("torneo",),
    "match": ("partido", "encuentro"),
    "fixture": ("jornada", "fixture"),
    "leaderboard": ("clasificación", "tabla"),
    "ranking": ("clasificación",),
    "package": ("paquete",),
    "consumable": ("consumible",),
    "ad": ("anuncio", "publicidad"),
    "advertisement": ("anuncio", "publicidad"),
    "reconciliation": ("conciliación",),
    "override": ("anulación", "excepción"),
    "formation": ("formación", "alineación"),
    "snapshot": ("instantánea", "captura"),
    "market": ("mercado",),
    "ticket": ("ticket", "entrada"),
    "oracle": ("oráculo",),
    # communication / files
    "notification": ("notificación", "notificar"),
    "message": ("mensaje",),
    "comment": ("comentario", "comentar"),
    "chat": ("chat", "conversación"),
    "email": ("correo", "correo electrónico"),
    "attachment": ("adjunto",),
    "file": ("archivo",),
    "upload": ("subir", "cargar"),
    "download": ("descargar",),
    "export": ("exportar",),
    "import": ("importar",),
    "print": ("imprimir",),
    "report": ("informe", "reporte"),
    "dashboard": ("panel", "tablero"),
    "chart": ("gráfico",),
    "metric": ("métrica",),
    "statistic": ("estadística",),
    "count": ("conteo", "contar"),
    "search": ("buscar", "búsqueda"),
    "filter": ("filtro", "filtrar"),
    "pagination": ("paginación",),
    "list": ("listado", "lista", "listar"),
    # crud / verbs
    "create": ("crear",),
    "update": ("actualizar",),
    "delete": ("eliminar", "borrar"),
    "store": ("guardar", "almacenar"),
    "save": ("guardar",),
    "edit": ("editar",),
    "show": ("mostrar", "ver"),
    "get": ("obtener", "traer"),
    "fetch": ("obtener",),
    "find": ("buscar", "encontrar"),
    "manage": ("gestionar", "administrar", "manejar"),
    "handle": ("manejar", "gestionar", "procesar"),
    "process": ("procesar",),
    "calculate": ("calcular",),
    "compute": ("computar", "calcular"),
    "validate": ("validar",),
    "check": ("verificar", "comprobar"),
    "verify": ("verificar",),
    "approve": ("aprobar",),
    "reject": ("rechazar",),
    "cancel": ("cancelar", "anular"),
    "void": ("anular",),
    "close": ("cerrar",),
    "open": ("abrir",),
    "assign": ("asignar",),
    "attach": ("adjuntar", "vincular"),
    "detach": ("desvincular", "quitar"),
    "link": ("enlazar", "vincular"),
    "sync": ("sincronizar",),
    "send": ("enviar",),
    "receive": ("recibir",),
    "request": ("solicitud", "petición", "pedir"),
    "response": ("respuesta",),
    "function": ("función",),
    "method": ("método",),
    "class": ("clase",),
    "interface": ("interfaz",),
    "event": ("evento",),
    "listener": ("escucha", "oyente"),
    "handler": ("manejador", "gestor"),
    "controller": ("controlador",),
    "service": ("servicio",),
    "repository": ("repositorio",),
    "model": ("modelo",),
    "view": ("vista",),
    "component": ("componente",),
    "page": ("página",),
    "form": ("formulario",),
    "field": ("campo",),
    "button": ("botón",),
    "image": ("imagen",),
    "location": ("ubicación",),
    "address": ("dirección",),
    "contact": ("contacto",),
    "phone": ("teléfono",),
    "country": ("país",),
    "city": ("ciudad",),
    "date": ("fecha",),
    "time": ("hora", "tiempo"),
    "start": ("inicio", "comenzar"),
    "end": ("fin", "terminar"),
    "duration": ("duración",),
    "range": ("rango",),
    "limit": ("límite",),
    "size": ("tamaño",),
    "sort": ("ordenar",),
    "group": ("grupo", "agrupar"),
    "sum": ("suma", "sumar"),
    "average": ("promedio",),
    "percentage": ("porcentaje",),
    "rate": ("tasa", "tarifa"),
    "price": ("precio",),
    "cost": ("costo",),
    "value": ("valor",),
    "quantity": ("cantidad",),
    "weight": ("peso",),
    "rule": ("regla",),
    "condition": ("condición",),
    "logic": ("lógica",),
    "flow": ("flujo",),
    "step": ("paso",),
    "trigger": ("disparador", "activar"),
    "webhook": ("webhook",),
    "endpoint": ("endpoint",),
    "route": ("ruta",),
    "path": ("ruta",),
    "middleware": ("middleware",),
    "guard": ("guardia", "protección"),
    "error": ("error",),
    "status": ("estado",),
    "state": ("estado",),
    "pending": ("pendiente",),
    "active": ("activo",),
    "inactive": ("inactivo",),
    "draft": ("borrador",),
    "enabled": ("habilitado",),
    "disabled": ("deshabilitado",),
    "config": ("configuración",),
    "setting": ("ajuste", "configuración"),
    "log": ("registro", "bitácora"),
    "audit": ("auditoría",),
    "history": ("historial",),
    "version": ("versión",),
    "migration": ("migración",),
    "database": ("base de datos",),
    "table": ("tabla",),
    "column": ("columna",),
    "row": ("fila",),
    "query": ("consulta", "consultar"),
    "index": ("índice",),
    "cache": ("caché",),
    "queue": ("cola",),
    "job": ("trabajo", "tarea"),
    "task": ("tarea",),
    "template": ("plantilla",),
    "theme": ("tema",),
}

STOP_EN = {
    "app", "http", "https", "www", "controller", "controllers", "request",
    "requests", "service", "services", "model", "models", "repository",
    "interface", "trait", "resource", "resources", "collection", "nova",
    "api", "v1", "src", "database", "migration", "migrations", "test",
    "tests", "spec", "index", "show", "edit", "new", "main", "core",
}

# Only the code itself decides which language the project uses. Summaries are
# written in the user's language and would falsely claim that an English
# codebase also has Spanish identifiers (e.g. ``controlador``), which then
# pollutes English route queries.
CODE_TYPES = {
    "code", "contract", "dependencies", "db_impact", "flow", "error_path",
    "cross_call", "health",
}


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def _words(text: str) -> set[str]:
    """Identifier-aware tokens: camelCase, snake_case and plain text."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    spaced = re.sub(r"[^A-Za-z0-9]+", " ", spaced)
    return {word.lower() for word in spaced.split() if len(word) >= 3}


def _stems(text: str) -> set[str]:
    return {word for word in _words(text) if word not in STOP_EN}


def _es_variants(term: str) -> set[str]:
    """Exact term plus plural and common verb conjugations (conservative)."""
    out = {term}
    low = term.lower()
    if " " in low:
        return out
    if low.endswith(("a", "e", "o")):
        out.add(low + "s")
    elif low.endswith(("z",)):
        out.add(low[:-1] + "ces")
    elif low.endswith(("l", "n", "r", "d", "s", "x")):
        out.add(low + "es")
    if low.endswith("ar"):
        stem = low[:-2]
        out.update({stem + "a", stem + "an", stem + "ando", stem + "ado"})
    elif low.endswith(("er", "ir")):
        stem = low[:-2]
        out.update({stem + "e", stem + "en", stem + "iendo", stem + "ido"})
    return out


def _en_variants(term: str) -> set[str]:
    out = {term}
    low = term.lower()
    if " " in low:
        return out
    if low.endswith(("s", "x", "z", "ch", "sh")):
        out.add(low + "es")
    elif low.endswith("y") and len(low) > 1 and low[-2] not in "aeiou":
        out.add(low[:-1] + "ies")
    else:
        out.add(low + "s")
    if low.endswith("e"):
        out.update({low + "d", low + "ing"})
    else:
        out.update({low + "ed", low + "ing"})
    return out


def build(rows: list[dict]) -> dict[str, str]:
    """Spanish question term -> English code term.

    The code is English by contract, so only this direction is emitted. Building
    English -> Spanish too used to add ``controlador``/``manejar`` to English
    route queries and dropped the 50-route held-out from 48/50 to 39/50.
    """
    typed = [row for row in rows if row.get("type")]
    if typed:
        rows = [row for row in typed if row.get("type") in CODE_TYPES]
    corpus = "\n".join((row.get("path") or "") + "\n" + (row.get("text") or "") for row in rows)
    tokens = _words(corpus)
    out: dict[str, str] = {}
    for english, spanish_terms in PAIRS.items():
        if not (_en_variants(english) & tokens):
            continue
        for spanish in spanish_terms:
            for variant in _es_variants(spanish):
                out.setdefault(variant, english)
            out.setdefault(_norm(spanish), english)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--table", default="code_index")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    import lancedb

    table = lancedb.connect(args.db).open_table(args.table)
    rows = table.search().where(
        f"project = '{args.project.replace(chr(39), chr(39) * 2)}'"
    ).select(["path", "text", "type"]).limit(None).to_list()
    glossary = build(rows)
    out = args.out or Path(os.getenv("NOVUS_HOME") or "~/.novus-rag").expanduser() / "glossary" / f"{args.project}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(glossary, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"{len(glossary)} bilingual terms -> {out}")


if __name__ == "__main__":
    main()
