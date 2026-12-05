#!/usr/bin/env python3
"""NOVUS RAG banner for the header of the stack's commands.

It is generated from the letters and not from a pasted .txt, so the bottom
line always matches the real width of the drawing.

Usage:
    python novus_banner.py

From Python:
    from novus_banner import imprimir
    imprimir()

NOTE: `imprimir` keeps its Spanish name because novus_cli.py, index_project.py,
novus_help.py and novus_list.py import it.

It degrades on its own: if the terminal is narrower than the drawing, or does
not accept UTF-8, it prints a line of text instead of breaking the output with
half a banner. It is cosmetic — it must never bring down an index run.
"""
import os
import shutil

# The letters of NOVUS RAG, 6 rows each.
_GLYPHS: dict[str, list[str]] = {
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

_TEXT = "NOVUS RAG"
_HEIGHT = 6

# Deliberately no color. An earlier version painted it in a fixed blue
# (\033[38;5;39m) and that ignores the terminal's theme: on a light background
# or with another palette it looks worse than the default color, and there is
# no blue that looks good on all of them. The sign comes out in the text color
# the user already has configured, which is the one they chose.


def banner() -> str:
    """The banner as a string. It never raises: if it does not fit, it degrades to one line."""
    rows = ["".join(_GLYPHS[c][i] for c in _TEXT) for i in range(_HEIGHT)]
    width = max(len(r) for r in rows)

    # A narrow terminal splits every row and leaves an unreadable mess: there a
    # line of text is worth more than half a drawing.
    if shutil.get_terminal_size((80, 24)).columns < width:
        return f"\n── {_TEXT} ──\n"

    return "\n".join([""] + rows + [f"  {'─' * (width - 4)}", ""])


def imprimir() -> None:
    """Prints the banner. An encoding failure must not break an index run."""
    if os.environ.get("NOVUS_NO_BANNER") == "1":
        return
    try:
        print(banner())
    except (UnicodeEncodeError, OSError):
        print(f"\n── {_TEXT} ──\n")


if __name__ == "__main__":
    imprimir()
