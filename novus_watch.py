#!/usr/bin/env python3
"""
Watcher del proyecto: re-indexa incremental cuando cambia un fichero.

Por que no el `-w` de repomix: `novus-rag update` (--smart-all) NO lee el
repomix-output.xml, recorre el disco y compara hashes contra LanceDB. Repackear
el XML en cada cambio no dispararia el indexador ni actualizaria el grafo, asi
que el watch de repomix no cierra el bucle. Lo que falta es un watcher que
llame al indexador, y es esto.

Reutiliza should_ignore()/prune_walk_dirs() del indexador a proposito: lo que
el watcher vigila es EXACTAMENTE lo que el indexador indexa. Si divergieran,
volveriamos al bug de los 194k chunks de venv, que nacio justo de tener dos
listas de exclusion distintas.

Uso:  novus-watch [--debounce SEGUNDOS] [--intervalo SEGUNDOS] [--once]
"""
import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from index_project import prune_walk_dirs, should_ignore

import novus_config as _cfg
PYTHON = _cfg.python_exe()
INDEXER = _cfg.indexer_path()


def firmas(raiz="."):
    """{ruta: (mtime, size)} de los ficheros que el indexador considera suyos."""
    out = {}
    for dirpath, dirs, files in os.walk(raiz):
        dirs[:] = prune_walk_dirs(dirs)
        for nombre in files:
            ruta = os.path.join(dirpath, nombre)
            rel = os.path.relpath(ruta, raiz)
            if should_ignore(rel):
                continue
            try:
                st = os.stat(ruta)
            except OSError:
                continue
            out[rel] = (st.st_mtime, st.st_size)
    return out


def diferencias(antes, ahora):
    nuevos = sorted(set(ahora) - set(antes))
    borrados = sorted(set(antes) - set(ahora))
    tocados = sorted(r for r in set(antes) & set(ahora) if antes[r] != ahora[r])
    return nuevos, borrados, tocados


def reindexar():
    print("🧠 [Watch] Re-indexando incremental...", flush=True)
    r = subprocess.run([PYTHON, INDEXER, "--smart-all"], check=False)
    if r.returncode != 0:
        print(f"⚠️  [Watch] El indexador salio con codigo {r.returncode}. "
              f"El indice puede estar a medias: corre `novus-rag sync` si persiste.",
              flush=True)
    return r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--debounce", type=float, default=2.5,
                    help="segundos de calma antes de re-indexar (default 2.5)")
    ap.add_argument("--intervalo", type=float, default=1.5,
                    help="segundos entre sondeos del disco (default 1.5)")
    ap.add_argument("--once", action="store_true",
                    help="re-indexa el primer cambio y sale (para probarlo)")
    args = ap.parse_args()

    proyecto = os.path.basename(os.getcwd())
    estado = firmas()
    print(f"👁️  [Watch] {proyecto}: {len(estado)} ficheros vigilados "
          f"(sondeo {args.intervalo}s, debounce {args.debounce}s). Ctrl-C para salir.",
          flush=True)

    pendiente_desde = None
    pendientes: set[str] = set()
    try:
        while True:
            time.sleep(args.intervalo)
            ahora = firmas()
            nuevos, borrados, tocados = diferencias(estado, ahora)
            estado = ahora

            if nuevos or borrados or tocados:
                for r in nuevos:
                    pendientes.add(f"+ {r}")
                for r in borrados:
                    pendientes.add(f"- {r}")
                for r in tocados:
                    pendientes.add(f"~ {r}")
                # Cada cambio reinicia la cuenta: durante un guardado masivo
                # (un format-on-save, un git checkout) no queremos N indexados.
                pendiente_desde = time.monotonic()
                continue

            if pendiente_desde is None:
                continue
            if time.monotonic() - pendiente_desde < args.debounce:
                continue

            muestra = sorted(pendientes)
            print(f"\n📝 [Watch] {len(muestra)} cambio(s):", flush=True)
            for linea in muestra[:12]:
                print(f"     {linea}", flush=True)
            if len(muestra) > 12:
                print(f"     ... y {len(muestra) - 12} mas", flush=True)

            reindexar()
            # El indexado toca mtimes propios (caches, hashes); re-leer el
            # estado DESPUES evita dispararse a si mismo en bucle.
            estado = firmas()
            pendientes.clear()
            pendiente_desde = None
            if args.once:
                return 0
            print("👁️  [Watch] A la espera.", flush=True)
    except KeyboardInterrupt:
        print("\n👋 [Watch] Detenido.", flush=True)
        return 0


if __name__ == "__main__":
    sys.exit(main())
