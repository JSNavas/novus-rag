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

import novus_config as cfg

KINDS = ("task", "decision", "convention", "relation")
STATUSES = ("pending", "in_progress", "done", "postponed", "cancelled", "blocked")
_STATE_TITLE = "📌 Estado al último push"
_TASK_DETAIL_MAX = 800
_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _enabled() -> bool:
    """Central opt-in barrier: nothing touches Engram unless [memory] enabled = true."""
    return cfg.memory_enabled() is True


def _db_path() -> str:
    override = os.environ.get("NOVUS_ENGRAM_DB")
    if override:
        return cfg.expand_data_path(override)
    return os.path.join(cfg.expand_data_path(os.environ.get("ENGRAM_DATA_DIR", "~/.engram")),
                        "engram.db")


def _run_engram(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    """The ONLY place that executes the Engram binary. Guarded by the opt-in barrier."""
    if not _enabled():
        raise RuntimeError("Engram memory is disabled ([memory] enabled = true to enable).")
    if not shutil.which("engram"):
        raise RuntimeError("Engram is not installed: `brew install gentleman-programming/tap/engram` "
                           "(https://github.com/Gentleman-Programming/engram).")
    return subprocess.run(["engram", *args], capture_output=True, text=True, timeout=timeout,
                          check=False, env={**os.environ, "ENGRAM_DATA_DIR": os.path.dirname(_db_path())})


def available() -> bool:
    if not _enabled():
        return False
    return bool(shutil.which("engram"))


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80] or "item"


def _project(p: str) -> str:
    return (p or "").strip().lower()


class Contradiccion(ValueError):
    """What is being saved contradicts or duplicates the memory: the user must choose.

    NOTE: the class name is kept in Spanish because orchestrator.py and the tests catch it.
    """


def _rules_of(e: dict) -> dict[str, str]:
    out = {}
    for par in re.split(r"[;,]\s*", e.get("rule", "")):
        if "=" in par:
            k, v = par.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def conflicts(project: str, kind: str, title: str, rule: str = "") -> list[str]:
    """Why saving this would leave the memory saying two things ('' list = fine)."""
    if not _enabled():
        return []
    own_slug = slug(title)
    others = [e for e in read(project) if e["kind"] == kind and e["topic"].rsplit("/", 1)[-1] != own_slug]
    out = []
    if kind == "convention" and rule:
        new_rules = _rules_of({"rule": rule})
        for e in others:
            for k, v in _rules_of(e).items():
                if k in new_rules and new_rules[k] != v:
                    out.append(f"`{k}={new_rules[k]}` contradice `{k}={v}` de «{e['title']}» ({e['updated'][:10]})")
    q = _tokens(title)
    for e in others:
        t = _tokens(e["title"])
        if q and t and len(q & t) / max(len(q), len(t)) >= 0.8:
            out.append(f"ya existe una entrada casi igual: «{e['title']}» ({e.get('status') or kind}); "
                       "usa ese mismo título para actualizarla")
    return out


def _drop_rules(project: str, keys: set[str], except_slug: str) -> None:
    """The user chose the new rule: the old entries lose those keys (or go, if nothing is left)."""
    for e in conventions(project):
        if e["topic"].rsplit("/", 1)[-1] == except_slug:
            continue
        old_rules = _rules_of(e)
        if not set(old_rules) & keys:
            continue
        rest = {k: v for k, v in old_rules.items() if k not in keys}
        if rest:
            save(project, "convention", e["title"], e.get("detail", ""), replace=True, _limpiar=False,
                    rule="; ".join(f"{k}={v}" for k, v in rest.items()))
        else:
            forget(project, "convention", e["title"])


def save(project: str, kind: str, title: str, detail: str = "", replace: bool = False,
            _limpiar: bool = True, **campos: str) -> str:
    """Create or update one entry (same project + kind + title = same entry).

    Refuses (Contradiccion) when it contradicts another entry (a convention rule with another
    value) or nearly duplicates one, unless `replace=True`: then the old rule is dropped."""
    if not _enabled():
        raise RuntimeError("Engram memory is disabled ([memory] enabled = true to enable).")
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
    lines = [f"{k.upper()}: {v}" for k, v in campos.items() if v]
    lines.append(f"DATE: {time.strftime('%Y-%m-%d')}")
    content = "\n".join(lines) + (f"\n\n{detail.strip()}" if detail.strip() else "")
    proj = _project(project)
    topic = f"novus/{proj}/{kind}/{slug(title)}"
    r = _run_engram(["save", title.strip(), content, "--type", kind, "--project", proj,
                     "--topic", topic])
    if r.returncode != 0:
        raise RuntimeError(f"engram save failed: {(r.stderr or r.stdout).strip()[:300]}")
    _CACHE.pop(proj, None)
    m = re.search(r"#(\d+)", r.stdout)
    return f"#{m.group(1)}" if m else topic


