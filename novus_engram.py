"""What the user already remembers in Engram, read-only and opt-in.

Novus Rag knows the code; Engram (https://github.com/Gentleman-Programming/engram) remembers what was
decided. They are separate tools: whoever uses Engram saves, edits and deletes with Engram's own
MCP and CLI. With `[memory] enabled = true` this module only READS that memory, so a guide or a
review can say "you decided this about this file". It never writes to it, never runs the binary
and never creates the database. Without Engram everything here returns empty.

Two kinds of entries are understood: any normal Engram memory (its files are the paths its text
names) and the entries earlier Novus Rag versions saved as `novus/<project>/<kind>/<slug>`, whose
`STATUS:`, `RULE:`, `FILES:`… lines keep their meaning.
"""
from __future__ import annotations

import functools
import json
import os
import re
import sqlite3
import subprocess
import time
import unicodedata

import novus_config as cfg

# Normal Engram memories that say something durable about the project. Session summaries and
# automatic captures are a log, not something to warn about.
_DURABLE = {"decision", "architecture", "pattern", "convention", "rule", "preference", "config",
            "bugfix", "bug", "bug_fix", "discovery", "learning", "manual"}
_STATE_TITLE = "📌 Estado al último push"      # written by earlier versions; never shown
_PATH_RE = re.compile(r"(?<![\w/.:-])((?:[\w.@\[\]-]+/)*[\w.@\[\]-]+\.[A-Za-z]\w{0,7})(?=$|[^\w/])")
_STATUS_RE = re.compile(r"^[ \t>*-]*Status:[ \t]*(pending|in_progress|done|postponed|cancelled)\b", re.IGNORECASE | re.MULTILINE)
_UNTIL_RE = re.compile(r"^[ \t>*-]*Until:[ \t]*(\d{4}-\d\d-\d\d)", re.IGNORECASE | re.MULTILINE)
_WHY_RE = re.compile(r"^[ \t>*-]*Why:[ \t]*(\S.{0,200})", re.IGNORECASE | re.MULTILINE)
_MAX_NATIVE = 3
_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _enabled() -> bool:
    """Opt-in barrier: Engram's database is not even opened unless [memory] enabled = true."""
    return cfg.memory_enabled() is True


def _db_path() -> str:
    override = os.environ.get("NOVUS_ENGRAM_DB")
    if override:
        return cfg.expand_data_path(override)
    return os.path.join(cfg.expand_data_path(os.environ.get("ENGRAM_DATA_DIR", "~/.engram")),
                        "engram.db")


def available() -> bool:
    return _enabled() and os.path.isfile(_db_path())


@functools.lru_cache(maxsize=64)
def _remote_name(cwd: str, project: str) -> str:
    """Engram names a project after its git remote; Novus Rag, after its folder."""
    for folder in (cwd, os.path.join(os.path.dirname(cwd), project)):
        try:
            top = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True,
                                 text=True, timeout=5, check=False).stdout.strip()
            if os.path.basename(top).lower() != project:
                continue
            url = subprocess.run(["git", "-C", top, "remote", "get-url", "origin"], capture_output=True,
                                 text=True, timeout=5, check=False).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        return re.sub(r"\.git$", "", re.split(r"[/:]", url.rstrip("/"))[-1]).lower()
    return ""


def _names(project: str) -> list[str]:
    proj = (project or "").strip().lower()
    return [n for n in dict.fromkeys([proj, _remote_name(os.getcwd(), proj)]) if n] if proj else []


def _fields(content: str) -> tuple[dict, str]:
    campos, rest = {}, []
    for line in (content or "").splitlines():
        m = re.match(r"^([A-Z_]{2,20}):\s*(.*)$", line)
        if m and not rest:
            campos[m.group(1).lower()] = m.group(2).strip()
        elif line.strip() or rest:
            rest.append(line)
    return campos, "\n".join(rest).strip()


