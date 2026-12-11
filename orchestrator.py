"""Orchestration: a planner and its sub-agents, on top of the project memory.

The RAG never launches agents (the client does: T3, Claude Code, OpenCode...). What it
gives is:

  - the ROLE of whoever is asking (planner or executor), explicit or inferred from the
    text, and the rules for that role. The guide itself is the same for both;
  - the user's [executors] configuration (how many at once, which model chain);
  - PLANS in the project memory (Engram): each subtask gets a ticket (P7-B), a state,
    a thread, a model and a commit, so a new chat knows what is left;
  - the limit of review attempts, after which a subtask goes back to the planner.

NOTE: `rol`, `ejecutores`, `modo`, `politica` and `MAX_INTENTOS`/`_INTENTOS` keep their
Spanish names because novus_mcp.py and the tests call them; `_T`/`_B` also keep their Spanish
entry keys (test/test_orchestrator.py reads `_T[lang]["inicio"]`).
"""
from __future__ import annotations

import json
import os
import re
import time

import novus_config as cfg
import novus_memory as memory

MAX_INTENTOS = 3
_RX_TICKET = re.compile(r"\b(P\d+-[A-Z])\b")
_RX_EJECUTOR = re.compile(
    r"(?i)\b(trabaja (solo )?(dentro|en)|crea una rama|implementa\b|haz commit|eres el ejecutor|"
    r"work (only )?(inside|in)|create a branch|implement\b|commit (it|the)|you are the executor)")
_RX_PLANNER = re.compile(
    r"(?i)(^\s*(¿|c[oó]mo|qu[eé]|how|what|which|plan)|planifica|plan(ea|ear)|divide|\bplan (this|the)\b|"
    r"\b(un|el|nuevo|a|the|new) plan\b(?! P\d)|"
    r"qu[eé] (har[ií]a|hace) falta|what would it take|\?\s*$)")
_INTENTOS = os.path.join(cfg.USER_DIR, "cache", "review_attempts.json")


# ── Role ───────────────────────────────────────────────────────────────────
def ticket_of(text: str) -> str | None:
    m = _RX_TICKET.search(text or "")
    return m.group(1) if m else None


def rol(text: str, explicito: str | None = None) -> str:
    """planner | executor. The explicit role wins (a planner asking about a ticket is still the
    planner); without it, a ticket is always an executor; a question or a request for a plan is a
    planner; a concrete task to implement is an executor; when in doubt, executor (the safe side:
    it never launches agents)."""
    if explicito in ("planner", "executor"):
        return explicito
    if ticket_of(text):
        return "executor"
    if _RX_EJECUTOR.search(text or ""):
        return "executor"
    if _RX_PLANNER.search(text or ""):
        return "planner"
    return "executor"


# ── The user's executors configuration ─────────────────────────────────────
def ejecutores() -> dict:
    import novus_config as cfg
    # `cargar` is lru_cached: without clearing it, editing config.toml would not
    # reach an MCP server that is already running. The chain is cheap to rebuild.
    _clear = getattr(cfg.load_state, "cache_clear", None)
    if _clear is not None:
        _clear()
    sec = cfg.load_state().get("executors") or {}
    return {"max_parallel": int(sec.get("max_parallel", 0) or 0),
            "primary": list(sec.get("primary", []) or []),
            "fallback": list(sec.get("fallback", []) or []),
            "chain": str(sec.get("chain", "") or "").lower()}


