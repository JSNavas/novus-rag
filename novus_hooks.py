#!/usr/bin/env python3
"""
Instala el hook que re-indexa el RAG cuando un merge aterriza en la rama indexada.

POR QUE UN HOOK Y NO UN WATCHER
El indice describe LA RAMA COMMITEADA. Editar ficheros no lo desfasa (un
`git checkout` los deshace y nunca fueron la realidad de la rama); lo que lo
desfasa es que el tip de la rama se MUEVA. Y eso tiene un evento exacto en git,
asi que no hace falta sondear el disco.

POR QUE `post-merge`
No existe `post-push` en git (solo `pre-push`, que corre antes). El momento que
importa es cuando el contenido de la rama indexada cambia: un `git merge` o un
`git pull` — incluido el pull que trae un squash-merge hecho en GitHub.

POR QUE SYNC COMPLETO
Un merge cambia la estructura, y el grafo (arquitectura, comunidades,
dependencias) solo lo regenera `graphify`. Un `--smart-all` dejaria el codigo al
dia y el mapa viejo.

POR QUE UN HOOK GLOBAL Y NO UNO POR REPO
Esta maquina tiene `core.hooksPath` global, asi que git IGNORA `.git/hooks` en
todos los repos: un hook por proyecto no se dispararia nunca. Y ya que es uno
solo para todo, el hook no lleva el repo dentro: se pregunta en cada merge si
este proyecto y esta rama estan indexados, leyendo
~/.novus_rag_hashes.json. Resultado: funciona en cualquier repo sin instalar
nada por proyecto.
"""
import json
import os
import stat
import subprocess
import sys

MARCA = "# >>> novus-rag post-merge >>>"
FIN = "# <<< novus-rag post-merge <<<"
HASH_DB_PATH = os.path.expanduser("~/.novus_rag_hashes.json")

PLANTILLA = '''{marca}
# Re-indexa el RAG cuando un merge aterriza en una rama YA INDEXADA.
# Agnostico del repo: no lleva ningun proyecto dentro. En cada merge pregunta
# si este proyecto::rama esta en el indice y solo actua entonces.
# Instalar/quitar: python3 ~/NOVUS-STACK/novus_hooks.py install|uninstall
_novus_raiz="$(git rev-parse --show-toplevel 2>/dev/null)"
_novus_rama="$(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
if [ -n "$_novus_raiz" ] && [ -n "$_novus_rama" ] && [ "$_novus_rama" != "HEAD" ]; then
  _novus_proy="$(basename "$_novus_raiz")"
  # ¿Esta rama de este proyecto esta indexada? La clave del store de hashes es
  # "proyecto::rama". Si no esta, este repo no usa el RAG y no se hace nada.
  if {python} - "$_novus_proy::$_novus_rama" <<'NOVUS_EOF'
import json, os, sys
f = os.path.expanduser("~/.novus_rag_hashes.json")
try:
    with open(f) as fh:
        d = json.load(fh)
except Exception:
    sys.exit(1)
sys.exit(0 if isinstance(d, dict) and sys.argv[1] in d else 1)
NOVUS_EOF
  then
    _novus_lock="$(git rev-parse --git-dir)/novus-reindex.lock"
    # mkdir es atomico: un `pull` con varios merges, o dos terminales a la vez,
    # no lanzan dos indexados encima del mismo indice.
    if mkdir "$_novus_lock" 2>/dev/null; then
      _novus_log="$_novus_raiz/.novus-reindex.log"
      echo "🧠 [Novus] Merge en '$_novus_rama': re-indexando el RAG en segundo plano."
      echo "   Log: $_novus_log"
      (
        cd "$_novus_raiz" || exit 1
        {{
          echo "=== $(date) — re-index tras merge en $_novus_rama ==="
          # Antes era `novus-rag sync` entero, justificado en que un merge cambia
          # el grafo y `--smart-all` solo deja el codigo al dia. Cierto, pero
          # la respuesta era desproporcionada: en un monorepo son 90 minutos y
          # el 92% se va en la llamada de intent por fichero. Ahora se hacen
          # las dos mitades por separado: los ficheros cambiados (segundos) y
          # el grafo (minutos, sin una sola llamada al LLM para el AST).
          # Sin depender del shell del usuario: la CLI del repo directamente.
          {cli} update && {cli} graph 2>&1
          echo "=== fin ==="
        }} >> "$_novus_log" 2>&1
        rmdir "$_novus_lock" 2>/dev/null
      ) &
    else
      echo "⏭️  [Novus] Ya hay un re-indexado en marcha; este merge no lanza otro."
    fi
  fi
fi
{fin}
'''


def _git(args, cwd="."):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, check=False,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def hooks_dir(raiz="."):
    """El directorio de hooks EFECTIVO.

    `--git-path hooks` respeta `core.hooksPath`, que es lo que importa aqui:
    con hooksPath configurado, git ignora `.git/hooks` por completo y un hook
    escrito ahi no se dispara nunca. Es exactamente el fallo que tenia la
    primera version de esto.
    """
    d = _git(["rev-parse", "--git-path", "hooks"], raiz)
    if not d:
        return None
    return d if os.path.isabs(d) else os.path.join(raiz, d)


