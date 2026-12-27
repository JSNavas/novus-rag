"""Regresiones sintéticas de constantes públicas de módulo en Python."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index_project as ip

_SOURCE = '''"""Regresión de constantes de módulo."""

import os

# Configuración pública del mayorista.
MAX_WHOLESALE_DISCOUNT = 0.18
WHOLESALE_DAYS = ('martes', 'jueves')


def applicable_days(day):
    LOCAL_VALUE = 99
    return day in WHOLESALE_DAYS
'''


def test_python_module_constants_keep_real_lines_and_do_not_duplicate_functions():
    result = ip.extract_all_chunks('src/precios.py', _SOURCE, 'python')

    chunks = result['chunks']
    discount = [c for c in chunks if c['text'] == 'MAX_WHOLESALE_DISCOUNT = 0.18']
    days = [c for c in chunks
            if c['text'] == "WHOLESALE_DAYS = ('martes', 'jueves')"]
    assert discount and discount[0]['line'] == 6
    assert days and days[0]['line'] == 7

    # La única función conserva su chunk y su contrato una sola vez.
    fn_chunks = [c for c in chunks if c['text'].startswith('def applicable_days')]
    assert len(fn_chunks) == 1 and fn_chunks[0]['line'] == 10
    fn_contracts = [c for c in result['contracts'] if 'applicable_days' in c]
    assert len(fn_contracts) == 1

    assert 'CONTRACT: Constant MAX_WHOLESALE_DISCOUNT [src/precios.py]' in result['contracts']
    assert "CONTRACT: Constant WHOLESALE_DAYS [src/precios.py]" in result['contracts']
    assert result['symbols']['MAX_WHOLESALE_DISCOUNT'] == 6
    assert result['symbols']['WHOLESALE_DAYS'] == 7
    assert result['symbols']['applicable_days'] == 10

    # Variable local de la función: fuera.
    assert 'LOCAL_VALUE' not in result['symbols']
    assert not any('Constant LOCAL_VALUE ' in c for c in result['contracts'])
    assert not any('LOCAL_VALUE' in c['text'] for c in chunks if c['line'] == 11 and 'def ' not in c['text'])


def test_python_module_constants_filter_private_credentials_calls_and_non_literals():
    source = '''import os

RATE: float = 0.18
MIN_TEMP = -5
FLAGS = {'a': True, 'b': None}
lower_case = 1
_PRIVATE_VALUE = 1
SECRET_KEY = "sintetico"
API_KEY = "sintetico"
DB_PASSWORD = "sintetico"
ACCESS_TOKEN = "sintetico"
DYNAMIC_VALUE = os.getenv("X")
LEFT_VALUE, RIGHT_VALUE = 1, 2


class Prices:
    _CLASS_PRIVATE = 2
    CLASS_VALUE = 3

    def run(self):
        return RATE
'''
    result = ip.extract_all_chunks('src/negativos.py', source, 'python')
    contracts = result['contracts']
    symbols = result['symbols']

    assert 'CONTRACT: Constant RATE [src/negativos.py]' in contracts
    assert 'CONTRACT: Constant MIN_TEMP [src/negativos.py]' in contracts
    assert 'CONTRACT: Constant FLAGS [src/negativos.py]' in contracts
    assert symbols['RATE'] == 3
    assert symbols['MIN_TEMP'] == 4

    for hidden in ('lower_case', '_PRIVATE_VALUE', 'SECRET_KEY', 'API_KEY',
                   'DB_PASSWORD', 'ACCESS_TOKEN', 'DYNAMIC_VALUE',
                   'LEFT_VALUE', 'RIGHT_VALUE', '_CLASS_PRIVATE', 'CLASS_VALUE'):
        assert hidden not in symbols
        assert not any(f'Constant {hidden} ' in c for c in contracts)
        assert not any(c['text'].startswith(f'{hidden}') for c in result['chunks'])


def test_python_module_constant_size_limit_and_fallback_for_constant_only_file():
    huge = 'HUGE_VALUE = "' + ('x' * (ip.CODE_CHUNK_MAX_CHARS + 10)) + '"\n'
    source = huge + 'RATE = 0.18\n\ndef run():\n    return RATE\n'
    result = ip.extract_all_chunks('src/grande.py', source, 'python')
    assert not any('Constant HUGE_VALUE ' in c for c in result['contracts'])
    assert not any(c['text'].startswith('HUGE_VALUE') for c in result['chunks'])
    assert 'CONTRACT: Constant RATE [src/grande.py]' in result['contracts']

    only_constants = 'RATE = 0.18\nWHOLESALE_DAYS = ("martes", "jueves")\n'
    fallback = ip.extract_all_chunks('src/solo.py', only_constants, 'python')
    assert fallback['chunks'] == [{'text': only_constants, 'line': 1}]


def test_python_module_constants_reject_dynamic_strings_sensitive_dicts_and_url_credentials():
    source = '''"""Fixture mixto de constantes de módulo."""

PUBLIC_RATE = 0.18
PUBLIC_DAYS = ('martes', 'jueves')
PUBLIC_OPTIONS = {'mode': 'safe', 'count': 2}
PUBLIC_URL = 'https://example.test/api'

OPTIONS = {"password": "synthetic-only"}
NESTED_CONFIG = {"safe": {"api_key": "synthetic-only"}}
LIST_CONFIG = [{"access_token": "synthetic-only"}]
DYNAMIC = f"{make_value()}"
NESTED_DYNAMIC = {"safe": (f"{make_value()}",)}
CONCAT_DYNAMIC = "safe-" f"{make_value()}"
DB_URL = "postgres://user:pass@example.test/db"
NESTED_URL = {"safe": "https://user:secret@example.test/api"}
SERVICE_KEY = "synthetic-only"
CLIENT_SECRET = "synthetic-only"


def use():
    return PUBLIC_OPTIONS
'''
    result = ip.extract_all_chunks('src/mixto.py', source, 'python')
    chunks = result['chunks']
    symbols = result['symbols']
    contracts = result['contracts']

    for hidden in ('OPTIONS', 'NESTED_CONFIG', 'LIST_CONFIG', 'DYNAMIC',
                   'NESTED_DYNAMIC', 'CONCAT_DYNAMIC', 'DB_URL', 'NESTED_URL',
                   'SERVICE_KEY', 'CLIENT_SECRET'):
        assert hidden not in symbols
        assert not any(f'Constant {hidden} ' in c for c in contracts)
        assert not any(c['text'].startswith(f'{hidden}') for c in chunks)
    assert not any('synthetic-only' in c['text'] for c in chunks)
    assert not any('user:pass@' in c['text'] or 'user:secret@' in c['text']
                   for c in chunks)

    assert 'CONTRACT: Constant PUBLIC_RATE [src/mixto.py]' in contracts
    assert 'CONTRACT: Constant PUBLIC_DAYS [src/mixto.py]' in contracts
    assert 'CONTRACT: Constant PUBLIC_OPTIONS [src/mixto.py]' in contracts
    assert 'CONTRACT: Constant PUBLIC_URL [src/mixto.py]' in contracts
    assert symbols['PUBLIC_RATE'] == 3
    assert symbols['PUBLIC_DAYS'] == 4
    assert symbols['PUBLIC_OPTIONS'] == 5
    assert symbols['PUBLIC_URL'] == 6
    assert any(c['text'] == "PUBLIC_DAYS = ('martes', 'jueves')" for c in chunks)
    assert any(c['text'] == "PUBLIC_OPTIONS = {'mode': 'safe', 'count': 2}"
               for c in chunks)
    assert any(c['text'] == "PUBLIC_URL = 'https://example.test/api'" for c in chunks)
    assert any(c['text'].startswith('def use') for c in chunks)