_T = {
    "es": {
        "ej_tit": "## 🧩 Tu rol: EJECUTOR", "ej_sub": " de la subtarea `{t}`",
        "ej": [("Haz SOLO tu parte; esta guía es la de tu subtarea. Para un detalle que falte, consulta el RAG "
                "(no explores el disco)."),
               ("Tras editar, `review_change` (con `ticket=` si tienes uno): ya corre el compilador del proyecto. "
                "Tienes {n} intentos: al tercero sin pasar, PARA y devuelve los hallazgos al planificador."),
               ("Commit en TU rama. **No lances otros agentes y no mergees a la rama principal**: eso es del "
                "planificador.")],
        "ej_fin": "Al terminar: `update_subtask(\"{t}\", status=\"done\", commit=...)`.",
        "inicio": [
            ("**Memoria primero.** La sección de memory de esta guía (o `project_memory()`) dice qué está hecho, "
             "aplazado o decidido. No planifiques lo aplazado ni contradigas una decisión del usuario."),
            ("**Comprueba qué existe.** Con esta guía (y `search_novus_knowledge` si falta algo) verifica que cada "
             "pieza del plan NO existe ya. Lo que exista se descarta o se reduce a lo que falte. **Que no aparezca en "
             "un cuerpo RECORTADO o en un fragmento no prueba que no exista**: lee antes el tramo exacto que falta."),
            ("**Divide** en subtareas cortas que se cierren de una vez, cada una con `title`, `detail` (qué hacer, "
             "en palabras del código: símbolos y rutas de esta guía), `files` y `depends_on`. Revisar, hacer commit y "
             "cerrar van dentro de cada subtarea: no son una subtarea aparte."),
            ("**Enséñale el plan al usuario y espera su aprobación.** Hasta que diga que sí, no escribas nada: ni "
             "código, ni commits, ni `remember`, ni `register_plan`. Una propuesta tuya no es una decisión del "
             "usuario.")],
        "filo": ("_NOVUS RAG es el cerebro y la memory; las manos son tuyas y de tu cliente. Estos pasos dicen "
                 "QUÉ hace falta para que salga bien; el CÓMO (herramientas, aislamiento, integración) es tuyo._"),
        "multi_tit": "## 🧭 Tu rol: PLANIFICADOR — con subagentes",
        "multi_cfg": ("**Este trabajo va con subagentes: es la configuración del usuario, no lo preguntes.** Solo sin "
                      "ellos si el usuario lo pide. Hasta **{n}** subagentes a la vez. Cadena de modelos, en orden: {c}. "
                      "Son nombres genéricos: tradúcelos a las cuentas que tenga tu cliente (con varias cuentas del "
                      "mismo proveedor, reparte entre ellas). La cadena es la elección del usuario, aunque sea de otro proveedor "
                      "que el tuyo: lánzala con lo que tu cliente tenga para eso (subagentes de otro proveedor, "
                      "delegación). Si tu cliente no puede lanzar ninguno de esos modelos, díselo al usuario antes de "
                      "usar otro. **Regla de cuota:** si un modelo free falla porque ESA cuenta agotó su cuota free, "
                      "no pruebes los demás free de esa cuenta: salta a la siguiente cuenta y empieza otra vez por el "
                      "primero de la cadena. Si falla por otra razón (no disponible, error), pasa al siguiente modelo "
                      "de la misma cuenta. Cuando ninguna cuenta tenga free, usa los modelos de pago."),
        "multi_sin_cadena": ("Sin cadena configurada en `[executors]`: usa el modelo que tu cliente ofrezca para "
                             "subagentes, hasta **{n}** a la vez."),
        "multi_mismo_modelo": ("**Sin cadena custom:** usa el mismo modelo que tienes como planificador para "
                               "los subagentes, hasta **{n}** a la vez. No preguntes por la cadena."),
        "multi": [
            ("Las subtareas que van a la vez **no comparten ficheros**; si dos los comparten, la segunda "
             "`depends_on` la primera."),
            ("**Cada subagente, aislado:** su propia copia y rama. Cómo, lo decides tú y tu cliente: el "
             "aislamiento que ya traiga, un clon o `git worktree add <ruta> -b <rama> <base>`. Una copia nueva trae el "
             "código, no las dependencias (`node_modules`, `vendor`…): deja cada copia lista para compilar antes de "
             "lanzar, o el review del subagente no podrá correr el compilador."),
            ("**`register_plan(title, task, subtasks)`** con `workdir` y `branch` en cada subtarea, y en `queries` las "
             "consultas al RAG que ya hiciste y le sirven a esa subtarea (el texto exacto, sin reescribirlo ni traducirlo): el subagente las recibe y, "
             "si las necesita, le salen de caché en vez de hacer otras. Registra el plan "
             "y sus tickets en la memory, prepara en caché la guía de cada subtarea y te devuelve su **encargo**. "
             "Pásalo al subagente **TAL CUAL**: no lo resumas, no lo reescribas, no añadas la guía."),
            ("**Lanza** hasta {n} con la herramienta de subagentes de tu cliente, con el **primer** modelo de la "
             "cadena puesto en la llamada (si no lo pones, el subagente hereda tu modelo). Los siguientes de la "
             "cadena son de respaldo: solo si el anterior falla. Marca `update_subtask(ticket, status=\"in_progress\", thread=..., model=...)` con el id real del hilo o la "
             "tarea que devuelve tu cliente."),
            ("**Cuando uno vuelve**, mira su diff contra la base: el review no ve todo (campos "
             "duplicados, lógica de más). Un arreglo pequeño lo haces tú en su rama; uno grande, relanzas. Lanza "
             "el siguiente pendiente para mantener {n} en marcha."),
            ("**Si falla:** por cuota o límite, relanza el mismo modelo en otra cuenta de ese proveedor si tu cliente "
             "tiene varias (la cuota es de la cuenta, no del modelo) y, si no queda ninguna, con el siguiente modelo "
             "de la cadena; **bloqueado** (agotó "
             "los intentos de review), arréglalo tú, relanza con un modelo más capaz o pregunta al usuario."),
            ("**Integra** en orden de dependencias, como trabaje el equipo (merge, PR, squash), y pasa "
             "`review_change` sobre el conjunto. Si los hooks están instalados, el merge actualiza el índice."),
            ("**Cierra:** `plan_status(plan)` al usuario (qué hizo cada subagente, hilo, modelo, commits y lo "
             "pendiente) y limpia las copias que creaste.")],
        "solo_tit": "## 🧭 Tu rol: PLANIFICADOR — tú ejecutas (sin subagentes)",
        "solo_por": {"config": "El usuario trabaja sin subagentes (`[executors] mode = \"solo\"` o sin cadena); no lo preguntes.",
                     "texto": "La petición pide hacerlo sin subagentes."},
        "solo": [
            ("**`register_plan(title, task, subtasks)`** igual (sin `workdir`): deja el plan y sus tickets en la "
             "memory para retomarlo en otro chat, y prepara en caché la guía de cada subtarea."),
            ("**Ejecuta las subtareas tú, una a una, en orden de dependencias.** Para cada una: su guía (la "
             "llamada de su encargo), edita, `review_change(..., ticket=...)` ({n} intentos; al tercero, para y "
             "pregunta al usuario), commit en tu rama y `update_subtask(ticket, status=\"done\", commit=...)`."),
            ("**Cierra:** si tus commits entraron en la rama indexada sin un merge, `novus-rag update` (sin merge no "
             "salta el reindexado). Después, `plan_status(plan)` al usuario: lo hecho, los commits y lo pendiente.")],
        "cambiar": ("_Para cambiar de modo: pídelo en la tarea (\"sin subagentes\" / \"con subagentes\") o "
                    "`novus-rag config set executors.mode solo|multi`._"),
    },
    "en": {
        "ej_tit": "## 🧩 Your role: EXECUTOR", "ej_sub": " of subtask `{t}`",
        "ej": [("Do ONLY your part; this guide is the one for your subtask. Ask the RAG for any detail that is "
                "missing (do not explore the disk)."),
               ("After editing, `review_change` (with `ticket=` if you have one): it already runs the project's "
                "compiler. You have {n} attempts: at the third without passing, STOP and hand the findings back "
                "to the planner."),
               ("Commit on YOUR branch. **Never launch other agents and never merge into the main branch**: that "
                "is the planner's job.")],
        "ej_fin": "When done: `update_subtask(\"{t}\", status=\"done\", commit=...)`.",
        "inicio": [
            ("**Memory first.** This guide's memory section (or `project_memory()`) says what is done, postponed "
             "or decided. Do not plan what is postponed and do not contradict a user's decision."),
            ("**Check what exists.** With this guide (and `search_novus_knowledge` if something is missing) make "
             "sure each piece of the plan does NOT exist yet. What exists is dropped or cut down to what is "
             "missing. **Not showing up in a CUT body or a fragment does not prove it is absent**: read the exact "
             "missing range first."),
            ("**Split it** into short subtasks that close in one go, each with `title`, `detail` (what to do, in "
             "the code's words: symbols and paths from this guide), `files` and `depends_on`. Reviewing, committing "
             "and closing go inside each subtask: they are not a subtask of their own."),
            ("**Show the plan to the user and wait for approval.** Until they say yes, write nothing: no code, no "
             "commits, no `remember`, no `register_plan`. A proposal of yours is not a decision of the user.")],
        "filo": ("_NOVUS RAG is the brain and the memory; the hands are yours and your client's. These steps say "
                 "WHAT it takes to go well; HOW (tools, isolation, integration) is up to you._"),
        "multi_tit": "## 🧭 Your role: PLANNER — with sub-agents",
        "multi_cfg": ("**This work uses sub-agents: it is the user's configuration, do not ask.** Without them only if "
                      "the user asks. Up to **{n}** sub-agents at once. Model chain, in order: {c}. They are "
                      "generic names: map them to the accounts your client has (with several accounts of one "
                      "provider, spread the sub-agents across them). The chain is the user's choice, even when it is another "
                      "provider than yours: launch it with whatever your client has for that (sub-agents on another "
                      "provider, delegation). If your client cannot launch any of those models, tell the user before "
                      "using another. **Quota rule:** if a free model fails because THAT account's free quota is "
                      "exhausted, do not try the other free models on that account: jump to the next account and "
                      "start again from the first model in the chain. If it fails for another reason (unavailable, "
                      "error), move to the next model on the same account. When no account has free quota, use the "
                      "paid models."),
        "multi_sin_cadena": ("No chain configured in `[executors]`: use the model your client offers for "
                             "sub-agents, up to **{n}** at once."),
        "multi_mismo_modelo": ("**No custom chain:** use the same model you are using as planner for the "
                               "sub-agents, up to **{n}** at once. Do not ask about the chain."),
        "multi": [
            ("Subtasks running at the same time **share no files**; if two share one, the second `depends_on` "
             "the first."),
            ("**Each sub-agent, isolated:** its own copy and branch. How is up to you and your client: the "
             "isolation it already has, a clone or `git worktree add <path> -b <branch> <base>`. A new copy brings the "
             "code, not the dependencies (`node_modules`, `vendor`…): leave each copy ready to compile before "
             "launching, or the sub-agent's review cannot run the compiler."),
            ("**`register_plan(title, task, subtasks)`** with `workdir` and `branch` on each subtask, and in "
             "`queries` the RAG queries you already ran that serve that subtask (exact text, do not rewrite or translate it): the sub-agent gets them "
             "and, if it repeats them character for character, they come from the cache; a different string costs a new model call. It saves the "
             "plan and its tickets in the memory, prepares each subtask's guide in the cache and returns its "
             "**brief**. Hand it to the sub-agent **AS IS**: do not summarize it, rewrite it or add the guide."),
            ("**Launch** up to {n} with your client's sub-agent tool, with the **first** model of the chain set "
             "in the call (leave it out and the sub-agent inherits your model). The rest of the chain is a "
             "fallback: only when the one before fails. Mark `update_subtask(ticket, status=\"in_progress\", thread=..., model=...)` with the real id of the thread or "
             "task your client returns."),
            ("**When one comes back**, read its diff against the base: the review does not see "
             "everything (duplicated fields, extra logic). A small fix you make on its branch; a big one, "
             "relaunch. Launch the next pending one to keep {n} running."),
            ("**If it fails:** on quota or rate limit, relaunch the same model on another account of that provider "
             "if your client has several (quota belongs to the account, not the model) and, when none is left, "
             "with the next model of the chain; **blocked** (out "
             "of review attempts), fix it yourself, relaunch with a more capable model or ask the user."),
            ("**Integrate** in dependency order, the way the team works (merge, PR, squash), and run "
             "`review_change` on the whole. With the hooks installed, the merge updates the index."),
            ("**Close:** `plan_status(plan)` to the user (what each sub-agent did, thread, model, commits and "
             "what is left) and clean up the copies you made.")],
        "solo_tit": "## 🧭 Your role: PLANNER — you execute (no sub-agents)",
        "solo_por": {"config": "The user works without sub-agents (`[executors] mode = \"solo\"` or no chain); do not ask.",
                     "texto": "The request asks to do it without sub-agents."},
        "solo": [
            ("**`register_plan(title, task, subtasks)`** all the same (no `workdir`): it keeps the plan and its "
             "tickets in the memory to resume in another chat, and prepares each subtask's guide in the cache."),
            ("**Execute the subtasks yourself, one by one, in dependency order.** For each: its guide (the call "
             "in its brief), edit, `review_change(..., ticket=...)` ({n} attempts; at the third, stop and ask "
             "the user), commit on your branch and `update_subtask(ticket, status=\"done\", commit=...)`."),
            ("**Close:** if your commits landed on the indexed branch without a merge, `novus-rag update` (no merge, "
             "no re-index). Then `plan_status(plan)` to the user: what was done, the commits and what is left.")],
        "cambiar": ("_To switch mode: say it in the task (\"without sub-agents\" / \"with sub-agents\") or "
                    "`novus-rag config set executors.mode solo|multi`._"),
    },
}
_RX_SOLO = re.compile(r"(?i)\b(sin (sub)?agentes|sin multiagente|hazlo t[uú]|t[uú] solo|solo t[uú]|t[uú] mismo|"
                      r"without sub-?agents|no sub-?agents|by yourself|yourself alone|single[- ]agent)\b")