def forget(project: str, kind: str, title: str) -> int:
    """Forget an entry the user no longer wants. Soft delete (`deleted_at`), the same thing
    Engram's own mem_delete does by default, so Engram's tools stop showing it too.
    Without a title match it tries the closest title of that kind. Returns how many."""
    if not _enabled():
        return 0
    proj = _project(project)
    topic = f"novus/{proj}/{kind}/{slug(title)}"
    if not os.path.exists(_db_path()):
        return 0  # connecting would create an empty database where Engram expects its own
    conn = sqlite3.connect(_db_path(), timeout=5)
    try:
        cur = conn.execute("UPDATE observations SET deleted_at = datetime('now') "
                          "WHERE project = ? AND topic_key = ? AND deleted_at IS NULL", (proj, topic))
        n = cur.rowcount
        if not n:
            q = _tokens(title)
            rows = conn.execute("SELECT id, title FROM observations WHERE project = ? AND type = ? "
                                "AND topic_key LIKE ? AND deleted_at IS NULL", (proj, kind, f"novus/{proj}/%")).fetchall()
            best = max(rows, key=lambda f: len(q & _tokens(f[1])), default=None)
            if best and q and len(q & _tokens(best[1])) * 2 >= len(_tokens(best[1]) or {1}):
                n = conn.execute("UPDATE observations SET deleted_at = datetime('now') WHERE id = ?",
                                (best[0],)).rowcount
        conn.commit()
    finally:
        conn.close()
    _CACHE.pop(proj, None)
    return n


def _fields(content: str) -> tuple[dict, str]:
    campos, rest = {}, []
    for line in (content or "").splitlines():
        m = re.match(r"^([A-Z_]{2,20}):\s*(.*)$", line)
        if m and not rest:
            campos[m.group(1).lower()] = m.group(2).strip()
        elif line.strip() or rest:
            rest.append(line)
    return campos, "\n".join(rest).strip()


def _read_db(project: str) -> list[dict]:
    """Fresh read of the SQLite memory for *project* (never uses the 30s cache)."""
    proj = _project(project)
    out: list[dict] = []
    if not _enabled():
        return out
    if os.path.exists(_db_path()):
        try:
            conn = sqlite3.connect(f"file:{_db_path()}?mode=ro", uri=True, timeout=2)
            rows = conn.execute(
                "SELECT id, type, title, content, topic_key, updated_at FROM observations "
                "WHERE project = ? AND topic_key LIKE ? AND deleted_at IS NULL ORDER BY updated_at DESC",
                (proj, f"novus/{proj}/%")).fetchall()
            conn.close()
        except sqlite3.Error:
            rows = []
        for oid, kind, title, content, topic, date in rows:
            campos, text = _fields(content)
            out.append({"id": oid, "kind": kind, "title": title, "detail": text, "updated": date,
                        "topic": topic, **campos})
    return out


def read(project: str) -> list[dict]:
    """All live entries of a project, newest first."""
    if not _enabled():
        return []
    proj = _project(project)
    hit = _CACHE.get(proj)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    out = _read_db(proj)
    _CACHE[proj] = (time.time(), out)
    return out


def fingerprint(projects) -> str:
    """Deterministic content fingerprint of the live memory of *projects*.

    With memory off this returns the constant ``"disabled"`` before touching
    the Engram binary, the SQLite database or any Engram state: zero accesses.
    With memory on it returns ``"sha256:<hex>"`` over the canonical JSON of
    ``read(project)`` for every project given (sorted, de-duplicated), so a
    change in any stored entry changes the fingerprint. Never raises.
    """
    if not _enabled():
        return "disabled"
    names = sorted({
        _project(str(project))
        for project in (projects or [])
        if isinstance(project, str) and project.strip()
    })
    try:
        import hashlib

        payload = [
            {
                "project": name,
                "entries": [
                    {key: entry.get(key) for key in sorted(entry)}
                    for entry in _read_db(name)
                ],
            }
            for name in names
        ]
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001 - fingerprint must never raise
        return "unavailable"


