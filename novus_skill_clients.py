"""Resolución e informe del estado de la skill ``novus-rag`` por cliente.

Módulo stdlib puro: no escanea perfiles, no lee secretos, no infiere rutas por
el directorio de trabajo. Solo consulta las rutas exactas declaradas para cada
cliente compatible y degrada siempre al respaldo ``novus_rag_contract()`` sin
lanzar excepciones, para que el MCP nunca se aborte por esta parte.

Clientes compatibles verificados (``home`` es la base absoluta del cliente):

- ``codex``    -> ``<home>/.agents/skills/novus-rag``
- ``claude``   -> ``<home>/.claude/skills/novus-rag``
- ``opencode`` -> ``<home>/.config/opencode/skills/novus-rag`` (o
  ``<home>/skills/novus-rag`` si ``home`` ya es el directorio de configuración
  de OpenCode), descubriendo además las rutas de ``codex`` y ``claude``.
"""
from __future__ import annotations

import os
from pathlib import Path

SKILL_NAME = "novus-rag"
KNOWN_CLIENTS = ("codex", "claude", "opencode")
SKILL_CHANNEL = "skill"
CONTRACT_CHANNEL = "novus_rag_contract"
OUTDATED_STATUS = "outdated"
SKILL_STATUSES = ("installed", "unchanged", "custom")
PRESENT_STATUSES = SKILL_STATUSES + (OUTDATED_STATUS,)
OVERRIDE_KEY = "NOVUS_SKILL_PATH"
GLOB_CHARS = "*?["


def _result(client, status, path, version, reason, channel):
    return {
        "client": client,
        "status": status,
        "path": path,
        "version": version,
        "reason": reason,
        "channel": channel,
        "activation_verified": False,
    }


def _fallback(client, reason):
    return _result(client, "unavailable", None, None, reason, CONTRACT_CHANNEL)


def _opencode_primary(home):
    if home.name == "opencode" and home.parent.name == ".config":
        return home / "skills" / SKILL_NAME
    return home / ".config" / "opencode" / "skills" / SKILL_NAME


def _user_root(home):
    if home.name == "opencode" and home.parent.name == ".config":
        return home.parents[1]
    return home


def _candidates(client, home):
    """Rutas exactas del cliente; nunca un escaneo de directorios."""
    if client == "codex":
        return [home / ".agents" / "skills" / SKILL_NAME]
    if client == "claude":
        return [home / ".claude" / "skills" / SKILL_NAME]
    root = _user_root(home)
    ordered = (
        _opencode_primary(home),
        root / ".agents" / "skills" / SKILL_NAME,
        root / ".claude" / "skills" / SKILL_NAME,
    )
    seen = set()
    out = []
    for cand in ordered:
        if cand not in seen:
            seen.add(cand)
            out.append(cand)
    return out


def _resolve_override(env, client):
    """Devuelve ``(ruta, error)``. Un override ambiguo es error, no destino."""
    if env is None:
        return None, None
    if not hasattr(env, "get"):
        return None, "override de ruta ambiguo (env inválido)"
    generic = env.get(OVERRIDE_KEY)
    specific = env.get(OVERRIDE_KEY + "_" + client.upper())
    values = [v for v in (generic, specific) if isinstance(v, str) and v]
    if not values:
        return None, None
    if len(set(values)) > 1:
        return None, "override de ruta ambiguo (valores en conflicto)"
    value = values[0]
    if any(ch in value for ch in GLOB_CHARS):
        return None, "override de ruta ambiguo (comodines)"
    path = Path(value)
    if not path.is_absolute():
        return None, "override de ruta ambiguo (ruta relativa)"
    return path, None


def _writable_ancestor(path):
    current = path.parent
    while True:
        if current.exists():
            return current
        if current.parent == current:
            return None
        current = current.parent


def skill_status(client, home, source, *, enabled, install, inspect_fn,
                 install_fn, env=None):
    """Estado de la skill para un cliente compatible.

    Instala solo si ``install`` y ``enabled`` son verdaderos, el destino está
    ausente de forma inequívoca y el cliente es explícito y conocido. Respeta
    personalizaciones y copias existentes: nunca sobrescribe. Siempre devuelve
    un dict con ``activation_verified=False`` (la activación en el cliente no
    es comprobable) y jamás lanza: cualquier fallo termina en el respaldo
    ``novus_rag_contract`` sin escritura.
    """
    try:
        return _skill_status(client, home, source, enabled=enabled,
                             install=install, inspect_fn=inspect_fn,
                             install_fn=install_fn, env=env)
    except Exception as exc:  # noqa: BLE001 — el informe nunca aborta el MCP
        return _fallback(str(client), "error inesperado: " + str(exc))