_RX_MULTI = re.compile(r"(?i)\b(con (sub)?agentes|multiagente|en paralelo|with sub-?agents|in parallel|multi-?agent)\b")


def modo(text: str = "") -> tuple[str, str]:
    """multi | solo, and why. The request wins over the configuration; without a mode set,
    a configured chain means multi."""
    if _RX_SOLO.search(text or ""):
        return "solo", "texto"
    if _RX_MULTI.search(text or ""):
        return "multi", "texto"
    import novus_config as cfg
    m = str((cfg.load_state().get("executors") or {}).get("mode", "") or "").lower()
    if m in ("solo", "multi"):
        return m, "config"
    e = ejecutores()
    return ("multi" if e["max_parallel"] and (e["primary"] or e["fallback"]) else "solo"), "config"

def politica(rol_: str, text: str = "") -> str:
    """The orchestration rules that go with the guide (never instead of it)."""
    import novus_config as cfg
    t = _T["es" if cfg.output_language() == "es" else "en"]
    if rol_ == "executor":
        tk = ticket_of(text)
        lines = [x.format(n=MAX_INTENTOS) for x in t["ej"]] + ([t["ej_fin"].format(t=tk)] if tk else [])
        return t["ej_tit"] + (t["ej_sub"].format(t=tk) if tk else "") + "\n\n" + "\n".join(f"- {x}" for x in lines) + "\n"
    paso = [x.format(n=MAX_INTENTOS) for x in t["inicio"]]
    m, por = modo(text)
    if m == "solo":
        paso += [x.format(n=MAX_INTENTOS) for x in t["solo"]]
        plan_entry = t["solo_tit"] + "\n\n" + t["solo_por"][por]
    else:
        e = ejecutores()
        n = e["max_parallel"] or 3
        chain = e["primary"] + e["fallback"]
        # Backwards compatible: a configured chain is custom unless the user
        # explicitly sets `chain = "planner"`.
        chain_mode = e.get("chain") or ("custom" if chain else "planner")
        custom = chain_mode == "custom"
        if custom and chain:
            cfg_txt = t["multi_cfg"].format(n=n, c=" → ".join(f"`{x}`" for x in chain))
        elif custom:
            cfg_txt = t["multi_sin_cadena"].format(n=n)
        else:
            # Default: no custom chain and nothing to say. The planner already
            # has a model; the sub-agents use that same model by default.
            cfg_txt = ""
        paso += [x.format(n=n) for x in t["multi"]]
        plan_entry = t["multi_tit"] + "\n\n" + cfg_txt
    return (plan_entry + "\n\n" + t["filo"] + "\n\n" + "\n".join(f"{k}. {x}" for k, x in enumerate(paso, 1))
            + "\n\n" + t["cambiar"] + "\n")