def _tokens(text: str) -> set[str]:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]{3,}", t)
            if w not in {"the", "and", "for", "que", "los", "las", "del", "con", "para", "una", "por", "fase",
                         "phase", "plan", "esta", "este", "eso", "tarea", "task", "implementar", "implement",
                         "hacer", "vamos", "ejecutar", "run", "add", "agregar",
                         # quantifiers say nothing about WHICH work it is ("each", "all")
                         "cada", "todas", "todos", "toda", "todo", "sus", "each", "all", "every",
                         "usa", "use", "crear", "create", "rag"}}


def related(project: str, text: str, minimum: float = 0.34) -> list[dict]:
    """Entries whose title/plan share enough words with the task text."""
    if not _enabled():
        return []
    q = _tokens(text)
    if not q:
        return []
    res = []
    for e in read(project):
        t = _tokens(" ".join([e["title"], e.get("plan", ""), e.get("detail", "")[:300]]))
        title_tokens = _tokens(e["title"] + " " + e.get("plan", ""))
        common = q & t
        if title_tokens and len(q & title_tokens) / len(title_tokens) >= minimum or len(common) >= 3:
            res.append(e)
    return res


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def candidates(project: str) -> list[dict]:
    """Entries a task could clash with (for a language-independent check by the LLM)."""
    if not _enabled():
        return []
    return [e for e in read(project) if e["kind"] in ("task", "decision")
            and e["title"] != _STATE_TITLE
            and e.get("status") not in ("done",)][:30]


