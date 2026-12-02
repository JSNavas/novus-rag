#!/usr/bin/env python3
"""
Verifies the implicit contract between repomix and the indexer.

Why it exists: the indexer does NOT read the files from disk on a full sync, it
reads `repomix-output.xml` ("single source of truth") and parses it with a
regex. Every `path:line` the RAG publishes comes from there. Repomix does not
version that format nor cover it with public tests, so a change of indentation,
of escaping or of the opening newline in a minor release would shift ALL our line
numbers without raising a single error.

It already happened once: the \n repomix puts after <file path="..."> shifted
124 of 124 chunks of notes-app.

RUN THIS TEST BEFORE EVERY REPOMIX VERSION BUMP.

It uses the actually installed repomix, not a sample XML: the goal is to catch
the difference between what we assume and what the tool emits today.
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
from index_project import parse_repomix_xml

# Each case is (path, on-disk content). They are the cases that can twist the
# format: characters XML has to escape, the closing tag itself inside a string,
# files with no trailing newline, deep indentation and non-ASCII.
CASES = {
    "src/plain.ts": (
        "export const A = 1;\n"
        "export const B = 2;\n"
        "export const MARK_PLAIN = 3;\n"
    ),
    "src/xml_chars.ts": (
        "// < > & \" ' in a comment\n"
        "const cmp = (a: number, b: number) => a < b && b > 0;\n"
        "const MARK_XML = '<tag attr=\"x\">&amp;</tag>';\n"
    ),
    "src/closing_tag.ts": (
        "// contains repomix's closing tag inside a string:\n"
        "const s = \"</file>\";\n"
        "const MARK_CLOSE = 1;\n"
    ),
    "src/no_trailing_nl.ts": (
        "const a = 1;\n"
        "const MARK_NO_NL = 2;"  # no trailing \n, on purpose
    ),
    "src/deep.py": (
        "class A:\n"
        "    def m(self):\n"
        "        if True:\n"
        "            MARK_DEEP = 1\n"
        "            return MARK_DEEP\n"
    ),
    "src/unicode.py": (
        "# accents: cañón, señal, ümlaut, 日本語\n"
        "MARK_UNICODE = 'ñ'\n"
    ),
}


def build_project(root):
    for path, content in CASES.items():
        target = os.path.join(root, path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
    # repomix respects .gitignore; a repo without git uses only its defaults.
    with open(os.path.join(root, "package.json"), "w") as f:
        f.write('{"name":"fixture","version":"1.0.0"}\n')


def repomix_version():
    try:
        r = subprocess.run(["repomix", "--version"], check=False,
                           capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError) as e:
        return f"not available ({e})"


def main():
    if shutil.which("repomix") is None:
        print("❌ repomix is not installed: the contract cannot be verified.")
        return 1

    ver = repomix_version()
    print(f"🔎 Verifying the contract against repomix {ver}\n")

    failures = []
    warnings = []
    with tempfile.TemporaryDirectory(prefix="novus-repomix-") as root:
        build_project(root)
        output = os.path.join(root, "repomix-output.xml")
        r = subprocess.run(
            ["repomix", ".", "--style", "xml", "--output", "repomix-output.xml"],
            cwd=root, capture_output=True, text=True, timeout=300, check=False,
        )
        if r.returncode != 0 or not os.path.exists(output):
            print(f"❌ repomix failed (rc={r.returncode}):\n{r.stderr[-2000:]}")
            return 1

        parsed = dict(parse_repomix_xml(output))

        # ── 1. All files appear ──────────────────────────────────────────────
        for path in CASES:
            if path not in parsed:
                failures.append(f"{path}: does not appear in the parsed XML "
                                f"(keys: {sorted(parsed)})")

        # ── 2. The parsed content is IDENTICAL to the on-disk one ────────────
        # This is the assertion that really matters: if it is identical, every
        # offset and every line number the indexer computes is the real file's.
        for path, expected in CASES.items():
            obtained = parsed.get(path)
            if obtained is None:
                continue
            if obtained == expected:
                continue
            # Not identical: does it affect line numbers, or only the end?
            if obtained.rstrip("\n") == expected.rstrip("\n"):
                # Tolerated: repomix guarantees a \n before </file>, so a file
                # that does not end in a newline gains one. It moves no line,
                # and the hash is computed from disk (not the XML) whenever the
                # file exists. It is reported so it stays visible.
                warnings.append(
                    f"{path}: differs only in the trailing newline "
                    f"(disk {expected.count(chr(10))} \\n, "
                    f"xml {obtained.count(chr(10))} \\n) — tolerated, "
                    f"does not shift lines")
            else:
                failures.append(
                    f"{path}: DIFFERENT CONTENT — shifts `path:line`.\n"
                    f"      disk: {expected[:90]!r}\n"
                    f"      xml:  {obtained[:90]!r}")

        # ── 3. The MARKS fall on the right line ─────────────────────────────
        # The same seen as the agent sees it: 1-indexed line number.
        for path, expected in CASES.items():
            obtained = parsed.get(path)
            if obtained is None:
                continue
            disk_lines = [i for i, l in enumerate(expected.splitlines(), 1)
                          if "MARK_" in l]
            xml_lines = [i for i, l in enumerate(obtained.splitlines(), 1)
                         if "MARK_" in l]
            if xml_lines != disk_lines:
                failures.append(
                    f"{path}: the marks are on lines {disk_lines} on disk "
                    f"but on {xml_lines or 'none'} in the XML "
                    f"→ the agent would open the wrong line")

    print(f"📄 Files in the fixture: {len(CASES)}")
    print(f"📄 Parsed files:         {len(parsed)}\n")

    if warnings:
        print(f"⚠️  {len(warnings)} tolerated difference(s):")
        for a in warnings:
            print(f"  • {a}")
        print()

    if failures:
        print(f"❌ {len(failures)} CONTRACT FAILURE(S) with repomix {ver}:\n")
        for f in failures:
            print(f"  • {f}")
        print("\n   Do not bump the repomix version until parse_repomix_xml() "
              "in index_project.py is adjusted.")
        return 1

    print(f"✅ CONTRACT OK with repomix {ver} — content identical to disk and "
          f"`path:line` aligned in all {len(CASES)} cases.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