# ── Plans and tickets (Engram) ─────────────────────────────────────────────
def _next_plan(project: str) -> int:
    n = 0
    for e in memory.read(project):
        # The PLAN field is the truth for plans and their subtasks. A task that merely
        # starts with "P10 — …" (a test, a note) used to bump the counter to 11: only a
        # title that IS a plan ("P3: …") is a fallback for older entries without PLAN.
        m = re.match(r"P(\d+)\b", str(e.get("plan") or ""))
        if not m:
            m = re.match(r"^P(\d+):", e.get("title", ""))
        if m:
            n = max(n, int(m.group(1)))
    return n + 1


def register_plan(project: str, titulo: str, task: str, subtasks: list[dict]) -> dict:
    """Saves the plan and one task per subtask; returns the plan id and the tickets."""
    if not subtasks:
        raise ValueError("a plan needs at least one subtask")
    n = _next_plan(project)
    plan = f"P{n}"
    # A planner that already wrote "P3: ..." in the title got "P3: P3: ..." in the memory.
    titulo = re.sub(r"^\s*P\d+\s*:\s*", "", titulo)
    for st in subtasks:
        st["title"] = re.sub(r"^\s*P\d+-[A-Z]+\s*:\s*", "", st.get("title", ""))
    # The planner writes depends_on with the ids it has in mind (often the ones it
    # invented while drafting: "P10-A"). The tickets that get saved are P1-A, P1-B…
    # so the brief told the executor to wait for a ticket that would never exist.
    # Remap by the letter the old id carries, by an explicit id, or by 1-based position.
    asignados = [f"{plan}-{chr(65 + i)}" for i in range(len(subtasks))]
    alias: dict[str, str] = {}

    def _letter_to_index(letra: str) -> int | None:
        n = 0
        for ch in letra:
            if not ("A" <= ch <= "Z"):
                return None
            n = n * 26 + (ord(ch) - 64)
        return n - 1

    for i, st in enumerate(subtasks):
        for key in ("id", "ticket", "key"):
            if st.get(key):
                alias.setdefault(str(st[key]).strip(), asignados[i])
        for dep in st.get("depends_on") or []:
            ref = str(dep).strip()
            if ref.isdigit():
                idx = int(ref) - 1
                if 0 <= idx < len(asignados):
                    alias.setdefault(ref, asignados[idx])
                continue
            m = re.fullmatch(r"P\d+-([A-Z]+)", ref)
            if m:
                idx = _letter_to_index(m.group(1))
                if idx is not None and 0 <= idx < len(asignados):
                    alias.setdefault(ref, asignados[idx])
    for st in subtasks:
        if st.get("depends_on"):
            st["depends_on"] = [alias.get(str(dep).strip(), str(dep).strip())
                                for dep in st["depends_on"]]
    memory.save(project, "task", f"{plan}: {titulo}", task, replace=True, status="in_progress",
                    plan=plan)
    tickets = []
    for i, st in enumerate(subtasks):
        t = f"{plan}-{chr(65 + i)}"
        files = st.get("files") or []
        memory.save(project, "task", f"{t}: {st['title']}", st.get("detail", ""), replace=True,
                        status="pending", plan=plan, files=", ".join(files) if isinstance(files, list) else files,
                        workdir=st.get("workdir", ""), branch=st.get("branch", ""),
                        why=("depende de " + ", ".join(st["depends_on"])) if st.get("depends_on") else "")
        tickets.append({"ticket": t, "title": st["title"], "query": query_for(t, st),
                        # The planner's own exact calls, so they can be warmed too:
                        # a sub-agent that repeats them verbatim pays no model call.
                        "queries": list(st.get("queries") or []),
                        "brief": brief_for(project, plan, t, st)})
    return {"plan": plan, "tickets": tickets}


