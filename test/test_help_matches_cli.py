"""The command menu and COMMANDS docs match the real CLI parser."""
import argparse
import contextlib
import io
import re
from pathlib import Path

import novus_cli
import novus_help

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "COMMANDS.md"
DOCS_ES = ROOT / "docs-es" / "COMMANDS.md"
SPANISH_PLACEHOLDERS = (
    "[proyecto]",
    "<pregunta>",
    "<tarea>",
    "<fichero>",
    "<clave>",
    "RUTA",
    "<cliente>",
    "<destino>",
    "DESTINO",
)
ENGLISH_PLACEHOLDERS = (
    "[project]",
    "<question>",
    "<task>",
    "<file>",
    "<key>",
    "PATH",
    "<client>",
    "<destination>",
)


def _parser_subcommands() -> set[str]:
    captured = {}
    real_parse = argparse.ArgumentParser.parse_args
    original_help = novus_cli.cmd_help
    novus_cli.cmd_help = lambda _a=None: 0
    try:
        argparse.ArgumentParser.parse_args = (
            lambda self, a=None: captured.setdefault("parser", self)
        )
        with contextlib.redirect_stdout(io.StringIO()):
            novus_cli.main(["help"])
    finally:
        argparse.ArgumentParser.parse_args = real_parse
        novus_cli.cmd_help = original_help
    parser = captured["parser"]
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    # `memory` stays as a hidden compatibility no-op, not advertised in help/docs.
    return set(sub.choices) - {"memory"}


def _help_subcommands() -> set[str]:
    return {
        match.group(1)
        for _title, entries in novus_help.SECCIONES
        for cmd, _es, _en in entries
        if (match := re.match(r"novus-rag\s+([a-z][a-z0-9-]*)", cmd))
    }


def _docs_subcommands(path: Path) -> set[str]:
    commands = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cell = line.split("|")[1].strip()
        if not cell.startswith("`"):
            continue
        for match in re.finditer(r"novus-rag\s+([a-z][a-z0-9-]*)", cell):
            commands.add(match.group(1))
    return commands


def _help_output(monkeypatch, lang: str) -> str:
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    monkeypatch.setattr("sys.argv", ["novus-rag"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        novus_help.main()
    return buf.getvalue()


def test_help_and_both_command_docs_match_the_parser():
    parser = _parser_subcommands()
    help_commands = _help_subcommands()
    assert help_commands == parser, (
        f"help differs from parser: extra {sorted(help_commands - parser)}, "
        f"missing {sorted(parser - help_commands)}"
    )
    for path in (DOCS, DOCS_ES):
        documented = _docs_subcommands(path)
        assert documented == parser, (
            f"{path.relative_to(ROOT)} differs from parser: "
            f"extra {sorted(documented - parser)}, missing {sorted(parser - documented)}"
        )


def test_english_help_has_no_spanish_placeholders(monkeypatch):
    out = _help_output(monkeypatch, "en")
    for placeholder in SPANISH_PLACEHOLDERS:
        assert placeholder not in out, f"Spanish placeholder in English help: {placeholder}"
    for placeholder in ENGLISH_PLACEHOLDERS:
        assert placeholder in out, f"English placeholder missing from English help: {placeholder}"


def test_spanish_help_keeps_spanish_placeholders(monkeypatch):
    out = _help_output(monkeypatch, "es")
    for placeholder in SPANISH_PLACEHOLDERS:
        if placeholder == "DESTINO":
            continue
        assert placeholder in out, f"Spanish placeholder missing from Spanish help: {placeholder}"


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def test_help_lines_fit_100_columns_in_both_languages(monkeypatch):
    for lang in ("en", "es"):
        out = _help_output(monkeypatch, lang)
        for line in out.splitlines():
            visible = ANSI.sub("", line)
            assert len(visible) <= 100, f"{lang} help line over 100 columns: {visible!r}"
