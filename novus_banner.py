#!/usr/bin/env python3
"""Banner NOVUS RAG para la cabecera de los comandos del stack.

Se genera a partir de las letras y no de un .txt pegado, para que la línea
inferior siempre cuadre con el ancho real del dibujo.

Uso:
    python novus_banner.py

Desde Python:
    from novus_banner import imprimir
    imprimir()

Degrada solo: si la terminal es más estrecha que el dibujo, o no admite
UTF-8, imprime una línea de texto en vez de romper la salida con medio
banner. Es cosmética — no puede tumbar un indexado.
"""
import shutil

# Las letras de NOVUS RAG, 6 filas cada una.
_GLIFOS: dict[str, list[str]] = {
    "N": ["███╗   ██╗", "████╗  ██║", "██╔██╗ ██║", "██║╚██╗██║", "██║ ╚████║", "╚═╝  ╚═══╝"],
    "O": [" ██████╗ ", "██╔═══██╗", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    "V": ["██╗   ██╗", "██║   ██║", "██║   ██║", "╚██╗ ██╔╝", " ╚████╔╝ ", "  ╚═══╝  "],
    "U": ["██╗   ██╗", "██║   ██║", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    "S": ["███████╗", "██╔════╝", "███████╗", "╚════██║", "███████║", "╚══════╝"],
    "R": ["██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██║  ██║", "╚═╝  ╚═╝"],
    "A": [" █████╗ ", "██╔══██╗", "███████║", "██╔══██║", "██║  ██║", "╚═╝  ╚═╝"],
    "G": [" ██████╗ ", "██╔════╝ ", "██║  ███╗", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    " ": ["   "] * 6,
}

_TEXTO = "NOVUS RAG"
_ALTO = 6

# SIN color a proposito. Una version anterior lo pintaba de azul fijo
# (\033[38;5;39m) y eso ignora el tema de la terminal: en un fondo claro o con
# otra paleta queda peor que el color por defecto, y no hay un azul que quede
# bien en todas. El rotulo sale con el color de texto que el usuario ya tiene
# configurado, que es el que eligio.


def banner() -> str:
    """El banner como cadena. Nunca lanza: si no cabe, degrada a una línea."""
    filas = ["".join(_GLIFOS[c][i] for c in _TEXTO) for i in range(_ALTO)]
    ancho = max(len(f) for f in filas)

    # Una terminal estrecha parte cada fila y deja un amasijo ilegible: ahí
    # vale más una línea de texto que medio dibujo.
    if shutil.get_terminal_size((80, 24)).columns < ancho:
        return f"\n── {_TEXTO} ──\n"

    return "\n".join([""] + filas + [f"  {'─' * (ancho - 4)}", ""])


def imprimir() -> None:
    """Imprime el banner. Un fallo de encoding no puede romper un indexado."""
    try:
        print(banner())
    except (UnicodeEncodeError, OSError):
        print(f"\n── {_TEXTO} ──\n")


if __name__ == "__main__":
    imprimir()