# ── The brief for each sub-agent ───────────────────────────────────────────
# Written by the RAG, not by the planner: a planner that forgets the ticket or hands over the
# guide of another task leaves its sub-agent exploring blind (measured: the guide of a dropped
# first idea, nine fields for one streak). The planner pastes it as it comes.
_B = {
    "es": {
        "cab": "Eres el EJECUTOR de la subtarea {t} del plan {p} en el proyecto `{proj}` (indexado en NOVUS RAG).",
        "dir": "Trabaja SOLO dentro de `{w}`{b}. No toques ningún otro directorio.",
        "rama": " (rama `{b}`)",
        "guia": "Primero, antes de leer ningún fichero, esta llamada EXACTA (su guía es la de TU parte y ya está en "
                "caché):\n   `analyze_implementation_task(\"{q}\", projects=[\"{proj}\"], role=\"executor\")`\n   "
                "Cópiala y pégala tal cual: no la reformules, traduzcas ni cambies acentos; una consulta distinta "
                "no sale de caché y cuesta una llamada nueva al modelo. Trae dónde vive cada cosa, los cuerpos que "
                "vas a cambiar y las reglas del proyecto: lee del disco solo las líneas que vas a editar, justo "
                "antes de editarlas.",
        "modelo": "El planificador te lanzó con el modelo **`{m}`** (el primero de la cadena configurada). Si ese modelo falla, te relanzará con el siguiente de la cadena.",
        "parte": "Tu parte: **{titulo}**.{det}{f} Nada más.",
        "ya": ("El planificador ya hizo estas consultas al RAG para tu parte: repítelas CON EL MISMO TEXTO, "
               "carácter por carácter, y salen de caché al instante. No las reescribas ni traduzcas: una sola "
               "palabra distinta rompe la caché. Úsalas, o cualquier otra consulta, SOLO si tu guía no trae lo "
               "que necesitas:\n{q}"),
        "fich": " Ficheros: {f}.",
        "review": "Tras editar: `review_change([rutas ABSOLUTAS de tus ficheros], project=\"{proj}\", ticket=\"{t}\")`. Corre el "
                  "compilador del proyecto: no inventes otro comando. {n} intentos; al tercero sin pasar, PARA y "
                  "devuelve los hallazgos. Si dice `copy_without_dependencies`, deja tu copia lista como indica y "
                  "repite: no cuenta como intento.",
        "commit": "Commit en tu rama: {c}. Sin `--no-verify`. **No mergees ni lances otros agentes.**",
        "fin": "Al terminar: `update_subtask(\"{t}\", status=\"done\", commit=\"<sha>\", project=\"{proj}\")`. "
               "Si no hubo nada que cambiar, `reason=\"<por qué>\"` en lugar del commit. Devuelve: sha, ficheros y "
               "resultado del review.",
        "dep": "Empieza cuando esté hecha: {d}.",
    },
    "en": {
        "cab": "You are the EXECUTOR of subtask {t} of plan {p} in project `{proj}` (indexed in NOVUS RAG).",
        "dir": "Work ONLY inside `{w}`{b}. Do not touch any other directory.",
        "rama": " (branch `{b}`)",
        "guia": "First, before reading any file, this EXACT call (its guide is the one for YOUR part and is "
                "already cached):\n   `analyze_implementation_task(\"{q}\", projects=[\"{proj}\"], role=\"executor\")`\n   "
                "Copy and paste it as-is: do not reword, translate or change accents; a different query misses "
                "the cache and costs a new model call. It brings where each thing lives, the bodies you will "
                "change and the project's rules: read from disk only the lines you will edit, right before editing them.",
        "modelo": "The planner launched you with model **`{m}`** (first in the configured chain). If that model fails, it will relaunch you with the next one in the chain.",
        "parte": "Your part: **{titulo}**.{det}{f} Nothing else.",
        "ya": ("The planner already ran these RAG queries for your part. Repeat them with the EXACT same text, "
               "character for character: a single different word misses the cache and costs a new model call. "
               "Use them, or any other query, ONLY if your guide lacks what you need:\n{q}"),
        "fich": " Files: {f}.",
        "review": "After editing: `review_change([ABSOLUTE paths of your files], project=\"{proj}\", ticket=\"{t}\")`. It runs "
                  "the project's compiler: do not make up another command. {n} attempts; at the third without "
                  "passing, STOP and hand the findings back. If it says `copy_without_dependencies`, get your copy ready as it "
                  "says and repeat: that does not count as an attempt.",
        "commit": "Commit on your branch: {c}. No `--no-verify`. **Never merge and never launch other agents.**",
        "fin": "When done: `update_subtask(\"{t}\", status=\"done\", commit=\"<sha>\", project=\"{proj}\")`. "
               "If nothing had to change, `reason=\"<why>\"` instead of the commit. Return: sha, files and the "
               "review result.",
        "dep": "Start once these are done: {d}.",
    },
}
_CONVENCIONAL = re.compile(r"^(feat|fix|chore|docs|refactor|test|perf|style|build|ci|merge|revert)(\([^)]*\))?!?: ")
_ES = re.compile(r"\b(añad\w*|agreg\w*|arregl\w*|corrig\w*|cambi[ao]\w*|quit[ao]\w*|actualiz\w*|nuev[oa]s?|para|con|"
                 r"del|los|las|que|una?|sin|desde|cuando|ahora|también)\b", re.IGNORECASE)