def task_warning(project: str, text: str, ids_extra: set | None = None) -> str:
    """What the memory says about a task before anyone works on it ('' if nothing).
    `ids_extra`: entries an LLM matched by meaning (the task may be written in another language)."""
    if not _enabled():
        return ""
    lines = []
    found = related(project, text)
    seen = {e["id"] for e in found}
    by_meaning = [e for e in read(project) if e["id"] in (ids_extra or set()) and e["id"] not in seen]
    # Postponed or cancelled stays a stop even by meaning (an agent once built a postponed task worded
    # in another language); anything else matched only by meaning is a hint, see below.
    found += [e for e in by_meaning if e.get("status") in ("postponed", "cancelled")]
    by_meaning = [e for e in by_meaning if e.get("status") not in ("postponed", "cancelled")]
    # A DONE task only stops the work when every token of its title is in this task ("copy a note"
    # shared three words with the detail of "print a note" and the guide asked the user to confirm).
    # A partial overlap stays a weak hint in `by_meaning`, so its context is never lost.
    q = _tokens(text)

    def _same_title(e: dict) -> bool:
        title_tokens = _tokens(e["title"])
        return bool(title_tokens) and title_tokens <= q
    weak = [e for e in found if e["kind"] == "task" and e.get("status") == "done" and not _same_title(e)]
    found = [e for e in found if e not in weak]
    by_meaning = weak + by_meaning
    _says_failure = bool(re.search(r"\b(no funciona|funcionaba|falla|fallaba|falló|fallo|dejó de|deja de|"
                                 r"se rompe|roto|regresión|ya no|stopped working|no longer works|is failing|broken)\b",
                                 text, re.IGNORECASE))
    for e in found:
        if e["kind"] == "task":
            st = e.get("status", "pending")
            date = e.get("date") or (e.get("updated") or "")[:10]
            why = f" Motivo: {e['why']}." if e.get("why") else ""
            if st == "postponed":
                until = e.get("until", "")
                expired = until and until <= _today()
                lines.append(f"- ⛔ **`{e['title']}` está APLAZADA**" + (f" hasta el {until}" if until else "")
                              + f" (decidido el {date}).{why} "
                              + ("Esa fecha ya llegó: confirma con el usuario que ya se puede hacer."
                                 if expired else "Pregunta al usuario antes de empezar: ¿seguro que se hace ya?"))
            elif st == "done" and _says_failure:
                # The matched entry may be the PLAN (no commit): commits live in its subtasks.
                commit = e.get("commit")
                if not commit and e.get("plan"):
                    commit = next((s.get("commit") for s in read(project)
                                   if s.get("plan") == e["plan"] and s.get("commit")
                                   and s.get("status") == "done"), "")
                if commit:
                    file_list = re.sub(r",\s*", " ", e.get("files") or "")
                    git_line = f"git log {commit[:8]}..HEAD -- {file_list}" if file_list else f"git log {commit[:8]}..HEAD"
                    lines.append(f"- ⚠️ **POSIBLE REGRESIÓN**: `{e['title']}` quedó HECHA (commit `{commit[:8]}`, "
                                  f"{date}) y la tarea dice que falla. Investiga tú qué cambió desde entonces con "
                                  f"`{git_line}` y explica qué lo rompió.")
                else:
                    lines.append(f"- ✅ **`{e['title']}` ya está HECHA** ({date}).{why} "
                                  "Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.")
            elif st == "done":
                lines.append(f"- ✅ **`{e['title']}` ya está HECHA** ({date}).{why} "
                              "Comprueba con el usuario si se pide otra vez o es un cambio sobre lo hecho.")
            elif st == "cancelled":
                lines.append(f"- 🚫 **`{e['title']}` se CANCELÓ** ({date}).{why} Pregunta antes de retomarla.")
            else:
                lines.append(f"- 🟡 **`{e['title']}`** está {'en curso' if st == 'in_progress' else 'pendiente'} "
                              f"(desde {date}).{why}")
        elif e["kind"] == "decision":
            until = f" (hasta {e['until']})" if e.get("until") else ""
            lines.append(f"- 📌 Decisión: **{e['title']}**{until}. {e.get('detail', '')[:200]}".rstrip())
    # Matched only by an LLM, by meaning: a hint to check, never a stop (measured: "copy a note"
    # matched "print a note" and the guide told the planner to ask the user first). BUT a done task
    # with a commit over a failure report IS the regression case: the alarm goes off even on a
    # loose match — a false alarm costs one `git log`; a missed one costs a bug the user reports.
    for e in by_meaning:
        if e["kind"] == "task" and e.get("status") == "done" and e.get("commit") and _says_failure:
            file_list = re.sub(r",\s*", " ", e.get("files") or "")
            git_line = f"git log {e['commit'][:8]}..HEAD -- {file_list}" if file_list else f"git log {e['commit'][:8]}..HEAD"
            lines.append(f"- ⚠️ **POSIBLE REGRESIÓN**: `{e['title']}` quedó HECHA (commit `{e['commit'][:8]}`) "
                          f"y la tarea dice que falla. Investiga tú qué cambió desde entonces con `{git_line}` "
                          "y explica qué lo rompió.")
            continue
        lines.append(f"- 🔎 Posible relación: **`{e['title']}`** "
                      f"({e.get('status', e['kind'])}). Compruébalo con el código antes de preguntar al usuario.")
    if not lines:
        return ""
    return ("## 🧠 Memoria del proyecto (Engram: lo que decidió el usuario)\n\n" + "\n".join(lines)
            + "\n\n_Lo decidido por el usuario manda sobre lo que se deduce del código._\n")


def conventions(project: str) -> list[dict]:
    if not _enabled():
        return []
    return [e for e in read(project) if e["kind"] == "convention"]


def user_rules(project: str) -> dict[str, str]:
    """`RULE: key=value` of the user's conventions (newest wins)."""
    if not _enabled():
        return {}
    out: dict[str, str] = {}
    for e in reversed(conventions(project)):
        for par in re.split(r"[;,]\s*", e.get("rule", "")):
            if "=" in par:
                k, v = par.split("=", 1)
                out[k.strip().lower()] = v.strip()
    return out


def _task_detail_line(task: dict) -> str:
    """Normalized, bounded task detail for project_memory ('' when there is none)."""
    raw = task.get("detail") or ""
    text = re.sub(r"\s+", " ", raw).strip()
    if not text:
        return ""
    if len(text) > _TASK_DETAIL_MAX:
        text = text[: _TASK_DETAIL_MAX - 1].rstrip() + "…"
    return f"  ↳ {text}"


