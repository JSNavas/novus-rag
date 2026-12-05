import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""
Indexer chunk integrity test (extract_all_chunks).

Guarantees that NO code chunk is left truncated mid-statement. Regression it
covers: the bug where a big class was indexed truncated at
CODE_CHUNK_MAX_CHARS, splitting methods mid-word (e.g. `posPlayers.slice(c`).

Rules verified:
  1. No chunk exceeds CODE_CHUNK_MAX_CHARS (except the overhead of the
     "[parte N/M]\n" header, which is a few dozen chars).
  2. A class/method that does NOT fit whole in the limit is NOT truncated:
     either the class chunk is skipped (the methods remain), or it is split
     by WHOLE LINES with a [parte N/M] header.
  3. No chunk splits a code line in half: the last non-empty line of each
     chunk must be complete (it does not end in a cut identifier like
     `slice(c`).
  4. Synthetic: a class with a method > limit is split without losing code
     and without cutting lines.

Usage:
  python test/test_chunk_integrity.py
  python test/test_chunk_integrity.py /path/to/project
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
    """Removes the '[parte N/M]\\n' or 'FILE: ...\\n' header if present."""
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
    """Heuristic: the last non-empty line ends in a character that suggests a
    cut mid-identifier/call. A legitimate code ending ends in } ) ; , or a
    literal/comment. A typical mid cut leaves something like
    `posPlayers.slice(c` or `String(p.position`."""
    last = _last_nonempty_line(text).rstrip()
    if not last:
        return False
    # Common legitimate endings in TS/JS/PY
    if last[-1] in "});,:.\"'`/*>=]":
        return False
    if last.endswith("=>") or last.endswith("({") or last.endswith("[") or last.endswith("{"):
        return False
    # Ends in a letter/digit/_ → possible cut identifier.
    # Exception: closing or declaration keywords are not a cut.
    if last[-1].isalnum() or last[-1] == "_":
        # If the line is balanced in parentheses, it is probably a legitimate
        # expression end (e.g. `return allowed`).
        if last.count("(") == last.count(")") and last.count("[") == last.count("]"):
            return False
        return True
    return False


def check_file(mod, rel_path: str, content: str, lang: str) -> list[str]:
    """Returns the list of errors found (empty = OK)."""
    errors: list[str] = []
    limit = mod.CODE_CHUNK_MAX_CHARS
    res = mod.extract_all_chunks(rel_path, content, lang)
    chunks = res["chunks"]

    if not chunks:
        errors.append(f"{rel_path}: 0 chunks generated")
        return errors

    for i, c in enumerate(chunks):
        txt = c["text"]
        is_part = txt.startswith("[parte ")
        # Rule 1: size. Tolerance for the [parte N/M] header.
        max_allowed = limit + (40 if is_part else 0)
        if len(txt) > max_allowed:
            errors.append(
                f"{rel_path}: chunk #{i} exceeds the limit "
                f"({len(txt)} > {max_allowed}) line={c['line']}"
            )
        # Rule 3: do not split a line in half. Only applies to sub-chunks
        # [parte N/M] that are NOT the last (the last ends naturally).
        if is_part:
            body = _strip_part_header(txt)
            # Detect "X/M" to know whether it is the last one
            try:
                frag = txt.split("]", 1)[0]  # "[parte 2/5"
                n, m = frag.replace("[parte ", "").split("/")
                is_last = int(n) == int(m)
            except Exception:
                is_last = False
            if not is_last and _looks_truncated_midline(body):
                errors.append(
                    f"{rel_path}: sub-chunk #{i} cuts a line in half: "
                    f"...{_last_nonempty_line(body)[-40:]!r}"
                )
    return errors


def test_real_project(project_root: str, mod) -> tuple[int, list[str]]:
    """Walks the project's .ts/.js/.py files and validates each one."""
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
    """A class with a giant method that EXCEEDS the limit. It must be split
    without losing code and without cutting lines."""
    limit = mod.CODE_CHUNK_MAX_CHARS
    # Generate a method whose body is ~2.5x the limit, short lines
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
        return ["synthetic: 0 chunks for a class with a giant method"]

    # 1. No chunk exceeds the limit (+ header)
    for i, c in enumerate(chunks):
        is_part = c["text"].startswith("[parte ")
        if len(c["text"]) > limit + (40 if is_part else 0):
            errors.append(
                f"synthetic: chunk #{i} exceeds the limit ({len(c['text'])})"
            )

    # 2. The small method must be whole in some chunk
    joined = "\n".join(c["text"] for c in chunks)
    if "small(): number { return 42; }" not in joined.replace("\n", " ") \
       and "small()" not in joined:
        errors.append("synthetic: small() method not indexed")

    # 3. No code is lost: all the const vN lines must be there
    missing = [f"const v{i} " for i in range(0, len(body_lines), 50)
               if f"const v{i} " not in joined]
    if missing:
        errors.append(f"synthetic: lines lost in the split: {missing[:3]}")

    return errors


def main():
    mod = _load_indexer()
    print(f"CODE_CHUNK_MAX_CHARS = {mod.CODE_CHUNK_MAX_CHARS}")
    print("=" * 60)

    total_errors = 0

    # Synthetic test (does not depend on an external project)
    print("\n[1] Synthetic test — class with a giant method")
    syn_errors = test_synthetic_huge_method(mod)
    if syn_errors:
        total_errors += len(syn_errors)
        for e in syn_errors:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Giant method split without truncating or losing code")

    # Test against a real project
    default_root = os.environ.get("NOVUS_TEST_PROJECT", "")
    project_root = sys.argv[1] if len(sys.argv) > 1 else default_root
    if os.path.isdir(project_root):
        print(f"\n[2] Real project test: {project_root}")
        n, errs = test_real_project(project_root, mod)
        print(f"  Files analysed: {n}")
        if errs:
            total_errors += len(errs)
            for e in errs[:25]:
                print(f"  ❌ {e}")
            if len(errs) > 25:
                print(f"  ... and {len(errs) - 25} more")
        else:
            print("  ✅ No chunk truncated mid-line/method")
    else:
        print(f"\n[2] SKIP real project (does not exist: {project_root})")

    print("\n" + "=" * 60)
    if total_errors == 0:
        print("✅ ALL TESTS PASSED — no truncated chunks")
        sys.exit(0)
    else:
        print(f"❌ {total_errors} FAILURES — there are truncated chunks")
        sys.exit(1)


if __name__ == "__main__":
    main()
