"""No piece imports another piece (principle 2, tripwire 2).

A piece is a package under ``src/tinderbox``.  It imports the standard
library, itself, and what ``ALLOWED`` names for it, and nothing else.  A new
piece, and a new thing that a piece may import, is added here on purpose.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PIECES = Path(__file__).resolve().parents[1] / "src" / "tinderbox"

ALLOWED: dict[str, set[str]] = {
    "log": set(),
    "host": {"flint"},
    "fillers": {"flint", "pydantic_ai", "jinja2"},
    "knowledge": {"pydantic", "fastapi"},
    "gate": {"flint"},
}
"""For each piece, the packages outside the standard library that it may
import."""


def imports(piece: str) -> list[tuple[str, str]]:
    """Each import of *piece*: the file, and the name that is imported."""
    found: list[tuple[str, str]] = []
    for file in sorted((PIECES / piece).rglob("*.py")):
        where = str(file.relative_to(PIECES))
        for node in ast.walk(ast.parse(file.read_text(), filename=str(file))):
            if isinstance(node, ast.Import):
                found.extend((where, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                # A relative import is written as dots; it has no place here.
                found.append((where, "." * node.level + (node.module or "")))
    return found


def test_each_piece_is_listed_and_there_is_no_module_at_the_top() -> None:
    assert sorted(path.name for path in PIECES.iterdir() if path.name != "__pycache__") == sorted(ALLOWED)
    assert all((PIECES / piece).is_dir() for piece in ALLOWED)


def test_no_piece_imports_another() -> None:
    wrong: list[str] = []
    for piece, others in ALLOWED.items():
        for where, name in imports(piece):
            top = name.split(".")[0]
            inside = name == f"tinderbox.{piece}" or name.startswith(f"tinderbox.{piece}.")
            if inside or top in sys.stdlib_module_names or top in others:
                continue
            wrong.append(f"{where} imports {name}")
    assert wrong == []
