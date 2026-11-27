"""La ayuda lista cada subcomando de la CLI y sale en el idioma configurado."""
import argparse
import io
import contextlib

import novus_cli
import novus_help


def _subcomandos() -> set[str]:
    ap = argparse.ArgumentParser()
    capturado = {}
    real = argparse.ArgumentParser.parse_args
    try:
        argparse.ArgumentParser.parse_args = lambda self, a=None: capturado.setdefault("p", self) or real(self, ["help"])
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                novus_cli.main(["help"])
            except SystemExit:
                pass
    finally:
        argparse.ArgumentParser.parse_args = real
    sub = next(a for a in capturado["p"]._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices) - {"help"}


def test_la_ayuda_lista_todos_los_subcomandos():
    en_ayuda = {c.split()[1] for _t, cmds in novus_help.SECCIONES for c, _es, _en in cmds if c.startswith("novus-rag ")}
    assert _subcomandos() <= en_ayuda


def test_ayuda_en_ingles(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr("sys.argv", ["novus-rag"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        novus_help.main()
    assert "Daily use:" in buf.getvalue() and "Uso diario" not in buf.getvalue()
