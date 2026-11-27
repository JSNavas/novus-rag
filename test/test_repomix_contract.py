#!/usr/bin/env python3
"""
Verifica el contrato implicito entre repomix y el indexador.

Por que existe: el indexador NO lee los ficheros del disco en el sync total,
lee el `repomix-output.xml` ("fuente unica de verdad") y lo parsea con una
regex. Todo `path:line` que el RAG publica sale de ahi. Repomix no versiona
ese formato ni lo cubre con tests publicos, asi que un cambio de indentacion,
de escapado o del salto de linea de apertura en un release menor nos
desplazaria TODOS los numeros de linea sin lanzar ni un error.

Ya paso una vez: el \n que repomix pone tras <file path="..."> desplazo
124 de 124 chunks de notes-app.

CORRER ESTE TEST ANTES DE CADA SUBIDA DE VERSION DE REPOMIX.

Usa el repomix realmente instalado, no un XML de muestra: el objetivo es
cazar la diferencia entre lo que asumimos y lo que la herramienta emite hoy.
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo raiz
from index_project import parse_repomix_xml

# Cada caso es (ruta, contenido-en-disco). Son los casos que pueden torcer el
# formato: caracteres que XML tiene que escapar, el propio tag de cierre dentro
# de una cadena, ficheros sin salto final, indentacion profunda y no-ASCII.
CASOS = {
    "src/plain.ts": (
        "export const A = 1;\n"
        "export const B = 2;\n"
        "export const MARCA_PLAIN = 3;\n"
    ),
    "src/xml_chars.ts": (
        "// < > & \" ' en un comentario\n"
        "const cmp = (a: number, b: number) => a < b && b > 0;\n"
        "const MARCA_XML = '<tag attr=\"x\">&amp;</tag>';\n"
    ),
    "src/closing_tag.ts": (
        "// contiene el tag de cierre de repomix dentro de una cadena:\n"
        "const s = \"</file>\";\n"
        "const MARCA_CIERRE = 1;\n"
    ),
    "src/no_trailing_nl.ts": (
        "const a = 1;\n"
        "const MARCA_SIN_NL = 2;"  # sin \n final, a proposito
    ),
    "src/deep.py": (
        "class A:\n"
        "    def m(self):\n"
        "        if True:\n"
        "            MARCA_PROFUNDA = 1\n"
        "            return MARCA_PROFUNDA\n"
    ),
    "src/unicode.py": (
        "# acentos: cañón, señal, ümlaut, 日本語\n"
        "MARCA_UNICODE = 'ñ'\n"
    ),
}


def construir_proyecto(raiz):
    for ruta, contenido in CASOS.items():
        destino = os.path.join(raiz, ruta)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(destino, "w", encoding="utf-8") as f:
            f.write(contenido)
    # repomix respeta .gitignore; un repo sin git usa solo sus defaults.
    with open(os.path.join(raiz, "package.json"), "w") as f:
        f.write('{"name":"fixture","version":"1.0.0"}\n')


def version_repomix():
    try:
        r = subprocess.run(["repomix", "--version"], check=False,
                           capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError) as e:
        return f"no disponible ({e})"


def main():
    if shutil.which("repomix") is None:
        print("❌ repomix no esta instalado: el contrato no se puede verificar.")
        return 1

    ver = version_repomix()
    print(f"🔎 Verificando el contrato contra repomix {ver}\n")

    fallos = []
    avisos = []
    with tempfile.TemporaryDirectory(prefix="novus-repomix-") as raiz:
        construir_proyecto(raiz)
        salida = os.path.join(raiz, "repomix-output.xml")
        r = subprocess.run(
            ["repomix", ".", "--style", "xml", "--output", "repomix-output.xml"],
            cwd=raiz, capture_output=True, text=True, timeout=300, check=False,
        )
        if r.returncode != 0 or not os.path.exists(salida):
            print(f"❌ repomix fallo (rc={r.returncode}):\n{r.stderr[-2000:]}")
            return 1

        parseado = dict(parse_repomix_xml(salida))

        # ── 1. Todos los ficheros aparecen ───────────────────────────────────
        for ruta in CASOS:
            if ruta not in parseado:
                fallos.append(f"{ruta}: no aparece en el XML parseado "
                              f"(claves: {sorted(parseado)})")

        # ── 2. El contenido parseado es IDENTICO al del disco ────────────────
        # Es la asercion que de verdad importa: si es identico, cada offset y
        # cada numero de linea que calcule el indexador es el del fichero real.
        for ruta, esperado in CASOS.items():
            obtenido = parseado.get(ruta)
            if obtenido is None:
                continue
            if obtenido == esperado:
                continue
            # No es identico: afecta a los numeros de linea, o solo al final?
            if obtenido.rstrip("\n") == esperado.rstrip("\n"):
                # Tolerado: repomix garantiza un \n antes de </file>, asi que un
                # fichero que no termina en salto gana uno. No mueve ninguna
                # linea, y el hash se calcula del disco (no del XML) siempre que
                # el fichero exista. Se reporta para que quede a la vista.
                avisos.append(
                    f"{ruta}: difiere solo en el salto final "
                    f"(disco {esperado.count(chr(10))} \\n, "
                    f"xml {obtenido.count(chr(10))} \\n) — tolerado, "
                    f"no desplaza lineas")
            else:
                fallos.append(
                    f"{ruta}: CONTENIDO DISTINTO — desplaza `path:line`.\n"
                    f"      disco: {esperado[:90]!r}\n"
                    f"      xml:   {obtenido[:90]!r}")

        # ── 3. Las MARCAS caen en la linea correcta ──────────────────────────
        # Lo mismo visto como lo ve el agente: numero de linea 1-indexado.
        for ruta, esperado in CASOS.items():
            obtenido = parseado.get(ruta)
            if obtenido is None:
                continue
            lineas_disco = [i for i, l in enumerate(esperado.splitlines(), 1)
                            if "MARCA_" in l]
            lineas_xml = [i for i, l in enumerate(obtenido.splitlines(), 1)
                          if "MARCA_" in l]
            if lineas_xml != lineas_disco:
                fallos.append(
                    f"{ruta}: las marcas estan en las lineas {lineas_disco} del "
                    f"disco pero en {lineas_xml or 'ninguna'} del XML "
                    f"→ el agente abriria la linea equivocada")

    print(f"📄 Ficheros en el fixture: {len(CASOS)}")
    print(f"📄 Ficheros parseados:     {len(parseado)}\n")

    if avisos:
        print(f"⚠️  {len(avisos)} diferencia(s) tolerada(s):")
        for a in avisos:
            print(f"  • {a}")
        print()

    if fallos:
        print(f"❌ {len(fallos)} FALLO(S) DE CONTRATO con repomix {ver}:\n")
        for f in fallos:
            print(f"  • {f}")
        print("\n   No subas la version de repomix hasta ajustar "
              "parse_repomix_xml() en index_project.py.")
        return 1

    print(f"✅ CONTRATO OK con repomix {ver} — contenido identico al disco y "
          f"`path:line` alineado en los {len(CASOS)} casos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
