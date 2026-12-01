"""Project memory: what the USER decided, kept in Engram.

NOVUS RAG is the brain (what the code is); Engram is the memory (what was
decided, what was done, what is pending, which project is the front of which
back). The code cannot tell that a phase was postponed until a date, that a
Spanish project is migrating to English, or that `shop-web` is the front of
`shop-api`: only the user can, and once said it must hold in every new chat.

Writes go through the `engram` CLI (`save --topic`, which updates the same
entry instead of piling up copies). Reads go to Engram's SQLite in read-only
mode. Without Engram everything here returns empty and the RAG works as before.

Each entry is one observation whose topic key is `novus/<project>/<kind>/<slug>`
and whose content is `KEY: value` lines plus free text:

    task        STATUS: pending | in_progress | done | postponed | cancelled
                PLAN: <plan or phase>     UNTIL: 2026-12-01     WHY: <reason>
    decision    free text (what and why), optional UNTIL
    convention  RULE: lang=en | order=first | case=camelCase | verb.delete=remove
                | table_lang=es | col_case=snake_case | ...   (wins over the measured pattern)
    relation    ROLE: back | front | gateway | worker | ...   WITH: <other project>
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import unicodedata

KINDS = ("task", "decision", "convention", "relation")
STATUSES = ("pending", "in_progress", "done", "postponed", "cancelled", "blocked")
_TITULO_ESTADO = "📌 Estado al último push"
_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _db_path() -> str:
    return os.environ.get("NOVUS_ENGRAM_DB") or os.path.expanduser("~/.engram/engram.db")


def available() -> bool:
    return bool(shutil.which("engram")) and os.path.exists(_db_path())


def slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80] or "item"


def _project(p: str) -> str:
    return (p or "").strip().lower()


class Contradiccion(ValueError):
    """What is being saved contradicts or duplicates the memory: the user must choose."""


def _rules_of(e: dict) -> dict[str, str]:
    out = {}
    for par in re.split(r"[;,]\s*", e.get("rule", "")):
        if "=" in par:
            k, v = par.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def conflicts(project: str, kind: str, title: str, rule: str = "") -> list[str]:
    """Why saving this would leave the memory saying two things ('' list = fine)."""
    yo = slug(title)
    otras = [e for e in read(project) if e["kind"] == kind and e["topic"].rsplit("/", 1)[-1] != yo]
    out = []
    if kind == "convention" and rule:
        nuevas = _rules_of({"rule": rule})
        for e in otras:
            for k, v in _rules_of(e).items():
                if k in nuevas and nuevas[k] != v:
                    out.append(f"`{k}={nuevas[k]}` contradice `{k}={v}` de «{e['title']}» ({e['updated'][:10]})")
    q = _tokens(title)
    for e in otras:
        t = _tokens(e["title"])
        if q and t and len(q & t) / max(len(q), len(t)) >= 0.8:
            out.append(f"ya existe una entrada casi igual: «{e['title']}» ({e.get('status') or kind}); "
                       "usa ese mismo título para actualizarla")
    return out


def _drop_rules(project: str, claves: set[str], salvo: str) -> None:
    """The user chose the new rule: the old entries lose those keys (or go, if nothing is left)."""
    for e in conventions(project):
        if e["topic"].rsplit("/", 1)[-1] == salvo:
            continue
        viejas = _rules_of(e)
        if not set(viejas) & claves:
            continue
        resto = {k: v for k, v in viejas.items() if k not in claves}
        if resto:
            save(project, "convention", e["title"], e.get("detail", ""), replace=True, _limpiar=False,
                    rule="; ".join(f"{k}={v}" for k, v in resto.items()))
        else:
            forget(project, "convention", e["title"])


def save(project: str, kind: str, title: str, detail: str = "", replace: bool = False,
            _limpiar: bool = True, **campos: str) -> str:
    """Create or update one entry (same project + kind + title = same entry).

    Refuses (Contradiccion) when it contradicts another entry (a convention rule with another
    value) or nearly duplicates one, unless `replace=True`: then the old rule is dropped."""
    if not replace:
        c = conflicts(project, kind, title, campos.get("rule", ""))
        if c:
            raise Contradiccion("; ".join(c))
    elif _limpiar and kind == "convention" and campos.get("rule"):
        _drop_rules(project, set(_rules_of({"rule": campos["rule"]})), slug(title))
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if not shutil.which("engram"):
        raise RuntimeError("Engram is not installed: `brew install gentleman-programming/tap/engram` "
                           "(https://github.com/Gentleman-Programming/engram).")
    status = campos.get("status")
    if status and status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    lineas = [f"{k.upper()}: {v}" for k, v in campos.items() if v]
    lineas.append(f"DATE: {time.strftime('%Y-%m-%d')}")
    contenido = "\n".join(lineas) + (f"\n\n{detail.strip()}" if detail.strip() else "")
    proj = _project(project)
    topic = f"novus/{proj}/{kind}/{slug(title)}"
    r = subprocess.run(["engram", "save", title.strip(), contenido, "--type", kind, "--project", proj,
                        "--topic", topic], capture_output=True, text=True, timeout=30, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"engram save failed: {(r.stderr or r.stdout).strip()[:300]}")
    _CACHE.pop(proj, None)
    m = re.search(r"#(\d+)", r.stdout)
    return f"#{m.group(1)}" if m else topic


def forget(project: str, kind: str, title: str) -> int:
    """Forget an entry the user no longer wants. Soft delete (`deleted_at`), the same thing
    Engram's own mem_delete does by default, so Engram's tools stop showing it too.
    Without a title match it tries the closest title of that kind. Returns how many."""
    proj = _project(project)
    topic = f"novus/{proj}/{kind}/{slug(title)}"
    if not os.path.exists(_db_path()):
        return 0  # connecting would create an empty database where Engram expects its own
    con = sqlite3.connect(_db_path(), timeout=5)
    try:
        cur = con.execute("UPDATE observations SET deleted_at = datetime('now') "
                          "WHERE project = ? AND topic_key = ? AND deleted_at IS NULL", (proj, topic))
        n = cur.rowcount
        if not n:
            q = _tokens(title)
            filas = con.execute("SELECT id, title FROM observations WHERE project = ? AND type = ? "
                                "AND topic_key LIKE ? AND deleted_at IS NULL", (proj, kind, f"novus/{proj}/%")).fetchall()
            mejor = max(filas, key=lambda f: len(q & _tokens(f[1])), default=None)
            if mejor and q and len(q & _tokens(mejor[1])) * 2 >= len(_tokens(mejor[1]) or {1}):
                n = con.execute("UPDATE observations SET deleted_at = datetime('now') WHERE id = ?",
                                (mejor[0],)).rowcount
        con.commit()
    finally:
        con.close()
    _CACHE.pop(proj, None)
    return n


def _fields(contenido: str) -> tuple[dict, str]:
    campos, resto = {}, []
    for linea in (contenido or "").splitlines():
        m = re.match(r"^([A-Z_]{2,20}):\s*(.*)$", linea)
        if m and not resto:
            campos[m.group(1).lower()] = m.group(2).strip()
        elif linea.strip() or resto:
            resto.append(linea)
    return campos, "\n".join(resto).strip()


def read(project: str) -> list[dict]:
    """All live entries of a project, newest first."""
    proj = _project(project)
    hit = _CACHE.get(proj)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    out: list[dict] = []
    if os.path.exists(_db_path()):
        try:
            con = sqlite3.connect(f"file:{_db_path()}?mode=ro", uri=True, timeout=2)
            filas = con.execute(
                "SELECT id, type, title, content, topic_key, updated_at FROM observations "
                "WHERE project = ? AND topic_key LIKE ? AND deleted_at IS NULL ORDER BY updated_at DESC",
                (proj, f"novus/{proj}/%")).fetchall()
            con.close()
        except sqlite3.Error:
            filas = []
        for oid, tipo, titulo, contenido, topic, fecha in filas:
            campos, texto = _fields(contenido)
            out.append({"id": oid, "kind": tipo, "title": titulo, "detail": texto, "updated": fecha,
                        "topic": topic, **campos})
    _CACHE[proj] = (time.time(), out)
    return out


def _tokens(texto: str) -> set[str]:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]{3,}", t)
            if w not in {"the", "and", "for", "que", "los", "las", "del", "con", "para", "una", "por", "fase",
                         "phase", "plan", "esta", "este", "eso", "tarea", "task", "implementar", "implement",
                         "hacer", "vamos", "ejecutar", "run", "add", "agregar",
                         # quantifiers say nothing about WHICH work it is ("each", "all")
                         "cada", "todas", "todos", "toda", "todo", "sus", "each", "all", "every",
                         "usa", "use", "crear", "create", "rag"}}


def related(project: str, texto: str, minimo: float = 0.34) -> list[dict]:
    """Entries whose title/plan share enough words with the task text."""
    q = _tokens(texto)
    if not q:
        return []
    res = []
    for e in read(project):
        t = _tokens(" ".join([e["title"], e.get("plan", ""), e.get("detail", "")[:300]]))
        tit = _tokens(e["title"] + " " + e.get("plan", ""))
        comun = q & t
        if tit and len(q & tit) / len(tit) >= minimo or len(comun) >= 3:
            res.append(e)
    return res


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def candidates(project: str) -> list[dict]:
    """Entries a task could clash with (for a language-independent check by the LLM)."""
    return [e for e in read(project) if e["kind"] in ("task", "decision")
            and e["title"] != _TITULO_ESTADO
            and e.get("status") not in ("done",)][:30]


def task_warning(project: str, texto: str, ids_extra: set | None = None) -> str:
    """What the memory says about a task before anyone works on it ('' if nothing).
    `ids_extra`: entries an LLM matched by meaning (the task may be written in another language)."""
    lineas = []
    encontradas = related(project, texto)
    vistos = {e["id"] for e in encontradas}
    por_sentido = [e for e in read(project) if e["id"] in (ids_extra or set()) and e["id"] not in vistos]
    # Postponed or cancelled stays a stop even by meaning (an agent once built a postponed task worded
    # in another language); anything else matched only by meaning is a hint, see below.
    encontradas += [e for e in por_sentido if e.get("status") in ("postponed", "cancelled")]
    por_sentido = [e for e in por_sentido if e.get("status") not in ("postponed", "cancelled")]
    # A DONE task only stops the work when its title is this task ("copy a note" shared three words
    # with the detail of "print a note" and the guide asked the user to confirm).
    q = _tokens(texto)

    def _same_title(e: dict) -> bool:
        tit = _tokens(e["title"])
        return bool(tit) and len(q & tit) / len(tit) > 0.5
    flojas = [e for e in encontradas if e["kind"] == "task" and e.get("status") == "done" and not _same_title(e)]
    encontradas = [e for e in encontradas if e not in flojas]
    por_sentido = flojas + por_sentido
    _dice_fallo = bool(re.search(r"\b(no funciona|funcionaba|falla|fallaba|falló|fallo|dejó de|deja de|"
                                 r"se rompe|roto|regresión|ya no|stopped working|no longer works|is failing|broken)\b",
                                 texto, re.IGNORECASE))
    for e in encontradas:
        if e["kind"] == "task":
            st = e.get("status", "pending")
            fecha = e.get("date") or (e.get("updated") or "")[:10]
            why = f" Motivo: {e['why']}." if e.get("why") else ""
            if st == "postponed":
                hasta = e.get("until", "")
                vencido = hasta and hasta <= _today()
                lineas.append(f"- ⛔ **`{e['title']}` está APLAZADA**" + (f" hasta el {hasta}" if hasta else "")
                              + f" (decidido el {fecha}).{why} "
                              + ("Esa fecha ya llegó: confirma con el usuario que ya se puede hacer."
                                 if vencido else "Pregunta al usuario antes de empezar: ¿seguro que se hace ya?"))
            elif st == "done" and _dice_fallo:
                # La entrada que casó puede ser el PLAN (sin commit): los commits viven en sus subtareas.
                commit = e.get("commit")
                if not commit and e.get("plan"):
                    commit = next((s.get("commit") for s in read(project)
                                   if s.get("plan") == e["plan"] and s.get("commit")
                                   and s.get("status") == "done"), "")
                if commit:
                    fich = re.sub(r",\s*", " ", e.get("files") or "")
                    linea_git = f"git log {commit[:8]}..HEAD -- {fich}" if fich else f"git log {commit[:8]}..HEAD"
                    lineas.append(f"- ⚠️ **POSIBLE REGRESIÓN**: `{e['title']}` quedó HECHA (commit `{commit[:8]}`, "
                                  f"{fecha}) y la tarea dice que falla. Investiga tú qué cambió desde entonces con "
                                  f"`{linea_git}` y explica qué lo rompió.")
                else:
                    lineas.append(f"- ✅ **`{e['title']}` ya está HECHA** ({fecha}).{why} "
                                  "Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.")
            elif st == "done":
                lineas.append(f"- ✅ **`{e['title']}` ya está HECHA** ({fecha}).{why} "
                              "Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.")
            elif st == "cancelled":
                lineas.append(f"- 🚫 **`{e['title']}` se CANCELÓ** ({fecha}).{why} Pregunta antes de retomarla.")
            else:
                lineas.append(f"- 🟡 **`{e['title']}`** está {'en curso' if st == 'in_progress' else 'pendiente'} "
                              f"(desde {fecha}).{why}")
        elif e["kind"] == "decision":
            hasta = f" (hasta {e['until']})" if e.get("until") else ""
            lineas.append(f"- 📌 Decisión: **{e['title']}**{hasta}. {e.get('detail', '')[:200]}".rstrip())
    # Matched only by an LLM, by meaning: a hint to check, never a stop (measured: "copy a note"
    # matched "print a note" and the guide told the planner to ask the user first). BUT a done task
    # with a commit over a failure report IS the regression case: the alarm goes off even on a
    # loose match — a false alarm costs one `git log`; a missed one costs a bug the user reports.
    for e in por_sentido:
        if e["kind"] == "task" and e.get("status") == "done" and e.get("commit") and _dice_fallo:
            fich = re.sub(r",\s*", " ", e.get("files") or "")
            linea_git = f"git log {e['commit'][:8]}..HEAD -- {fich}" if fich else f"git log {e['commit'][:8]}..HEAD"
            lineas.append(f"- ⚠️ **POSIBLE REGRESIÓN**: `{e['title']}` quedó HECHA (commit `{e['commit'][:8]}`) "
                          f"y la tarea dice que falla. Investiga tú qué cambió desde entonces con `{linea_git}` "
                          "y explica qué lo rompió.")
            continue
        lineas.append(f"- 🔎 Posible relación: **`{e['title']}`** "
                      f"({e.get('status', e['kind'])}). Compruébalo con el código antes de preguntar al usuario.")
    if not lineas:
        return ""
    return ("## 🧠 Memoria del proyecto (Engram: lo que decidió el usuario)\n\n" + "\n".join(lineas)
            + "\n\n_Lo decidido por el usuario manda sobre lo que se deduce del código._\n")


def conventions(project: str) -> list[dict]:
    return [e for e in read(project) if e["kind"] == "convention"]


def user_rules(project: str) -> dict[str, str]:
    """`RULE: key=value` of the user's conventions (newest wins)."""
    out: dict[str, str] = {}
    for e in reversed(conventions(project)):
        for par in re.split(r"[;,]\s*", e.get("rule", "")):
            if "=" in par:
                k, v = par.split("=", 1)
                out[k.strip().lower()] = v.strip()
    return out


