"""The budget notice names the omitted bodies, not just how many there were.

Observed on a real `analyze_feature`: the header reported
`sections=3/4 (+19 cuerpos: 10 literales, 9 omitidos por presupuesto)` while
the tail manifest —the only place with paths— was cut by the byte cap. The
agent could not request what was missing. The paths now travel in the header,
which always survives that cut, within a reserved byte allowance.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M


def test_header_keeps_the_legacy_count_format():
    assert M._format_literal_count(10, 9) == (
        " (+19 cuerpos: 10 literales, 9 omitidos por presupuesto)")


def test_header_names_the_omitted_paths_and_symbols():
    out = M._format_literal_count(10, 3, [
        ("Invoice", "src/Invoice.php", "53"),
        ("StorePaymentAction", "app/Actions/StorePaymentAction.php", "13"),
        ("", "docs/facturacion.md", "42"),
    ])

    assert " (+13 cuerpos: 10 literales, 3 omitidos por presupuesto)" in out
    assert "`Invoice` @ `src/Invoice.php:53`" in out
    assert "`StorePaymentAction` @ `app/Actions/StorePaymentAction.php:13`" in out
    assert "`docs/facturacion.md:42`" in out
    assert "literal=True" in out


def test_header_hint_is_bounded_by_the_reserved_bytes():
    entries = [(f"symbol_with_a_long_name_{i}",
                f"very/deep/path/to/module/file_{i}.py", str(i + 1))
               for i in range(100)]

    out = M._format_literal_count(1, len(entries), entries)

    assert len(out.encode("utf-8")) <= M._OMIT_PATHS_RESERVE
    assert len(out.split(" — omitidos: ")[1].split(" (pedir")[0].split(", ")) \
        <= M._OMIT_PATHS_MAX_ENTRIES


def test_replacing_the_placeholder_stays_inside_the_reserve():
    """The substitution happens AFTER the byte cap: its growth must be bound."""
    placeholder = M._LITERAL_COUNT_PLACEHOLDER
    capped = "🎯 [ANALYZE_FEATURE | sections=3/4" + placeholder + " | dt=1.0s]"
    entries = M._omitted_manifest_entries(
        "_**2 cuerpos omitidos por presupuesto**\n"
        "  `Invoice` @ `src/Invoice.php:53`\n"
        "  `StorePaymentAction` @ `app/Actions/StorePaymentAction.php:13`")
    assert entries

    out = capped.replace(
        placeholder,
        M._format_literal_count(10, 2, entries), 1)

    assert "src/Invoice.php:53" in out
    assert len(out.encode("utf-8")) <= len(capped.encode("utf-8")) \
        + M._OMIT_PATHS_RESERVE


def test_analyze_feature_header_names_omitted_bodies(monkeypatch):
    """The count that survived the old cap now carries the paths too."""
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)
    M._ANALYZE_FEATURE_CACHE.clear()

    out = asyncio.run(M.analyze_feature("propagación de pistas nuevas", mode="full"))

    header = next(line for line in out.splitlines()
                  if "ANALYZE_FEATURE" in line)
    assert "omitidos por presupuesto" in header
    assert "sym0` @ `src/sym0.ts:10" in header
    assert "literal=True" in header
    assert len(out.encode("utf-8")) <= M._TOPE_ANALYZE