def estilo_commits(repo: str | None, lang: str = "es") -> str:
    """The commit style the repo already follows, measured on its last commits."""
    import subprocess
    subjects: list[str] = []
    if repo and os.path.isdir(repo):
        try:
            subjects = subprocess.run(["git", "-C", repo, "log", "--no-merges", "-40", "--format=%s"], capture_output=True, check=False,
                                  text=True, timeout=10).stdout.splitlines()
        except (OSError, subprocess.SubprocessError):
            subjects = []
    es = lang == "es"
    if len(subjects) < 5:
        return ("una línea, sin co-autores" if es else "one line, no co-authors")
    is_conventional = sum(bool(_CONVENCIONAL.match(x)) for x in subjects) * 2 > len(subjects)
    is_spanish = sum(bool(_ES.search(_CONVENCIONAL.sub("", x))) for x in subjects) * 2 > len(subjects)
    parts = []
    if is_conventional:
        parts.append("Conventional Commits (`feat: …`, `fix: …`)")
    parts.append(("en español" if is_spanish else "en inglés") if es else ("in Spanish" if is_spanish else "in English"))
    parts.append("una línea, sin co-autores" if es else "one line, no co-authors")
    return ", ".join(parts)


def _commit_rules(project: str) -> list[str]:
    """The user's own conventions about commits: they win over the measured style."""
    try:
        return [f"{e['title']}" + (f" ({e['rule']})" if e.get("rule") else "") for e in memory.read(project)
                if e.get("kind") == "convention" and re.search(r"commit", e.get("title", "") + e.get("rule", ""), re.IGNORECASE)]
    except (OSError, RuntimeError, ValueError):
        return []