def _native(kind: str, title: str, content: str) -> dict:
    """A normal Engram memory seen as a decision: never a state that stops the work."""
    text = re.sub(r"\*\*(\w[^*\n]{0,30})\*\*:?", r"\1:", content or "")
    paths = [p for p in dict.fromkeys(_PATH_RE.findall(content or "")) if len(p) < 200]
    out = {"kind": "decision", "native": kind, "detail": re.sub(r"\s+", " ", text).strip(),
           "files": ", ".join(paths[:40])}
    # The step of a plan, as the skill suggests writing it: a plain `Status:` line in the text.
    status = _STATUS_RE.search(text)
    if status:
        out.update(kind="task", status=status.group(1).lower(), detail=re.sub(
            r"\s+", " ", _STATUS_RE.sub("", text, count=1)).strip())
        for field, rx in (("until", _UNTIL_RE), ("why", _WHY_RE)):
            m = rx.search(text)
            if m:
                out[field] = m.group(1).strip().rstrip(".")
    return out


def _read_db(project: str) -> list[dict]:
    """Fresh read of what Engram remembers about *project*, newest first."""
    names = _names(project)
    if not _enabled() or not names or not os.path.isfile(_db_path()):
        return []
    try:
        conn = sqlite3.connect(f"file:{_db_path()}?mode=ro", uri=True, timeout=2)
        try:
            rows = conn.execute(
                "SELECT id, type, title, content, topic_key, updated_at FROM observations "
                f"WHERE lower(project) IN ({','.join('?' * len(names))}) AND deleted_at IS NULL "
                # Earlier versions stored copies of Novus Rag answers there: they are not memories.
                "AND title NOT LIKE '%cached map%' AND substr(content, 1, 400) NOT LIKE '%[NOVUS RAG V%' "
                "ORDER BY updated_at DESC LIMIT 2000", names).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    for oid, kind, title, content, topic, date in rows:
        entry = {"id": oid, "kind": kind, "title": title or "", "updated": date or "", "topic": topic or ""}
        if entry["topic"].startswith("novus/"):
            if kind not in ("task", "decision", "convention", "relation") or title == _STATE_TITLE:
                continue
            campos, text = _fields(content)
            out.append({**entry, "detail": text, **campos})
        elif entry["title"]:
            native = _native(kind, title, content)
            if kind in _DURABLE or native["kind"] == "task":
                out.append({**entry, **native})
    return out


def read(project: str) -> list[dict]:
    if not _enabled():
        return []
    key = (project or "").strip().lower()
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    out = _read_db(key)
    _CACHE[key] = (time.time(), out)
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
        project.strip().lower()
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
    res: list[dict] = []
    native = 0
    for e in read(project):
        t = _tokens(" ".join([e["title"], e.get("plan", ""), e.get("detail", "")[:300]]))
        title_tokens = _tokens(e["title"] + " " + e.get("plan", ""))
        common = q & t
        if e.get("native"):
            # Free-form memories are many and long: only a title that is really about this counts.
            hits = q & title_tokens
            if len(hits) >= 2 and len(hits) / len(title_tokens) >= 0.5 and native < _MAX_NATIVE:
                native += 1
                res.append(e)
            continue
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
            until = f" (hasta el {e['until']})" if e.get("until") else ""
            label = "Recordado en Engram" if e.get("native") else "Decisión"
            lines.append(f"- 📌 {label}: **{e['title']}**{until}. {e.get('detail', '')[:200]}".rstrip())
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


def _home(pattern: str, path: str) -> bool:
    import fnmatch
    pattern, path = pattern.strip().lstrip("./"), path.strip().lstrip("./")
    if not pattern:
        return False
    if path == pattern:          # `pages/[id].vue` is a file name, not a glob
        return True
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
    native = 0
    for e, touched in from_files(project, paths):
        if e.get("native"):
            native += 1
            if native > _MAX_NATIVE:
                continue
        label = "📌 Recordado en Engram" if e.get("native") and e["kind"] == "decision" else {"decision": "📌 Decisión", "convention": "✍️ Convención del usuario",
               "task": "🟡 Tarea abierta", "relation": "🔗 Relación"}[e["kind"]]
        if e["kind"] == "task" and e.get("status") == "postponed":
            label = "⛔ Tarea aplazada"
        extra = f" (hasta el {e['until']})" if e.get("until") else ""
        lines.append(f"- {label} sobre {', '.join(f'`{t}`' for t in touched[:3])}: **{e['title']}**{extra}"
                      + (f" — {e['detail'][:160]}" if e.get("detail") else ""))
    return lines
