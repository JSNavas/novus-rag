"""Regression with the user's REAL tasks, stored outside the repo.

The cases live in `~/.novus-rag/casos_reales.json` (or `NOVUS_EVAL_CASOS`): they are tasks
from each user's projects and are not versioned. Each case:
  {"id", "grupo", "projects": [...], "task": "...", "esperados": [{"project", "fichero"}]}
An expectation is met if `fichero` appears among the first 12 candidates of its project
or in the guide (propagation map, where each concept lives…). Without the file, nothing runs.

Usage:  .venv/bin/python test/eval_local_cases.py [grupo|id ...]
Rule: no resolve_symbol change is accepted if even one of these cases goes down.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import novus_mcp as n  # noqa: E402
import task_resolver as tr  # noqa: E402


def main(filtros: list[str]) -> int:
    ruta = os.path.expanduser(os.environ.get("NOVUS_EVAL_CASOS") or "~/.novus-rag/casos_reales.json")
    if not os.path.exists(ruta):
        print(f"Sin casos locales ({ruta}): nada que evaluar.")
        return 0
    casos = json.load(open(ruta, encoding="utf-8"))
    t = n._get_table()
    ok_total, fallos = 0, []
    for c in casos:
        if filtros and not any(f in (c["id"], c.get("grupo")) for f in filtros):
            continue
        r = tr.resolve_symbol(t, c["projects"], c["task"])
        guia = None
        res = []
        for e in c["esperados"]:
            cands = r["por_proyecto"].get(e["project"], {}).get("cands", [])
            hit = any(e["fichero"].lower() in x["path"].lower() for x in cands[:12])
            if not hit and e["project"] in r["por_proyecto"]:
                if guia is None:
                    prim = r["orden"][0] if r["orden"] else e["project"]
                    guia = tr.sections(t, r, prim, c["projects"], c["task"]).lower()
                hit = e["fichero"].lower() in guia
            res.append(hit)
        state = "✅" if all(res) else ("⚠️" if any(res) else "❌")
        if all(res):
            ok_total += 1
        else:
            fallos.append(c["id"])
        print(f"{state} [{c.get('grupo', '-')}] {c['id']}: "
              + ", ".join(f"{e['fichero']}={'ok' if h else 'NO'}" for e, h in zip(c["esperados"], res)))
    total = ok_total + len(fallos)
    print(f"\n{ok_total}/{total} casos completos" + (f" — fallan: {', '.join(fallos)}" if fallos else ""))
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