def query_for(ticket: str, st: dict) -> str:
    """The guide question of one subtask: its own words, so the guide covers its files."""
    f = st.get("files") or []
    f = ", ".join(f) if isinstance(f, list) else str(f)
    return (f"{ticket}: {st['title']}." + (f" {st['detail'].strip()}" if st.get("detail") else "")
            + (f" Ficheros: {f}." if f else "")).replace('"', "'")


def _rag_call(x) -> str:
    """A query the planner ran, written as the exact call.

    Accepts the text, a {query, type_filter} dict, or a call the planner already wrote:
    planners paste `search_novus_knowledge(...)` as-is, and wrapping it again produced
    `search_novus_knowledge("search_novus_knowledge(...)")` in the brief.
    """
    if isinstance(x, dict):
        q = str(x.get("query", "")).replace('"', "'")
        tf = x.get("type_filter")
        return f'search_novus_knowledge("{q}"' + (f', type_filter="{tf}"' if tf and tf != "auto" else "") + ")"
    txt = str(x).strip()
    if txt.startswith("search_novus_knowledge("):
        return txt
    return f'search_novus_knowledge("{txt.replace(chr(34), chr(39))}")'


def brief_for(project: str, plan: str, ticket: str, st: dict) -> str:
    import novus_config as cfg
    lang = "es" if cfg.output_language() == "es" else "en"
    t = _B[lang]
    files = st.get("files") or []
    fs = ", ".join(f"`{x}`" for x in files) if isinstance(files, list) else f"`{files}`"
    w = st.get("workdir")
    c = estilo_commits(w, lang)
    own_rules = _commit_rules(project)
    if own_rules:
        c += ("; y las conventions del usuario: " if lang == "es" else "; and the user's conventions: ") + "; ".join(own_rules)
    e = ejecutores()
    chain = e["primary"] + e["fallback"]
    steps = [t["guia"].format(q=query_for(ticket, st), proj=project)]
    if chain:
        steps.append(t["modelo"].format(m=chain[0]))
    steps += [
        t["parte"].format(titulo=st["title"], det=(" " + st["detail"].strip()) if st.get("detail") else "",
                          f=t["fich"].format(f=fs) if files else ""),
        *([t["ya"].format(q="\n".join(f"   - `{_rag_call(x)}`" for x in st["queries"][:8]))]
          if st.get("queries") else []),
        t["review"].format(proj=project, t=ticket, n=MAX_INTENTOS),
        t["commit"].format(c=c),
        t["fin"].format(t=ticket, proj=project)
    ]
    plan_entry = [t["cab"].format(t=ticket, p=plan, proj=project)]
    if w:
        plan_entry.append(t["dir"].format(w=w, b=t["rama"].format(b=st["branch"]) if st.get("branch") else ""))
    if st.get("depends_on"):
        plan_entry.append(t["dep"].format(d=", ".join(st["depends_on"])))
    return "\n".join(plan_entry) + "\n\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(steps, 1))


