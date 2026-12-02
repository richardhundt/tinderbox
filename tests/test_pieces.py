"""Three kinds of package, and what each may import (principle 2,
tripwire 2).

A package under ``src/tinderbox`` is one of three kinds:

- a **piece** has one concern and a store of its own.  It imports no other
  package of Tinderbox;
- a **service** combines pieces.  It imports pieces, and keeps no store;
- a **surface** carries a service to its callers, over HTTP for one.  It
  imports services and pieces.

Nothing imports upward: no piece imports a service or a surface, and no
service a surface.  Beside that, a package imports the standard library,
itself, and what is named for it here.  A new package, and a new thing
that one may import, is added here on purpose.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PACKAGES = Path(__file__).resolve().parents[1] / "src" / "tinderbox"

PIECES: dict[str, set[str]] = {
    "log": set(),
    "host": {"flint"},
    "fillers": {"flint", "pydantic_ai", "jinja2"},
    "knowledge": {"pydantic"},
    "gate": {"flint"},
    "identity": {"jwt", "pwdlib"},
    "kernel": {"pydantic", "yaml"},
}
"""For each piece, the packages outside the standard library that it may
import."""

SERVICES: dict[str, tuple[set[str], set[str]]] = {
    "service": ({"knowledge", "gate", "identity", "kernel"}, {"flint", "pydantic"}),
}
"""For each service, the pieces that it combines, and the packages outside
the standard library that it may import."""

SURFACES: dict[str, tuple[set[str], set[str]]] = {
    "rest": ({"service", "knowledge", "gate", "identity", "kernel"}, {"fastapi", "starlette", "pydantic", "flint", "uvicorn"}),
    "tools": ({"service", "knowledge", "gate", "fillers"}, {"pydantic_ai"}),
}
"""For each surface, the services and the pieces that it may import, and
the packages outside the standard library."""


def imports(package: str) -> list[tuple[str, str]]:
    """Each import of *package*: the file, and the name that is imported."""
    found: list[tuple[str, str]] = []
    for file in sorted((PACKAGES / package).rglob("*.py")):
        where = str(file.relative_to(PACKAGES))
        for node in ast.walk(ast.parse(file.read_text(), filename=str(file))):
            if isinstance(node, ast.Import):
                found.extend((where, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                # A relative import is written as dots; it has no place here.
                found.append((where, "." * node.level + (node.module or "")))
    return found


def wrong(package: str, ours: set[str], others: set[str]) -> list[str]:
    """The imports of *package* that are neither the standard library, nor
    itself, nor one of *ours* (packages of Tinderbox) or *others*."""
    found: list[str] = []
    for where, name in imports(package):
        parts = name.split(".")
        if parts[0] == "tinderbox":
            if len(parts) < 2 or (parts[1] != package and parts[1] not in ours):
                found.append(f"{where} imports {name}")
        elif parts[0] not in sys.stdlib_module_names and parts[0] not in others:
            found.append(f"{where} imports {name}")
    return found


def test_each_package_is_of_one_kind_and_there_is_no_module_at_the_top() -> None:
    kinds = [*PIECES, *SERVICES, *SURFACES]
    assert sorted(path.name for path in PACKAGES.iterdir() if path.name != "__pycache__") == sorted(kinds)
    assert len(kinds) == len(set(kinds)) and all((PACKAGES / package).is_dir() for package in kinds)


def test_no_piece_imports_another_package_of_tinderbox() -> None:
    assert [found for piece, others in PIECES.items() for found in wrong(piece, set(), others)] == []


def test_a_service_imports_pieces_and_nothing_above_it() -> None:
    for service, (pieces, others) in SERVICES.items():
        assert pieces <= set(PIECES), f"{service} combines pieces"
        assert wrong(service, pieces, others) == []


def test_a_surface_imports_services_and_pieces_and_no_surface() -> None:
    for surface, (below, others) in SURFACES.items():
        assert below <= set(PIECES) | set(SERVICES), f"{surface} is over services and pieces"
        assert wrong(surface, below, others) == []


def test_a_service_and_a_surface_keep_no_store() -> None:
    """Every durable thing is in a piece: a service and a surface open no
    database of their own."""
    for package in (*SERVICES, *SURFACES):
        opened = [where for where, name in imports(package) if name.split(".")[0] in ("sqlite3", "dbm", "shelve", "pickle")]
        assert opened == [], f"{package} keeps a store"
