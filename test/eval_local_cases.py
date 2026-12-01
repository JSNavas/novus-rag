"""Regresión con tareas REALES del usuario, guardadas fuera del repo.

Los casos viven en `~/.novus-rag/casos_reales.json` (o `NOVUS_EVAL_CASOS`): son tareas de
los proyectos de cada usuario y no se versionan. Cada caso:
  {"id", "grupo", "projects": [...], "task": "...", "esperados": [{"project", "fichero"}]}
Un esperado se cumple si `fichero` aparece entre los 12 primeros candidatos de su proyecto
o en la guía (mapa de propagación, dónde vive cada concepto…). Sin el fichero, no corre nada.

Uso:  ./venv_v9/bin/python test/eval_local_cases.py [grupo|id ...]
Regla: ningún cambio del resolver se da por bueno si baja uno solo de estos casos.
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
        r = tr.resolver(t, c["projects"], c["task"])
        guia = None
        res = []
        for e in c["esperados"]:
            cands = r["por_proyecto"].get(e["project"], {}).get("cands", [])
            hit = any(e["fichero"].lower() in x["path"].lower() for x in cands[:12])
            if not hit and e["project"] in r["por_proyecto"]:
                if guia is None:
                    prim = r["orden"][0] if r["orden"] else e["project"]
                    guia = tr.secciones(t, r, prim, c["projects"], c["task"]).lower()
                hit = e["fichero"].lower() in guia
            res.append(hit)
        estado = "✅" if all(res) else ("⚠️" if any(res) else "❌")
        if all(res):
            ok_total += 1
        else:
            fallos.append(c["id"])
        print(f"{estado} [{c.get('grupo', '-')}] {c['id']}: "
              + ", ".join(f"{e['fichero']}={'ok' if h else 'NO'}" for e, h in zip(c["esperados"], res)))
    total = ok_total + len(fallos)
    print(f"\n{ok_total}/{total} casos completos" + (f" — fallan: {', '.join(fallos)}" if fallos else ""))
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