_FIELDS = ("plan", "files", "why", "thread", "model", "commit", "workdir", "branch", "reason")


def _input(project: str, ticket: str) -> dict | None:
    # Always fresh: each MCP server caches the memory, and the planner and its sub-agents write the
    # same entry from different processes. A stale copy dropped the planner's thread and model.
    memory._CACHE.pop(memory._project(project), None)
    return next((e for e in memory.read(project) if e.get("title", "").startswith(ticket + ":")), None)


def update_index(project: str, ticket: str, status: str | None = None, **campos: str) -> dict:
    e = _input(project, ticket)
    if not e:
        raise ValueError(f"no subtask {ticket} in the memory of {project}")
    keep = {k: e[k] for k in _FIELDS if e.get(k)}
    keep.update({k: v for k, v in campos.items() if v})
    if status == "done" and not keep.get("commit") and not keep.get("reason"):
        raise ValueError(f"{ticket} done needs its commit, or a reason when nothing had to change")
    memory.save(project, "task", e["title"], e.get("detail", ""), replace=True,
                    status=status or e.get("status", "pending"), **keep)
    if status in ("done", "cancelled"):
        _close_plan_if_done(project, keep.get("plan") or ticket.rsplit("-", 1)[0])
    return {**e, **keep, "status": status or e.get("status")}


def _close_plan_if_done(project: str, plan: str) -> None:
    """The plan itself is done once every subtask is: it stayed in progress in the memory and the
    next planner read finished plans as open work."""
    memory._CACHE.pop(memory._project(project), None)
    entries = memory.read(project)
    plan_entry = next((x for x in entries if x.get("title", "").startswith(plan + ":")), None)
    sub_entries = [x for x in entries if re.match(rf"{re.escape(plan)}-[A-Z]+:", x.get("title", ""))]
    if not plan_entry or not sub_entries or plan_entry.get("status") == "done":
        return
    if all(x.get("status") in ("done", "cancelled") for x in sub_entries):
        extra = {k: plan_entry[k] for k in _FIELDS if plan_entry.get(k)}
        memory.save(project, "task", plan_entry["title"], plan_entry.get("detail", ""), replace=True,
                        status="done", **extra)


def plan_state(project: str, plan: str) -> str:
    """The summary: what each sub-agent did, which model, and what is left."""
    entries = [e for e in memory.read(project) if e.get("plan") == plan or e.get("title", "").startswith(plan + ":")]
    plan_entry = next((e for e in entries if e["title"].startswith(plan + ":")), None)
    sub_entries = sorted((e for e in entries if re.match(rf"{plan}-[A-Z]:", e["title"])), key=lambda e: e["title"])
    if not plan_entry and not sub_entries:
        return f"_No hay un plan `{plan}` en la memory de `{project}`._\n"
    icon = {"done": "✅", "in_progress": "🔵", "pending": "🟡", "blocked": "🧱", "cancelled": "🚫",
             "postponed": "⛔"}
    rows = [f"| {icon.get(e.get('status', 'pending'), '•')} {e['title']} | {e.get('status', 'pending')} | "
             f"{e.get('model', '—')} | {e.get('thread', '—')} | "
             f"{e.get('commit') or ('— (' + e['reason'] + ')' if e.get('reason') else '—')} |" for e in sub_entries]
    done_count = sum(e.get("status") == "done" for e in sub_entries)
    left = [e["title"] for e in sub_entries if e.get("status") != "done"]
    models: dict[str, int] = {}
    for e in sub_entries:
        if e.get("model"):
            models[e["model"]] = models.get(e["model"], 0) + 1
    return ((f"# 🧭 {plan_entry['title'] if plan_entry else plan}\n\n" if plan_entry else f"# 🧭 {plan}\n\n")
            + f"**{done_count} de {len(sub_entries)} subtareas hechas.**"
            + (" Modelos: " + ", ".join(f"`{m}` ×{n}" for m, n in models.items()) + "." if models else "")
            + "\n\n| Subtarea | Estado | Modelo | Hilo | Commit |\n|---|---|---|---|---|\n" + "\n".join(rows)
            + ("\n\n**Pendiente:** " + "; ".join(left) if left else "\n\n**Plan completo.**") + "\n")


# ── Review attempts ────────────────────────────────────────────────────────
def _read_attempts() -> dict:
    try:
        with open(_INTENTOS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_attempts(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_INTENTOS), exist_ok=True)
        with open(_INTENTOS, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def count_attempt(key: str, failure: bool) -> int:
    """Consecutive failed reviews for a ticket (or a set of files). A pass resets it."""
    d = _read_attempts()
    now = time.time()
    d = {k: v for k, v in d.items() if now - v.get("t", 0) < 86400}   # a day at most
    if not failure:
        d.pop(key, None)
        _save_attempts(d)
        return 0
    n = d.get(key, {}).get("n", 0) + 1
    d[key] = {"n": n, "t": now}
    _save_attempts(d)
    return n
