"""Cache keys must not change for case, accents or trailing punctuation.

Measured in a real agent thread: "body of X" and "body of X?" missed the cache
and each paid ~2 min in model calls for the same question.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_mcp as M


def test_norm_query():
    assert M._norm_query("¿Body of Pagos?") == M._norm_query("body of pagos")
    assert M._norm_query("  BODY   of  X.  ") == "body of x"


def test_analyze_cache_key_ignores_case_accents_and_punctuation():
    a = M._analyze_cache_key("¿Cómo calcula el total?", "p", "main", "v1")
    b = M._analyze_cache_key("como calcula el total", "p", "main", "v1")
    assert a == b
