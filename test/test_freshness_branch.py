#!/usr/bin/env python3
"""
La frescura se mide contra LA RAMA COMMITEADA, no contra el arbol de trabajo.

Es la decision de diseno que ordena el fix 3, y estos casos son los que la
definen. Usa repos git reales porque todo el mecanismo es `git rev-parse` y
`git diff`: con mocks no se probaria nada.
"""
import hashlib
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo raiz
import novus_mcp as M
from novus_mcp import _validate_answer_files

fallos = []


def git(raiz, *args):
    return subprocess.run(["git", *args], cwd=raiz, check=True,
                          capture_output=True, text=True).stdout.strip()


def repo(contenido="v1\n"):
    """Un repo con un commit y a.ts dentro. Devuelve (raiz, sha)."""
    raiz = tempfile.mkdtemp(prefix="t_fresh-")
    git(raiz, "init", "-q")
    git(raiz, "config", "user.email", "t@t")
    git(raiz, "config", "user.name", "t")
    with open(os.path.join(raiz, "a.ts"), "w") as f:
        f.write(contenido)
    git(raiz, "add", "-A")
    git(raiz, "commit", "-qm", "inicial")
    return raiz, git(raiz, "rev-parse", "HEAD")


def chunk(sha, rama="main", path="a.ts", contenido="v1\n"):
    return {"path": path, "project": "proy", "branch": rama,
            "indexed_at": "2020-01-01T00:00:00", "commit_sha": sha,
            "file_hash": hashlib.md5(contenido.encode()).hexdigest()}


def caso(nombre, results, raiz, rama, *, esp_stale=0, esp_rama=0, esp_mod=0):
    stale, unchecked, otra, mod, motivo = _validate_answer_files(
        results, raiz, owner_project="proy", owner_branch=rama)
    ok = (len(stale) == esp_stale and len(otra) == esp_rama
          and len(mod) == esp_mod and not unchecked)
    print(f"  {'✅' if ok else '❌'} {nombre}")
    print(f"      stale={len(stale)} otra_rama={len(otra)} modificados={mod} "
          f"motivo={'commit' if motivo else '-'}")
    if not ok:
        fallos.append(f"{nombre}: esperaba stale={esp_stale} rama={esp_rama} "
                      f"mod={esp_mod}; obtuve stale={len(stale)} "
                      f"rama={len(otra)} mod={len(mod)} unchecked={unchecked}")


print("\n[1] EL CASO CENTRAL: 20 ficheros editados sin commitear en la rama indexada")
raiz, sha = repo()
rama = git(raiz, "rev-parse", "--abbrev-ref", "HEAD")
for i in range(20):
    with open(os.path.join(raiz, f"f{i}.ts"), "w") as f:
        f.write("editado sin commitear\n")
git(raiz, "add", "-A")   # staged pero sin commit: sigue siendo borrador
with open(os.path.join(raiz, "a.ts"), "w") as f:
    f.write("tambien editado\n")
caso("responde igual: el commit no se movio, son borradores",
     [chunk(sha, rama)], raiz, rama, esp_stale=0, esp_mod=1)

print("\n[2] git checkout a esos cambios: vuelve a estar limpio")
git(raiz, "checkout", "--", ".")
git(raiz, "reset", "-q")
caso("nada que avisar, el indice nunca estuvo mal",
     [chunk(sha, rama)], raiz, rama, esp_stale=0, esp_mod=0)

print("\n[3] MERGE a la rama indexada: la realidad commiteada cambio")
raiz2, sha2 = repo()
rama2 = git(raiz2, "rev-parse", "--abbrev-ref", "HEAD")
git(raiz2, "checkout", "-qb", "feature")
with open(os.path.join(raiz2, "b.ts"), "w") as f:
    f.write("de la feature\n")
git(raiz2, "add", "-A")
git(raiz2, "commit", "-qm", "feature")
git(raiz2, "checkout", "-q", rama2)
git(raiz2, "merge", "-q", "feature", "-m", "merge")
caso("RECHAZA: el tip se movio y el indice describe el commit viejo",
     [chunk(sha2, rama2)], raiz2, rama2, esp_stale=1)

print("\n[4] Un commit local en la rama indexada, sin pushear")
raiz3, sha3 = repo()
rama3 = git(raiz3, "rev-parse", "--abbrev-ref", "HEAD")
with open(os.path.join(raiz3, "a.ts"), "w") as f:
    f.write("v2\n")
git(raiz3, "add", "-A")
git(raiz3, "commit", "-qm", "local")
caso("RECHAZA: commitear ES mover la rama (referencia = tip local)",
     [chunk(sha3, rama3)], raiz3, rama3, esp_stale=1)

print("\n[5] Trabajando en otra rama: el indice describe la indexada")
raiz4, sha4 = repo()
rama4 = git(raiz4, "rev-parse", "--abbrev-ref", "HEAD")
git(raiz4, "checkout", "-qb", "feature-x")
caso("responde, avisando de que habla de la rama indexada",
     [chunk(sha4, rama4)], raiz4, "feature-x", esp_rama=1)