def es_global(raiz="."):
    return bool(_git(["config", "--get", "core.hooksPath"], raiz))


def ramas_indexadas():
    """Las claves proyecto::rama del store de hashes, para informar al instalar."""
    try:
        with open(HASH_DB_PATH, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    return sorted(k for k in d if isinstance(d, dict) and "::" in k)


def instalar(raiz=".", silencioso=False):
    """Escribe o actualiza el bloque en el post-merge efectivo.

    Devuelve (ok, mensaje). No lanza: fallar instalando el hook no debe tumbar
    nada de lo que lo llame.
    """
    destino_dir = hooks_dir(raiz)
    if not destino_dir:
        return False, "no es un repo git: sin hook"
    try:
        os.makedirs(destino_dir, exist_ok=True)
    except OSError as e:
        return False, f"no se pudo crear {destino_dir}: {e}"

    destino = os.path.join(destino_dir, "post-merge")
    cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "novus-rag")
    bloque = PLANTILLA.format(marca=MARCA, fin=FIN, python=sys.executable, cli=f'"{cli}"')

    previo = ""
    if os.path.exists(destino):
        try:
            with open(destino, encoding="utf-8", errors="ignore") as f:
                previo = f.read()
        except OSError as e:
            return False, f"no se pudo leer el hook existente: {e}"

    if MARCA in previo and FIN in previo:
        # Se reemplaza SOLO nuestro bloque: un hook que ya tengas para otra
        # cosa se respeta, y por eso el bloque va delimitado.
        ini = previo.index(MARCA)
        fin_i = previo.index(FIN) + len(FIN)
        nuevo = previo[:ini] + bloque.rstrip("\n") + previo[fin_i:]
        accion = "actualizado"
    elif previo.strip():
        nuevo = previo.rstrip("\n") + "\n\n" + bloque
        accion = "añadido a tu post-merge existente"
    else:
        nuevo = "#!/bin/sh\n" + bloque
        accion = "instalado"

    if nuevo == previo:
        return True, "ya estaba al día"

    try:
        with open(destino, "w", encoding="utf-8") as f:
            f.write(nuevo)
        st = os.stat(destino)
        os.chmod(destino, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError as e:
        return False, f"no se pudo escribir el hook: {e}"

    if not silencioso:
        ambito = ("GLOBAL (core.hooksPath) — vale para todos tus repos"
                  if es_global(raiz) else f"solo este repo ({destino_dir})")
        print(f"🪝 [Hook] post-merge {accion} en {destino}")
        print(f"   Ámbito: {ambito}")
        indexadas = ramas_indexadas()
        if indexadas:
            print(f"   Actuará en estas ramas ya indexadas ({len(indexadas)}):")
            for k in indexadas[:10]:
                print(f"     · {k}")
            if len(indexadas) > 10:
                print(f"     · … y {len(indexadas) - 10} más")
        else:
            print("   Todavía no hay ramas indexadas: no hará nada hasta que haya.")
        print("   En cualquier otro repo o rama no indexada, no hace nada.")
    return True, accion


def desinstalar(raiz="."):
    destino_dir = hooks_dir(raiz)
    if not destino_dir:
        return False, "no es un repo git"
    destino = os.path.join(destino_dir, "post-merge")
    if not os.path.exists(destino):
        return True, "no había hook"
    with open(destino, encoding="utf-8", errors="ignore") as f:
        previo = f.read()
    if MARCA not in previo:
        return True, "el post-merge no es nuestro: no se toca"
    ini = previo.index(MARCA)
    fin_i = previo.index(FIN) + len(FIN)
    resto = (previo[:ini] + previo[fin_i:]).strip()
    if resto in ("", "#!/bin/sh"):
        os.remove(destino)
        return True, f"hook eliminado ({destino})"
    with open(destino, "w", encoding="utf-8") as f:
        f.write(resto + "\n")
    return True, "bloque eliminado, el resto de tu hook se conserva"


if __name__ == "__main__":
    accion = sys.argv[1] if len(sys.argv) > 1 else "install"
    if accion in ("uninstall", "remove"):
        ok, msg = desinstalar()
    elif accion == "status":
        d = hooks_dir()
        destino = os.path.join(d, "post-merge") if d else None
        puesto = False
        if destino and os.path.exists(destino):
            with open(destino, encoding="utf-8", errors="ignore") as fh:
                puesto = MARCA in fh.read()
        print(f"hooks dir: {d}")
        print(f"global:    {es_global()}")
        print(f"instalado: {'sí' if puesto else 'no'}")
        print(f"ramas indexadas: {', '.join(ramas_indexadas()) or 'ninguna'}")
        sys.exit(0)
    else:
        ok, msg = instalar()
    print(("✅ " if ok else "⚠️  ") + msg)
    sys.exit(0 if ok else 1)
