#!/usr/bin/env python3
"""
`verify_file` tiene que decir la verdad en las DOS direcciones.

Un falso positivo (error inventado) es el peor de los dos: el agente se pone a
"arreglar" codigo que esta bien, y el contrato le prohibe ignorar el
verificador. Los tres que habia:

  · `--module commonjs` fijo => TS1343 en `import.meta` de cualquier fichero
    ESM que compila perfectamente.
  · `paths` no se puede pasar por CLI => TS2307 en todo import con alias
    (`@core/*`), que es el estandar de facto en Nest.
  · sin TypeScript local, `npx tsc` cae en el paquete broma `tsc` de npm y su
    rc=1 se reportaba como fallo de compilacion.

Y un falso negativo es igual de grave al reves, asi que cada caso comprueba
tambien que los errores DE VERDAD siguen saliendo.

Correr: ./venv_v9/bin/python test_verify_tsconfig.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo raiz
import novus_mcp as M

fallos = []


def ok(cond, nombre, detalle=""):
    print(f"  {'✅' if cond else '❌'} {nombre}")
    if detalle:
        print(f"      {detalle}")
    if not cond:
        fallos.append(nombre)


def proyecto(ficheros: dict) -> str:
    raiz = tempfile.mkdtemp(prefix="novus-verify-test-")
    for rel, contenido in ficheros.items():
        destino = os.path.join(raiz, rel)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(destino, "w", encoding="utf-8") as f:
            f.write(contenido)
    return raiz


CFG_CLIENT = json.dumps({
    "compilerOptions": {"module": "ESNext", "moduleResolution": "bundler",
                        "jsx": "react-jsx", "strict": True},
    "include": ["src/client/**/*", "src/shared/**/*"],
    "exclude": ["node_modules", "dist"],
})
CFG_SERVER = json.dumps({
    "compilerOptions": {"module": "NodeNext", "moduleResolution": "NodeNext",
                        "strict": True},
    "include": ["src/server/**/*", "src/shared/**/*"],
    "exclude": ["node_modules", "dist"],
})

print("\n[1] El tsconfig que gobierna el fichero se elige por su RUTA")
# El reparto cliente/servidor con un solo package.json se hace asi, y notes-app no
# tiene tsconfig.json: coger uno fijo es coger el equivocado la mitad de las
# veces.
raiz = proyecto({
    "tsconfig.client.json": CFG_CLIENT,
    "tsconfig.server.json": CFG_SERVER,
    "src/server/repo.ts": "export const a = import.meta.url;\n",
    "src/client/ui.tsx": "export const b = 1;\n",
})
cfg_srv = M._tsconfig_para(os.path.join(raiz, "src/server/repo.ts"), raiz)
cfg_cli = M._tsconfig_para(os.path.join(raiz, "src/client/ui.tsx"), raiz)
ok(cfg_srv and os.path.basename(cfg_srv) == "tsconfig.server.json",
   "un fichero de src/server coge el tsconfig del servidor",
   f"-> {cfg_srv and os.path.basename(cfg_srv)}")
ok(cfg_cli and os.path.basename(cfg_cli) == "tsconfig.client.json",
   "un fichero de src/client coge el del cliente",
   f"-> {cfg_cli and os.path.basename(cfg_cli)}")
opts = M._tsconfig_options(cfg_srv)
ok(opts.get("module") == "NodeNext",
   "y de ahi sale el module real, no un commonjs inventado",
   f"module={opts.get('module')}")

print("\n[2] El glob de `include` no puede cruzar las barras")
# Con fnmatch, "src/client/**/*" casa con src/server/repo.ts, porque su `*`
# atraviesa los directorios. Seria elegir el tsconfig equivocado en silencio.
import re as _re

ok(not _re.match(M._ts_glob_a_regex("src/client/**/*"), "src/server/repo.ts"),
   "src/client/**/* NO casa con src/server/repo.ts")
ok(bool(_re.match(M._ts_glob_a_regex("src/client/**/*"), "src/client/a/b/c.ts")),
   "pero si con cualquier profundidad bajo src/client")
ok(bool(_re.match(M._ts_glob_a_regex("src/server"), "src/server/x.ts")),
   "un patron sin comodines es un directorio: incluye lo que hay debajo")

print("\n[3] `exclude` manda sobre `include`")
raiz2 = proyecto({
    "tsconfig.json": json.dumps({
        "compilerOptions": {"module": "ESNext"},
        "include": ["src/**/*"],
        "exclude": ["src/generado/**/*"],
    }),
    "src/a.ts": "export const a = 1;\n",
    "src/generado/b.ts": "export const b = 1;\n",
})
ok(M._tsconfig_para(os.path.join(raiz2, "src/a.ts"), raiz2) is not None,
   "un fichero incluido encuentra su tsconfig")
ok(M._tsconfig_para(os.path.join(raiz2, "src/generado/b.ts"), raiz2) is None,
   "un fichero excluido no lo reclama nadie")

print("\n[4] La cadena de `extends` se resuelve")
# En un monorepo o con @tsconfig/node20 el `module` vive en la base.
raiz3 = proyecto({
    "base/tsconfig.base.json": json.dumps({
        "compilerOptions": {"module": "NodeNext", "strict": True,
                            "target": "ES2020"},
    }),
    "tsconfig.json": json.dumps({
        "extends": "./base/tsconfig.base.json",
        "compilerOptions": {"target": "ES2022"},
    }),
    "src/a.ts": "export const a = 1;\n",
})
o3 = M._tsconfig_options(os.path.join(raiz3, "tsconfig.json"))
ok(o3.get("module") == "NodeNext", "hereda lo que solo declara la base",
   f"module={o3.get('module')}")
ok(o3.get("target") == "ES2022", "y el hijo gana donde pisa a la base",
   f"target={o3.get('target')}")

print("\n[5] Un tsconfig es JSONC, no JSON")
raiz4 = proyecto({
    "tsconfig.json": '''{
  // un comentario de linea
  "compilerOptions": {
    /* y uno de bloque */
    "module": "ESNext",
    "paths": { "@app/*": ["src/*"] },   // con coma final abajo
  },
}''',
})
o4 = M._tsconfig_options(os.path.join(raiz4, "tsconfig.json"))
ok(o4.get("module") == "ESNext",
   "sobrevive a comentarios y comas finales", f"module={o4.get('module')}")
raiz5 = proyecto({
    "tsconfig.json": json.dumps({
        "compilerOptions": {"module": "ESNext",
                            "comentario": "ver https://algo/x#y"},
    }),
})
o5 = M._tsconfig_options(os.path.join(raiz5, "tsconfig.json"))
ok(o5.get("comentario") == "ver https://algo/x#y",
   "un // DENTRO de una cadena no es un comentario",
   f"-> {o5.get('comentario')!r}")

print("\n[6] El puente vive dentro del proyecto y se borra")
raiz6 = proyecto({
    "tsconfig.json": json.dumps({"compilerOptions": {"module": "NodeNext"}}),
    "src/a.ts": "export const a = 1;\n",
})
os.makedirs(os.path.join(raiz6, "node_modules"), exist_ok=True)
fichero6 = os.path.join(raiz6, "src/a.ts")
puente = M._tsconfig_puente(fichero6, raiz6)
ok(puente is not None, "se genera un puente cuando hay tsconfig")
# El descubrimiento de @types parte del directorio del config y sube buscando
# node_modules/@types: desde /var/folders no encuentra nada y se pierde el
# namespace NodeJS en ficheros que compilan.
ok(puente and os.path.realpath(puente).startswith(os.path.realpath(raiz6)),
   "y vive DENTRO del proyecto, para que @types se resuelva igual que al compilar",
   f"-> {puente and os.path.relpath(puente, raiz6)}")
with open(puente, encoding="utf-8") as _f:
    contenido = json.load(_f)
ok(contenido.get("extends") == os.path.abspath(
       os.path.join(raiz6, "tsconfig.json")),
   "extiende el tsconfig del proyecto por ruta absoluta")
ok(contenido.get("files") == [os.path.abspath(fichero6)],
   "y acota la comprobacion a ese unico fichero")
ok(contenido["compilerOptions"].get("composite") is False,
   "apaga composite: un proyecto composite rechaza --noEmit (TS6304)")
M._run_verifier_sync(["true"], raiz6, puente)
ok(not os.path.exists(puente), "el runner lo borra tras ejecutar")
M._run_verifier_sync(["false"], raiz6, puente)
ok(True, "borrarlo dos veces no revienta")
# Sin tsconfig no hay puente: se sigue por flags sueltos.
raiz7 = proyecto({"src/a.ts": "export const a = 1;\n"})
ok(M._tsconfig_puente(os.path.join(raiz7, "src/a.ts"), raiz7) is None,
   "sin tsconfig no hay puente (se cae al respaldo por flags)")

print("\n[7] Integracion con el tsc de verdad")
_tsc = None
for _cand in tuple(x for x in (os.environ.get("NOVUS_TEST_NODE_MODULES", ""),) if x):
    if os.path.isfile(os.path.join(_cand, ".bin", "tsc")):
        _tsc = _cand
        break
if not _tsc:
    print("  ⏭️  omitido: no hay un TypeScript local a mano")
else:
    raiz8 = proyecto({
        # Con NodeNext, que un .ts sea ESM o CJS lo decide el `type` del
        # package.json mas cercano. Sin esto, `import.meta` da TS1470 y el
        # fixture estaria mintiendo, no el codigo.
        "package.json": json.dumps({"name": "fx", "type": "module"}),
        "tsconfig.json": json.dumps({
            # ESNext + bundler es el tandem real de un front con Vite (y el
            # de tsconfig.client.json de notes-app): admite `import.meta` y
            # alias sin extension. Con NodeNext habria que escribir
            # '@app/dep.js', y entonces el fixture probaria otra cosa.
            "compilerOptions": {"module": "ESNext",
                                "moduleResolution": "bundler",
                                "strict": True, "baseUrl": ".",
                                "paths": {"@app/*": ["src/*"]}},
            "include": ["src/**/*"],
        }),
        "src/dep.ts": "export const valor: number = 1;\n",
        # import.meta: lo que el commonjs fijo convertia en TS1343.
        # Alias @app/*: lo que no se puede pasar por CLI.
        "src/bien.ts": ("import { valor } from '@app/dep';\n"
                        "export const url = import.meta.url;\n"
                        "export const n: number = valor;\n"),
        "src/mal.ts": ("import { valor } from '@app/dep';\n"
                       "export const s: string = valor;\n"),
    })
    os.symlink(_tsc, os.path.join(raiz8, "node_modules"))

    def correr(rel):
        spec = M._verifier_for_typescript(os.path.join(raiz8, rel), raiz8)
        r = M._run_verifier_sync(spec["cmd"], raiz8, spec.get("cleanup"))
        salida = "" if isinstance(r, str) else (r.stdout or "") + (r.stderr or "")
        return (0 if isinstance(r, str) else r.returncode), salida

    rc_bien, out_bien = correr("src/bien.ts")
    ok(rc_bien == 0, "un fichero ESM con import.meta y alias COMPILA",
       out_bien.strip()[:160] or "sin errores")
    rc_mal, out_mal = correr("src/mal.ts")
    ok(rc_mal != 0 and "TS2322" in out_mal,
       "y un error de tipos de verdad sigue saliendo",
       out_mal.strip()[:160])

    # El respaldo por flags, sin tsconfig pero con tsc.
    raiz9 = proyecto({"src/mal.ts": 'export const n: number = "x";\n'})
    os.symlink(_tsc, os.path.join(raiz9, "node_modules"))
    spec9 = M._verifier_for_typescript(os.path.join(raiz9, "src/mal.ts"), raiz9)
    ok(spec9 is not None and "-p" not in spec9["cmd"],
       "sin tsconfig se verifica por flags, no por puente")
    r9 = M._run_verifier_sync(spec9["cmd"], raiz9, spec9.get("cleanup"))
    ok(not isinstance(r9, str) and r9.returncode != 0,
       "y tambien caza el error")

print("\n[8] Sin TypeScript de verdad: SKIP, no un fallo inventado")
_antes = dict(M._TSC_GLOBAL_OK)
try:
    raiz10 = proyecto({
        "tsconfig.json": json.dumps({"compilerOptions": {"module": "ESNext"}}),
        "src/a.ts": "export const a = 1;\n",
    })
    M._TSC_GLOBAL_OK[raiz10] = False
    spec10 = M._verifier_for_typescript(os.path.join(raiz10, "src/a.ts"), raiz10)
    ok(spec10 is None,
       "no se devuelve verificador, para que el flujo emita VERIFY_SKIP")
    restos = [f for f in os.listdir(raiz10) if f.startswith(".novus-verify-")]
    ok(not restos, "y el puente ya creado no se queda huerfano", f"restos={restos}")
    razon, detalle = M._verify_skip_diagnosis(".ts", raiz10)
    ok(razon == "verifier_not_installed" and "no es TypeScript" in detalle,
       "el motivo del skip nombra el paquete broma")
finally:
    M._TSC_GLOBAL_OK.clear()
    M._TSC_GLOBAL_OK.update(_antes)

print("\n[9] El `tsc` global de esta maquina")
real = M._tsc_global_es_typescript()
print(f"  ℹ️  npx --no-install tsc {'ES' if real else 'NO es'} TypeScript")
ver = shutil.which("tsc")
if ver:
    try:
        out = subprocess.run([ver, "--version"], capture_output=True,
                             text=True, timeout=20, check=False).stdout.strip()
        print(f"      tsc en PATH: {ver} -> {out[:60]!r}")
    except (OSError, subprocess.SubprocessError):
        pass

print("\n" + "=" * 60)
if fallos:
    print(f"❌ {len(fallos)} FALLOS")
    for f in fallos:
        print("  •", f)
    sys.exit(1)
print("✅ VERIFY_FILE DICE LA VERDAD EN LAS DOS DIRECCIONES")