def state(project: str, text: str | None = None) -> str:
    """Where we left it: the live state first, then tasks by status, decisions, conventions and
    relations. The done history is capped: the agent of a new session needs the present, not the
    archive (the full history stays in Engram and any query matching it brings it back)."""
    if not _enabled():
        return (f"_Memoria desactivada para `{project}` "
                "([memory] enabled = true para usar Engram)._\n")
    es = related(project, text) if text else read(project)
    if not es:
        return (f"_Sin memoria para `{project}`"
                + (f" sobre «{text}»" if text else "")
                + ". Lo que el usuario decida (tareas, aplazamientos, conventions, relaciones entre "
                  "proyectos) se guarda con `remember`._\n")
    push_state = next((e for e in es if e["title"] == _STATE_TITLE), None)
    es = [e for e in es if e["title"] != _STATE_TITLE]
    tasks = [e for e in es if e["kind"] == "task"]
    out = [f"# 🧠 Memoria de `{project}`" + (f" — «{text}»" if text else "") + "\n"]
    if push_state:
        out.append(f"## 📡 {push_state['title']} — el proyecto tal como quedó\n")
        out.append((push_state.get("detail") or "").strip() + "\n")
    order = [("in_progress", "🔵 En curso"), ("pending", "🟡 Pendiente"), ("postponed", "⛔ Aplazado"),
             ("done", "✅ Hecho"), ("cancelled", "🚫 Cancelado")]
    if tasks:
        out.append("## Tareas\n")
        for st, label in order:
            group = [t for t in tasks if t.get("status", "pending") == st]
            if not group:
                continue
            if st == "done" and not text:
                group = sorted(group, key=lambda e: e.get("updated") or "", reverse=True)[:5]
                out.append(f"**{label}** _(las 5 últimas)_")
            else:
                out.append(f"**{label}**")
            for t in group:
                extra = [x for x in (f"plan: {t['plan']}" if t.get("plan") else "",
                                     f"hasta {t['until']}" if t.get("until") else "",
                                     t.get("why", ""),
                                     f"commit {t['commit']}" if t.get("commit") else "",
                                     f"ficheros: {t['files']}" if t.get("files") else "") if x]
                out.append(f"- {t['title']} ({t.get('date') or t['updated'][:10]})"
                           + (f" — {'; '.join(extra)}" if extra else ""))
                detail_line = _task_detail_line(t)
                if detail_line:
                    out.append(detail_line)
            out.append("")
    for kind, label in (("decision", "## 📌 Decisiones"), ("convention", "## ✍️ Convenciones del usuario (mandan)"),
                      ("relation", "## 🔗 Relaciones entre proyectos")):
        group = [e for e in es if e["kind"] == kind]
        if group:
            out.append(label + "\n")
            for e in group:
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
    if not _enabled():
        return []
    r = subprocess.run(["git", "log", "--format=%h%x09%s%n%b", rango], cwd=cwd,
                       capture_output=True, text=True, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return []
    text = r.stdout
    sha = text.split("\t", 1)[0].strip()
    words = _tokens(text)
    closed = []
    for e in read(project):
        if e["kind"] != "task" or e.get("status") != "in_progress":
            continue
        title_tokens = _tokens(e["title"])
        if len(title_tokens) >= 2 and len(title_tokens & words) / len(title_tokens) >= 0.75:
            campos = {k: e[k] for k in ("plan", "why") if e.get(k)}
            save(project, "task", e["title"], e.get("detail", ""), replace=True, status="done",
                    commit=sha, **campos)
            closed.append(e["title"])
    return closed


def _home(pattern: str, path: str) -> bool:
    import fnmatch
    pattern, path = pattern.strip().lstrip("./"), path.strip().lstrip("./")
    if not pattern:
        return False
    if any(c in pattern for c in "*?["):
        return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path, pattern.rstrip("/") + "/*")
    return path == pattern or path.startswith(pattern.rstrip("/") + "/")


def from_files(project: str, paths: list[str]) -> list[tuple[dict, list[str]]]:
    """Decisions, conventions and open tasks linked (FILES:) to any of these paths."""
    if not _enabled():
        return []
    out = []
    for e in read(project):
        if e["kind"] == "task" and e.get("status") in ("done", "cancelled"):
            continue
        pats = [x for x in re.split(r"[,\s]+", e.get("files", "")) if x]
        touched = [p for p in paths if any(_home(pt, p) for pt in pats)]
        if touched:
            out.append((e, touched))
    return out