def relaciones(project: str) -> list[dict]:
    return [e for e in read(project) if e["kind"] == "relation"]


def estado(project: str, texto: str | None = None) -> str:
    """Where we left it: the live state first, then tasks by status, decisions, conventions and
    relations. The done history is capped: the agent of a new session needs the present, not the
    archive (the full history stays in Engram and any query matching it brings it back)."""
    es = related(project, texto) if texto else read(project)
    if not es:
        return (f"_Sin memoria para `{project}`"
                + (f" sobre «{texto}»" if texto else "")
                + ". Lo que el usuario decida (tareas, aplazamientos, conventions, relaciones entre "
                  "proyectos) se guarda con `remember`._\n")
    estado_push = next((e for e in es if e["title"] == _TITULO_ESTADO), None)
    es = [e for e in es if e["title"] != _TITULO_ESTADO]
    tareas = [e for e in es if e["kind"] == "task"]
    out = [f"# 🧠 Memoria de `{project}`" + (f" — «{texto}»" if texto else "") + "\n"]
    if estado_push:
        out.append(f"## 📡 {estado_push['title']} — el proyecto tal como quedó\n")
        out.append((estado_push.get("detail") or "").strip() + "\n")
    orden = [("in_progress", "🔵 En curso"), ("pending", "🟡 Pendiente"), ("postponed", "⛔ Aplazado"),
             ("done", "✅ Hecho"), ("cancelled", "🚫 Cancelado")]
    if tareas:
        out.append("## Tareas\n")
        for st, rot in orden:
            grupo = [t for t in tareas if t.get("status", "pending") == st]
            if not grupo:
                continue
            if st == "done" and not texto:
                grupo = sorted(grupo, key=lambda e: e.get("updated") or "", reverse=True)[:5]
                out.append(f"**{rot}** _(las 5 últimas)_")
            else:
                out.append(f"**{rot}**")
            for t in grupo:
                extra = [x for x in (f"plan: {t['plan']}" if t.get("plan") else "",
                                     f"hasta {t['until']}" if t.get("until") else "",
                                     t.get("why", ""),
                                     f"commit {t['commit']}" if t.get("commit") else "",
                                     f"ficheros: {t['files']}" if t.get("files") else "") if x]
                out.append(f"- {t['title']} ({t.get('date') or t['updated'][:10]})"
                           + (f" — {'; '.join(extra)}" if extra else ""))
            out.append("")
    for kind, rot in (("decision", "## 📌 Decisiones"), ("convention", "## ✍️ Convenciones del usuario (mandan)"),
                      ("relation", "## 🔗 Relaciones entre proyectos")):
        grupo = [e for e in es if e["kind"] == kind]
        if grupo:
            out.append(rot + "\n")
            for e in grupo:
                extra = [x for x in (e.get("rule", ""), e.get("role", ""),
                                     f"ficheros: {e['files']}" if e.get("files") else "",
                                     f"con {e['with']}" if e.get("with") else "",
                                     f"hasta {e['until']}" if e.get("until") else "") if x]
                out.append(f"- **{e['title']}**" + (f" ({'; '.join(extra)})" if extra else "")
                           + (f": {e['detail'][:240]}" if e.get("detail") else ""))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def close_on_merge(project: str, rango: str = "ORIG_HEAD..HEAD", cwd: str | None = None) -> list[str]:
    """After a merge: tasks IN PROGRESS whose title the merged commits clearly describe are
    marked done, with the commit. Conservative on purpose: a wrong 'done' is worse than none."""
    r = subprocess.run(["git", "log", "--format=%h%x09%s%n%b", rango], cwd=cwd,
                       capture_output=True, text=True, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return []
    texto = r.stdout
    sha = texto.split("\t", 1)[0].strip()
    palabras = _tokens(texto)
    cerradas = []
    for e in read(project):
        if e["kind"] != "task" or e.get("status") != "in_progress":
            continue
        tit = _tokens(e["title"])
        if len(tit) >= 2 and len(tit & palabras) / len(tit) >= 0.75:
            campos = {k: e[k] for k in ("plan", "why") if e.get(k)}
            save(project, "task", e["title"], e.get("detail", ""), replace=True, status="done",
                    commit=sha, **campos)
            cerradas.append(e["title"])
    return cerradas


def _home(patron: str, path: str) -> bool:
    import fnmatch
    patron, path = patron.strip().lstrip("./"), path.strip().lstrip("./")
    if not patron:
        return False
    if any(c in patron for c in "*?["):
        return fnmatch.fnmatch(path, patron) or fnmatch.fnmatch(path, patron.rstrip("/") + "/*")
    return path == patron or path.startswith(patron.rstrip("/") + "/")


def from_files(project: str, paths: list[str]) -> list[tuple[dict, list[str]]]:
    """Decisions, conventions and open tasks linked (FILES:) to any of these paths."""
    out = []
    for e in read(project):
        if e["kind"] == "task" and e.get("status") in ("done", "cancelled"):
            continue
        pats = [x for x in re.split(r"[,\s]+", e.get("files", "")) if x]
        tocados = [p for p in paths if any(_home(pt, p) for pt in pats)]
        if tocados:
            out.append((e, tocados))
    return out


def files_warning(project: str, paths: list[str]) -> list[str]:
    lineas = []
    for e, tocados in from_files(project, paths):
        if e["title"] == _TITULO_ESTADO:
            continue
        rot = {"decision": "📌 Decisión", "convention": "✍️ Convención del usuario",
               "task": "🟡 Tarea abierta", "relation": "🔗 Relación"}[e["kind"]]
        if e["kind"] == "task" and e.get("status") == "postponed":
            rot = "⛔ Tarea aplazada"
        extra = f" (hasta {e['until']})" if e.get("until") else ""
        lineas.append(f"- {rot} sobre {', '.join(f'`{t}`' for t in tocados[:3])}: **{e['title']}**{extra}"
                      + (f" — {e['detail'][:160]}" if e.get("detail") else ""))
    return lineas


# ── El estado que deja un push: la memoria refleja lo SUBIDO, no las sesiones ──────────────
# La escribe el hook global pre-push. El push es el único momento de verdad: lo que está en el
# repositorio ES el estado del proyecto. Un plan ejecutado y luego revertido sin push no toca la
# memoria; un push siempre la actualiza. Así el agente de la sesión siguiente abre con el estado
# real, y si algo que la memoria dice que quedó listo falla, él solo detecta la regresión.

_PUSH_REF = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$")


def _indexed_branches(proyecto: str) -> set[str]:
    """Las ramas del proyecto que el índice describe (las claves `proyecto::rama` del hash file)."""
    try:
        import novus_config as _cfg
        with open(_cfg.hashes_path(), encoding="utf-8") as fh:
            datos = json.load(fh)
    except (OSError, ValueError):
        return set()
    prefijo = f"{proyecto}::"
    return {k[len(prefijo):] for k in datos if isinstance(k, str) and k.startswith(prefijo)}


def state_on_push(refs: str, raiz: str, proyecto: str | None = None) -> str:
    """La entrada rodante «📌 Estado al último push»: la llama el hook global `pre-push` con las
    líneas de refs que git pasa por stdin. Devuelve el detalle guardado ('' si nada que save)."""
    proyecto = proyecto or os.path.basename(os.path.abspath(raiz))
    ramas: list[tuple[str, list[tuple[str, str]]]] = []
    for linea in refs.splitlines():
        m = _PUSH_REF.match(linea.strip())
        if not m:
            continue
        sha_local, ref, sha_base = m.group(2), m.group(3), m.group(4)
        if sha_local.startswith("0000") or not ref.startswith("refs/heads/"):
            continue                       # borrado de rama o tags: no cambia el estado del código
        rama = ref[len("refs/heads/"):]
        log = subprocess.run(["git", "-C", raiz, "log", "--format=%h %s", f"{sha_base}..{sha_local}"],
                             capture_output=True, text=True, timeout=15, check=False).stdout or ""
        temas = [(l.split(" ", 1)[0], l.split(" ", 1)[1]) for l in log.splitlines() if l.strip()]
        if temas:
            ramas.append((rama, temas))
    if not ramas:
        return ""
    indexadas = _indexed_branches(proyecto)
    partes = []
    for rama, temas in ramas:
        papel = "realidad compartida" if rama in indexadas else "futuro aparcado en rama"
        partes.append(f"- `{rama}` ({papel}): " + "; ".join(t for _h, t in temas[:6])
                      + ("…" if len(temas) > 6 else ""))
    abiertas = [e for e in read(project=proyecto)
                if e["kind"] == "task" and e["title"] != _TITULO_ESTADO
                and e.get("status") in ("pending", "in_progress", "postponed", "blocked")]
    if abiertas:
        partes.append("PENDIENTE: " + "; ".join(e["title"] for e in abiertas[:6])
                      + ("…" if len(abiertas) > 6 else ""))
    detalle = "\n".join(partes)
    try:
        save(proyecto, "task", _TITULO_ESTADO, detalle, replace=True)
    except Exception:                       # noqa: BLE001 — la memoria NUNCA bloquea un push
        return detalle
    return detalle

# Backwards-compatible aliases (deprecated Spanish names).
disponible = available
guardar = save
olvidar = forget
leer = read
candidatas = candidates
aviso_tarea = task_warning
convenciones = conventions
reglas_usuario = user_rules
cerrar_por_merge = close_on_merge
aviso_ficheros = files_warning
estado_por_push = state_on_push
_proyecto = _project
_campos = _fields

# Backwards-compatible aliases (deprecated Spanish names).
_reglas_de = _rules_of
conflictos = conflicts
relacionadas = related
_hoy = _today
_casa = _home
de_ficheros = from_files
_ramas_indexadas = _indexed_branches
