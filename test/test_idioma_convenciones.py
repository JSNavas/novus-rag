"""El veredicto IDIOMA_* no se pisa con "no reconozco esa palabra".

`_coherencia_idioma` corrige a inglés un campo que dice castellano y cita solo
ejemplos ingleses. La versión anterior lo hacía cuando ningún ejemplo tenía
marca castellana *conocida*, y en SonarAutomation (`fuentes`, `propias`,
`estimatedDurationMs`, código en castellano) dejó firmado "inglés". Ahora hace
falta evidencia positiva de inglés en TODOS los ejemplos.
"""
import index_project as IP


def test_ejemplos_castellanos_conservan_el_veredicto():
    linea = "IDIOMA_VARIABLES: español — `fuentes`, `propias`, `estimatedDurationMs`"
    assert IP._coherencia_idioma(linea) == linea


def test_palabra_desconocida_no_basta_para_pisar_el_veredicto():
    # "zarzamora" no está en la lista: que no se reconozca no la hace inglesa.
    linea = "IDIOMA_VARIABLES: español — `zarzamora`, `getUser`"
    assert IP._coherencia_idioma(linea) == linea


def test_todos_los_ejemplos_ingleses_corrige_a_ingles():
    salida = IP._coherencia_idioma("IDIOMA_VARIABLES: español — `userId`, `getUser`")
    assert salida.startswith("IDIOMA_VARIABLES: inglés")
    assert "veredicto impuesto en código" in salida


def test_tildes_cuentan_como_castellano():
    linea = "IDIOMA_FUNCIONES: español — `canción`, `revisión`"
    assert IP._coherencia_idioma(linea) == linea