def files_warning(project: str, paths: list[str]) -> list[str]:
    if not _enabled():
        return []
    lines = []
    for e, touched in from_files(project, paths):
        if e["title"] == _STATE_TITLE:
            continue
        label = {"decision": "📌 Decisión", "convention": "✍️ Convención del usuario",
               "task": "🟡 Tarea abierta", "relation": "🔗 Relación"}[e["kind"]]
        if e["kind"] == "task" and e.get("status") == "postponed":
            label = "⛔ Tarea aplazada"
        extra = f" (hasta {e['until']})" if e.get("until") else ""
        lines.append(f"- {label} sobre {', '.join(f'`{t}`' for t in touched[:3])}: **{e['title']}**{extra}"
                      + (f" — {e['detail'][:160]}" if e.get("detail") else ""))
    return lines


# ── The state a push leaves: the memory mirrors what was PUSHED, not the sessions ──────────
# The global pre-push hook writes it. The push is the only moment of truth: what is in the
# repository IS the project's state. A plan executed and then reverted without a push does not touch
# the memory; a push always updates it. That way the next session's agent opens with the real
# state, and if something the memory says was finished fails, it detects the regression on its own.

_PUSH_REF = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$")


def _indexed_branches(project_name: str) -> set[str]:
    """The project's branches the index describes (the `proyecto::rama` keys of the hash file)."""
    try:
        import novus_config as _cfg
        with open(_cfg.hashes_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    prefix = f"{project_name}::"
    return {k[len(prefix):] for k in data if isinstance(k, str) and k.startswith(prefix)}


def state_on_push(refs: str, raiz: str, proyecto: str | None = None) -> str:
    """The rolling entry "📌 Estado al último push": called by the global `pre-push` hook with the
    ref lines git passes on stdin. Returns the saved detail ('' if nothing to save).

    NOTE: the `raiz`/`proyecto` argument names are kept because test/test_memory.py calls them.
    """
    if not _enabled():
        return ""
    proyecto = proyecto or os.path.basename(os.path.abspath(raiz))
    branches: list[tuple[str, list[tuple[str, str]]]] = []
    for line in refs.splitlines():
        m = _PUSH_REF.match(line.strip())
        if not m:
            continue
        local_sha, ref, sha_base = m.group(2), m.group(3), m.group(4)
        if not ref.startswith("refs/heads/") or set(local_sha) == {"0"}:
            continue                       # branch or tag deletion: it does not change the code state
        branch = ref[len("refs/heads/"):]
        if set(sha_base) == {"0"}:
            # First push of the branch: there is no remote base to range from, and
            # walking the whole history is unbounded. Read only the newest commits.
            log_cmd = ["git", "-C", raiz, "log", "--format=%h %s", "--max-count=6", local_sha]
        else:
            log_cmd = ["git", "-C", raiz, "log", "--format=%h %s", f"{sha_base}..{local_sha}"]
        log = subprocess.run(log_cmd, capture_output=True, text=True, timeout=15, check=False).stdout or ""
        topics = [(ln.split(" ", 1)[0], ln.split(" ", 1)[1]) for ln in log.splitlines() if ln.strip()]
        if topics:
            branches.append((branch, topics))
    if not branches:
        return ""
    indexed = _indexed_branches(proyecto)
    parts = []
    for branch, topics in branches:
        role = "realidad compartida" if branch in indexed else "futuro aparcado en rama"
        parts.append(f"- `{branch}` ({role}): " + "; ".join(t for _h, t in topics[:6])
                      + ("…" if len(topics) > 6 else ""))
    open_tasks = [e for e in read(project=proyecto)
                if e["kind"] == "task" and e["title"] != _STATE_TITLE
                and e.get("status") in ("pending", "in_progress", "postponed", "blocked")]
    if open_tasks:
        parts.append("PENDIENTE: " + "; ".join(e["title"] for e in open_tasks[:6])
                      + ("…" if len(open_tasks) > 6 else ""))
    detail = "\n".join(parts)
    try:
        save(proyecto, "task", _STATE_TITLE, detail, replace=True)
    except Exception:                       # noqa: BLE001 — the memory NEVER blocks a push
        return detail
    return detail

# Backwards-compatible aliases (deprecated Spanish names, kept on purpose: tests and old callers
# import them; they are the only Spanish identifiers left in this module).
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

# Backwards-compatible aliases (deprecated Spanish names, kept on purpose: tests and old callers
# import them; they are the only Spanish identifiers left in this module).
_reglas_de = _rules_of
conflictos = conflicts
relacionadas = related
_hoy = _today
_casa = _home
de_ficheros = from_files
_ramas_indexadas = _indexed_branches
