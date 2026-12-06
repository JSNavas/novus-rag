"""The IDIOMA_* verdict is not overwritten by "I don't recognize that word".

`_language_consistency` corrects to English a field that says Spanish and cites
only English examples. The previous version did so when no example had a
*known* Spanish marker, and in SonarAutomation (`fuentes`, `propias`,
`estimatedDurationMs`, Spanish code) it left the verdict as "English". Now
positive evidence of English is required in ALL examples.
"""
import index_project as IP


def test_spanish_examples_keep_the_verdict():
    linea = "IDIOMA_VARIABLES: español — `fuentes`, `propias`, `estimatedDurationMs`"
    assert IP._language_consistency(linea) == linea


def test_unknown_word_does_not_override_the_verdict():
    # "zarzamora" is not in the list: being unrecognized does not make it English.
    linea = "IDIOMA_VARIABLES: español — `zarzamora`, `getUser`"
    assert IP._language_consistency(linea) == linea


def test_all_english_examples_correct_to_english():
    salida = IP._language_consistency("IDIOMA_VARIABLES: español — `userId`, `getUser`")
    assert salida.startswith("IDIOMA_VARIABLES: inglés")
    assert "veredicto impuesto en código" in salida


def test_accents_count_as_spanish():
    linea = "IDIOMA_FUNCIONES: español — `canción`, `revisión`"
    assert IP._language_consistency(linea) == linea