def _skill_status(client, home, source, *, enabled, install, inspect_fn,
                  install_fn, env):
    if client not in KNOWN_CLIENTS:
        return _fallback(client, "cliente desconocido")
    try:
        home_path = Path(home)
    except TypeError:
        return _fallback(client, "home inválido")
    if not home_path.is_absolute():
        return _fallback(client, "home inválido (ruta relativa)")
    if home_path.exists() and not home_path.is_dir():
        return _fallback(client, "home inválido (no es un directorio)")

    override, override_error = _resolve_override(env, client)
    if override_error:
        return _fallback(client, override_error)
    candidates = [override] if override else _candidates(client, home_path)

    inspections = []
    for cand in candidates:
        try:
            info = inspect_fn(str(cand), source) or {}
        except Exception as exc:  # noqa: BLE001 — sin aborte ante fallo ajeno
            return _fallback(client, "inspección fallida: " + str(exc))
        inspections.append((cand, info))

    present = [(c, i) for c, i in inspections
               if i.get("status") in PRESENT_STATUSES]
    if present and not enabled:
        if len(present) == 1:
            cand, info = present[0]
            reason = ("skill desactivada (--no-skill); copia existente "
                      "conservada sin borrarla ni modificarla")
            if info.get("status") == OUTDATED_STATUS and info.get("reason"):
                reason = str(info.get("reason")) + "; " + reason
            return _result(
                client, info.get("status"), info.get("path") or str(cand),
                info.get("version"), reason, CONTRACT_CHANNEL,
            )
        return _result(
            client, "custom", None, None,
            "skill desactivada (--no-skill); varias copias encontradas; "
            "sin escritura ni borrado",
            CONTRACT_CHANNEL,
        )
    if len(present) > 1:
        statuses = [i.get("status") for _, i in present]
        versions = [i.get("version") for _, i in present]
        if (all(s in ("installed", "unchanged") for s in statuses)
                and versions[0] is not None
                and all(v == versions[0] for v in versions)):
            cand, info = present[0]
            return _result(
                client, info.get("status"), info.get("path") or str(cand),
                info.get("version"),
                "copia compatible reutilizada; sin escritura",
                SKILL_CHANNEL,
            )
        if OUTDATED_STATUS in statuses and all(
                s in (OUTDATED_STATUS, "installed", "unchanged") for s in statuses):
            # Official copies nobody edited: say which one is old, not that it was customized.
            cand, info = next((c, i) for c, i in present if i.get("status") == OUTDATED_STATUS)
            return _result(
                client, OUTDATED_STATUS, info.get("path") or str(cand), info.get("version"),
                info.get("reason") or "varias copias oficiales; alguna obsoleta; sin escritura",
                CONTRACT_CHANNEL,
            )
        return _result(
            client, "custom", None, None,
            "varias copias compatibles encontradas; sin escritura",
            CONTRACT_CHANNEL,
        )
    if len(present) == 1:
        cand, info = present[0]
        status = info.get("status")
        reason = info.get("reason") or "ya presente"
        if status == OUTDATED_STATUS:
            reason = info.get("reason") or (
                "copia oficial obsoleta; actualización disponible; conserva "
                "la copia y exporta la nueva a un directorio nuevo con "
                "`novus-rag skill install --to <directorio-nuevo>`"
            )
            return _result(
                client, status, info.get("path") or str(cand),
                info.get("version"), reason, CONTRACT_CHANNEL,
            )
        return _result(
            client, status, info.get("path") or str(cand),
            info.get("version"), reason, SKILL_CHANNEL,
        )

    for cand, info in inspections:
        if info.get("status") == "unavailable":
            return _result(client, "unavailable", None, None,
                           info.get("reason") or "inspección no disponible",
                           CONTRACT_CHANNEL)

    dest = candidates[0]
    if not enabled:
        return _result(client, "missing", str(dest), None,
                       "instalación desactivada", CONTRACT_CHANNEL)
    if not install:
        return _result(client, "missing", str(dest), None,
                       "instalación no solicitada", CONTRACT_CHANNEL)

    ancestor = _writable_ancestor(dest)
    if ancestor is None or not os.access(str(ancestor), os.W_OK):
        return _result(client, "missing", str(dest), None,
                       "sin permiso de escritura", CONTRACT_CHANNEL)

    try:
        info = install_fn(str(dest), source) or {}
    except OSError as exc:
        return _result(client, "missing", str(dest), None,
                       "sin permiso de escritura: " + str(exc),
                       CONTRACT_CHANNEL)
    except Exception as exc:  # noqa: BLE001 — sin aborte ante fallo ajeno
        return _result(client, "unavailable", str(dest), None,
                       "instalación fallida: " + str(exc), CONTRACT_CHANNEL)

    status = info.get("status") or "missing"
    channel = SKILL_CHANNEL if status in SKILL_STATUSES else CONTRACT_CHANNEL
    return _result(client, status, info.get("path") or str(dest),
                   info.get("version"), info.get("reason") or "instalada",
                   channel)


