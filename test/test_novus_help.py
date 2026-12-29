"""Help lists every CLI subcommand and prints in the configured language."""
import argparse
import contextlib
import io

import novus_cli
import novus_help


def _subcommands() -> set[str]:
    captured = {}
    real = argparse.ArgumentParser.parse_args
    try:
        argparse.ArgumentParser.parse_args = lambda self, a=None: captured.setdefault("p", self) or real(self, ["help"])
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                novus_cli.main(["help"])
            except SystemExit:
                pass
    finally:
        argparse.ArgumentParser.parse_args = real
    sub = next(a for a in captured["p"]._actions if isinstance(a, argparse._SubParsersAction))
    # `memory` is a silent no-op kept for Git hooks installed by earlier versions.
    return set(sub.choices) - {"help", "memory"}


def test_help_lists_every_subcommand():
    in_help = {c.split()[1] for _t, cmds in novus_help.SECCIONES for c, _es, _en in cmds if c.startswith("novus-rag ")}
    assert _subcommands() <= in_help


def test_help_inventory_covers_accounts_and_repo_hooks():
    entries = [(c, es, en) for _s, cmds in novus_help.SECCIONES for c, es, en in cmds]
    assert any(c == "novus-rag help" for c, _es, _en in entries)
    assert any("hooks" in c and "repo" in c for c, _es, _en in entries)
    assert any("accounts.account" in c and "cuenta" in es and "account" in en
               for c, es, en in entries)


def test_help_in_english(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr("sys.argv", ["novus-rag"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        novus_help.main()
    assert "Daily use:" in buf.getvalue() and "Uso diario" not in buf.getvalue()
