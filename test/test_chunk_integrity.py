import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""
Test de integridad de chunks del indexer (extract_all_chunks).

Garantiza que NINGÚN chunk de código quede truncado a mitad de
instrucción. Regresión que cubre: el bug donde una clase grande se
indexaba truncada a CODE_CHUNK_MAX_CHARS partiendo métodos a mitad
de palabra (ej. `posPlayers.slice(c`).

Reglas verificadas:
  1. Ningún chunk excede CODE_CHUNK_MAX_CHARS (salvo overhead del
     header "[parte N/M]\n" que es de unas pocas decenas de chars).
  2. Una clase/método que NO entra completo en el límite NO se trunca:
     o se omite el chunk de clase (quedan los métodos), o se parte
     por LÍNEAS completas con header [parte N/M].
  3. Ningún chunk parte una línea de código a mitad: la última línea
     no vacía de cada chunk debe estar completa (no termina en un
     identificador cortado tipo `slice(c`).
  4. Sintético: una clase con un método > límite se parte sin perder
     código y sin cortar líneas.

Uso:
  python test/test_chunk_integrity.py
  python test/test_chunk_integrity.py /ruta/al/proyecto
"""
import importlib.util
import os
import sys

_INDEXER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "index_project.py")


def _load_indexer():
    spec = importlib.util.spec_from_file_location("idx", _INDEXER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _strip_part_header(text: str) -> str:
    """Quita el header '[parte N/M]\\n' o 'FILE: ...\\n' si está presente."""
    if text.startswith("[parte ") or text.startswith("FILE:"):
        nl = text.find("\n")
        return text[nl + 1:] if nl != -1 else text
    return text


def _last_nonempty_line(text: str) -> str:
    for line in reversed(text.split("\n")):
        if line.strip():
            return line
    return ""


def _looks_truncated_midline(text: str) -> bool:
    """Heurística: la última línea no vacía termina en un carácter que
    sugiere corte a mitad de identificador/llamada. Un final legítimo
    de código termina en } ) ; , o un literal/comentario. Un corte a
    mitad típico deja algo como `posPlayers.slice(c` o `String(p.position`."""
    last = _last_nonempty_line(text).rstrip()
    if not last:
        return False
    # Finales legítimos comunes en TS/JS/PY
    if last[-1] in "});,:.\"'`/*>=]":
        return False
    if last.endswith("=>") or last.endswith("({") or last.endswith("[") or last.endswith("{"):
        return False
    # Termina en letra/dígito/_ → posible identificador cortado.
    # Excepción: palabras clave de cierre o declaración no son corte.
    if last[-1].isalnum() or last[-1] == "_":
        # Si la línea está balanceada en paréntesis, probablemente es
        # un final de expresión legítimo (ej. `return allowed`).
        if last.count("(") == last.count(")") and last.count("[") == last.count("]"):
            return False
        return True
    return False


def check_file(mod, rel_path: str, content: str, lang: str) -> list[str]:
    """Devuelve lista de errores encontrados (vacía = OK)."""
    errors: list[str] = []
    limit = mod.CODE_CHUNK_MAX_CHARS
    res = mod.extract_all_chunks(rel_path, content, lang)
    chunks = res["chunks"]

    if not chunks:
        errors.append(f"{rel_path}: 0 chunks generados")
        return errors

    for i, c in enumerate(chunks):
        txt = c["text"]
        is_part = txt.startswith("[parte ")
        # Regla 1: tamaño. Tolerancia para el header [parte N/M].
        max_allowed = limit + (40 if is_part else 0)
        if len(txt) > max_allowed:
            errors.append(
                f"{rel_path}: chunk #{i} excede el límite "
                f"({len(txt)} > {max_allowed}) line={c['line']}"
            )
        # Regla 3: no partir línea a mitad. Solo aplica a sub-chunks
        # [parte N/M] que NO son el último (el último termina natural).
        if is_part:
            body = _strip_part_header(txt)
            # Detectar "X/M" para saber si es el último
            try:
                frag = txt.split("]", 1)[0]  # "[parte 2/5"
                n, m = frag.replace("[parte ", "").split("/")
                is_last = int(n) == int(m)
            except Exception:
                is_last = False
            if not is_last and _looks_truncated_midline(body):
                errors.append(
                    f"{rel_path}: sub-chunk #{i} corta una línea a mitad: "
                    f"...{_last_nonempty_line(body)[-40:]!r}"
                )
    return errors


def test_real_project(project_root: str, mod) -> tuple[int, list[str]]:
    """Recorre los .ts/.js/.py del proyecto y valida cada uno."""
    lang_map = {".ts": "typescript", ".tsx": "tsx", ".js": "javascript",
                ".py": "python", ".php": "php"}
    all_errors: list[str] = []
    files_checked = 0
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in
                   ("node_modules", "dist", "vendor", "var", "storage",
                    ".git", "test", "tests", "__tests__", "graphify-out")]
        for fname in files:
            ext = os.path.splitext(fname)[1].lower()
            lang = lang_map.get(ext)
            if not lang:
                continue
            fpath = os.path.join(root, fname)
            try:
                content = open(fpath, "r", encoding="utf-8",
                               errors="ignore").read()
            except Exception:
                continue
            if not content.strip():
                continue
            rel = os.path.relpath(fpath, project_root)
            errs = check_file(mod, rel, content, lang)
            all_errors.extend(errs)
            files_checked += 1
    return files_checked, all_errors


def test_synthetic_huge_method(mod) -> list[str]:
    """Clase con un método gigante que SUPERA el límite. Debe partirse
    sin perder código y sin cortar líneas."""
    limit = mod.CODE_CHUNK_MAX_CHARS
    # Generar un método cuyo cuerpo sea ~2.5x el límite, líneas cortas
    body_lines = [f"    const v{i} = compute({i}) + helper({i});"
                  for i in range(int(limit * 2.5 / 40))]
    huge = (
        "class GiantService {\n"
        "  async giant(): Promise<void> {\n"
        + "\n".join(body_lines) + "\n"
        "  }\n"
        "  small(): number { return 42; }\n"
        "}\n"
    )
    errors: list[str] = []
    res = mod.extract_all_chunks("src/giant.service.ts", huge, "typescript")
    chunks = res["chunks"]

    if not chunks:
        return ["sintético: 0 chunks para clase con método gigante"]

    # 1. Ningún chunk excede el límite (+ header)
    for i, c in enumerate(chunks):
        is_part = c["text"].startswith("[parte ")
        if len(c["text"]) > limit + (40 if is_part else 0):
            errors.append(
                f"sintético: chunk #{i} excede límite ({len(c['text'])})"
            )

    # 2. El método pequeño debe estar completo en algún chunk
    joined = "\n".join(c["text"] for c in chunks)
    if "small(): number { return 42; }" not in joined.replace("\n", " ") \
       and "small()" not in joined:
        errors.append("sintético: método small() no indexado")

    # 3. No se pierde código: todas las líneas const vN deben estar
    missing = [f"const v{i} " for i in range(0, len(body_lines), 50)
               if f"const v{i} " not in joined]
    if missing:
        errors.append(f"sintético: líneas perdidas en split: {missing[:3]}")

    return errors


def main():
    mod = _load_indexer()
    print(f"CODE_CHUNK_MAX_CHARS = {mod.CODE_CHUNK_MAX_CHARS}")
    print("=" * 60)

    total_errors = 0

    # Test sintético (no depende de proyecto externo)
    print("\n[1] Test sintético — clase con método gigante")
    syn_errors = test_synthetic_huge_method(mod)
    if syn_errors:
        total_errors += len(syn_errors)
        for e in syn_errors:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Método gigante partido sin truncar ni perder código")

    # Test contra proyecto real
    default_root = os.environ.get("NOVUS_TEST_PROJECT", "")
    project_root = sys.argv[1] if len(sys.argv) > 1 else default_root
    if os.path.isdir(project_root):
        print(f"\n[2] Test proyecto real: {project_root}")
        n, errs = test_real_project(project_root, mod)
        print(f"  Archivos analizados: {n}")
        if errs:
            total_errors += len(errs)
            for e in errs[:25]:
                print(f"  ❌ {e}")
            if len(errs) > 25:
                print(f"  ... y {len(errs) - 25} más")
        else:
            print("  ✅ Ningún chunk truncado a mitad de línea/método")
    else:
        print(f"\n[2] SKIP proyecto real (no existe: {project_root})")

    print("\n" + "=" * 60)
    if total_errors == 0:
        print("✅ TODOS LOS TESTS PASARON — sin chunks truncados")
        sys.exit(0)
    else:
        print(f"❌ {total_errors} FALLOS — hay chunks truncados")
        sys.exit(1)


if __name__ == "__main__":
    main()