_STATUS_ES = {
    "missing": "ausente",
    "installed": "instalada",
    "unchanged": "sin cambios",
    "custom": "personalizada",
    "outdated": "actualización disponible",
    "unavailable": "no disponible",
}
_STATUS_EN = {
    "missing": "missing",
    "installed": "installed",
    "unchanged": "unchanged",
    "custom": "customized",
    "outdated": "update available",
    "unavailable": "unavailable",
}


def format_skill_status(result, *, lang):
    """Resumen breve ES/EN: ruta, versión, estado, canal, respaldo.

    Declara que la activación en el cliente no es comprobable y no afirma la
    desactivación de copias externas.
    """
    english = str(lang).casefold().startswith("en")
    client = result.get("client") or "?"
    status = str(result.get("status") or "unavailable")
    path = result.get("path") or "—"
    version = result.get("version") or "—"
    channel = result.get("channel") or CONTRACT_CHANNEL
    skill_channel = channel == SKILL_CHANNEL
    reason = str(result.get("reason") or "")
    reason_fold = reason.casefold()
    no_skill = ("no-skill" in reason or "desactivada" in reason_fold
                or "disabled" in reason_fold)
    copy_kept = ("conservada" in reason_fold or "copia existente" in reason_fold
                 or (no_skill and status in PRESENT_STATUSES))

    if english:
        state = _STATUS_EN.get(status, status)
        channel_txt = SKILL_CHANNEL if skill_channel else CONTRACT_CHANNEL
        if skill_channel:
            fallback = "fallback novus_rag_contract available"
        else:
            fallback = "fallback novus_rag_contract active (skill unavailable)"
        extra = ""
        if no_skill:
            extra += " · --no-skill mode: installation disabled"
            if copy_kept:
                extra += "; existing copy kept"
            extra += "; it is not activated automatically"
        if status == "outdated":
            extra += (" · instructions: keep the current copy as a backup "
                      "and run `novus-rag skill install --to <new-path>` to "
                      "export the updated skill to a new directory path "
                      "(new path; the existing copy is not overwritten)")
        return (
            "novus-rag skill · client " + client
            + ": state=" + state
            + " · path=" + str(path)
            + " · version=" + str(version)
            + " · channel=" + channel_txt
            + " · " + fallback
            + extra
            + " · activation in the client not verifiable;"
            + " deactivation of external copies not guaranteed."
        )

    state = _STATUS_ES.get(status, status)
    channel_txt = SKILL_CHANNEL if skill_channel else CONTRACT_CHANNEL
    if skill_channel:
        fallback = "respaldo novus_rag_contract disponible"
    else:
        fallback = "respaldo novus_rag_contract activo (skill no disponible)"
    extra = ""
    if no_skill:
        extra += " · modo --no-skill: instalación desactivada"
        if copy_kept:
            extra += "; copia existente conservada"
        extra += "; no se activa automáticamente"
    if status == "outdated":
        extra += (" · instrucciones: conserva la copia actual como respaldo "
                  "y ejecuta `novus-rag skill install --to <ruta-nueva>` para "
                  "exportar la skill actualizada a una nueva ruta o directorio "
                  "nuevo (la copia existente no se sobrescribe)")
    return (
        "skill novus-rag · cliente " + client
        + ": estado=" + state
        + " · ruta=" + str(path)
        + " · versión=" + str(version)
        + " · canal=" + channel_txt
        + " · " + fallback
        + extra
        + " · activación en el cliente no comprobable;"
        + " no se garantiza la desactivación de copias externas."
    )