print("\n[6] Indice viejo sin commit_sha: respaldo por hash del disco")
raiz5, _ = repo()
rama5 = git(raiz5, "rev-parse", "--abbrev-ref", "HEAD")
with open(os.path.join(raiz5, "a.ts"), "w") as f:
    f.write("cambiado en disco\n")
c = chunk("", rama5)          # sin commit_sha, como los chunks pre-migracion
c["indexed_at"] = "2020-01-01T00:00:00"
caso("cae al chequeo de siempre y detecta el cambio",
     [c], raiz5, rama5, esp_stale=1)

print("\n[7] Sin git (un directorio cualquiera)")
raiz6 = tempfile.mkdtemp(prefix="t_nogit-")
with open(os.path.join(raiz6, "a.ts"), "w") as f:
    f.write("v1\n")
caso("no se inventa un veredicto: valida por hash y coincide",
     [chunk("deadbeef", "main")], raiz6, "main", esp_stale=0)


# Casos 8-10: los fast-path (conventions, business) devuelven pseudo-documentos
# que `_validate_answer_files` salta por diseno (`_FRESHNESS_SKIP`), asi que ahi
# no quedaba NADA que validar y respondian con el indice desfasado. Lo encontro
# una prueba de punta a punta: con el tip movido, `analyze_feature` seguia
# emitiendo su seccion CONVENTIONS. `_rama_se_movio()` valida sin mirar paths.
def caso_rama(nombre, rows, raiz, rama, *, espera_motivo, cwd_proj="p"):
    motivo = M._rama_se_movio(rows, raiz, rama, cwd_proj)
    ok = bool(motivo) == espera_motivo
    print(f"  {'✅' if ok else '❌'} {nombre}")
    print(f"      motivo={(motivo[0][:8] + ' -> ' + motivo[1][:8]) if motivo else '-'}")
    if not ok:
        fallos.append(nombre)


def pseudo(sha, rama="main", path="project-conventions"):
    """Una fila de fast-path: su path NO es un fichero del proyecto."""
    return {"path": path, "project": "p", "branch": rama,
            "indexed_at": "2026-01-01T00:00:00", "file_hash": "",
            "commit_sha": sha}


print("\n[8] Fast-path con el tip movido (el bug que encontro el E2E)")
raiz7, sha7 = repo()
rama7 = git(raiz7, "rev-parse", "--abbrev-ref", "HEAD")
with open(os.path.join(raiz7, "a.ts"), "w") as f:
    f.write("v2\n")
git(raiz7, "commit", "-qam", "mueve el tip")
# Confirmado: por paths, no hay nada que validar — de ahi el falso verde.
_st, _un, _ot, _mo, _mc = M._validate_answer_files(
    [pseudo(sha7, rama7)], raiz7, "p", rama7)
if (_st, _mc) != ([], None):
    fallos.append("el pseudo-path no deberia validarse por fichero")
caso_rama("RECHAZA aunque el path sea un pseudo-documento",
          [pseudo(sha7, rama7)], raiz7, rama7, espera_motivo=True)

print("\n[8-bis] Pedir OTRO proyecto desde otro repo no es un desfase")
# Lo reporto el usuario: pidiendo `notes-app` desde el repo `monorepo`, el
# chequeo comparaba el commit_sha indexado de notes-app contra el HEAD de
# monorepo —dos repos distintos, que no coinciden nunca— y rechazaba una
# respuesta fresca. Y como analyze_feature lanza una subquery `conventions`,
# el rechazo se llevaba la macro entera: `projects=` quedaba inservible desde
# cualquier sitio que no fuera el propio proyecto.
# NO VERIFICABLE NO ES DESFASADO: solo se puede comprobar contra el repo que
# tenemos delante.
_otro = pseudo(sha7, rama7)          # fila del proyecto 'p'
_otro["project"] = "otro-proyecto"
caso_rama("no se compara el SHA de otro proyecto contra este repo",
          [_otro], raiz7, rama7, espera_motivo=False)
# Y la rama tambien tiene que ser la de aqui.
_otra_rama = pseudo(sha7, "una-rama-que-no-es-la-mia")
caso_rama("ni el de otra rama",
          [_otra_rama], raiz7, rama7, espera_motivo=False)
# Pero lo del proyecto de este cwd se sigue comprobando: ese es el caso que
# el portero existe para cazar.
caso_rama("y lo propio SI se sigue comprobando",
          [pseudo(sha7, rama7)], raiz7, rama7, espera_motivo=True)

print("\n[9] Fast-path con el tip quieto")
raiz8, sha8 = repo()
rama8 = git(raiz8, "rev-parse", "--abbrev-ref", "HEAD")
caso_rama("responde: el commit indexado sigue siendo el tip",
          [pseudo(sha8, rama8)], raiz8, rama8, espera_motivo=False)

print("\n[10] Fast-path sobre un indice viejo sin commit_sha")
caso_rama("no se inventa un veredicto: sin commit_sha no decide",
          [pseudo("", rama8)], raiz8, rama8, espera_motivo=False)

print("\n" + "=" * 60)
if fallos:
    print(f"❌ {len(fallos)} FALLOS")
    for f in fallos:
        print("  •", f)
    sys.exit(1)
print("✅ LOS 13 CASOS DE FRESCURA PASAN")
