"""Three kinds of package, and what each may import (principle 2,
tripwire 2).

A package under ``src/tinderbox`` is one of three kinds:

- a **component** has one concern and a store of its own.  It imports no other
  package of Tinderbox;
- a **service** combines components.  It imports components, and keeps no store;
- a **surface** carries a service to its callers, over HTTP for one.  It
  imports services and components.

Nothing imports upward: no component imports a service or a surface, and no
service a surface.  Beside that, a package imports the standard library,
itself, and what is named for it here.

The kernel that mounts all of them as plugins is firebox, a package of its
own (PyPI, ``firebox``).  A component does not import it: a package is made
mountable by a plugin beside it, in a service or a surface, and only
those name firebox.  A new package, and a new thing
that one may import, is added here on purpose.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PACKAGES = Path(__file__).resolve().parents[1] / "src" / "tinderbox"

COMPONENTS: dict[str, set[str]] = {
    "log": set(),
    "host": {"charter"},
    "actors": {"charter", "pydantic_ai", "jinja2", "ag_ui"},
    "knowledge": {"pydantic"},
    "gate": {"charter"},
    "identity": {"jwt", "pwdlib"},
    "trajectory": {"ag_ui"},
}

COMMANDS = {"typer"}
"""What the module of a package that runs it from a shell, ``__main__``,
may import beside what the package may: the commands are Typer's.  No
other module of a package imports it, so a package that is used as a
library needs no Typer."""
"""For each component, the packages outside the standard library that it may
import."""

SERVICES: dict[str, tuple[set[str], set[str]]] = {
    "service": ({"knowledge", "gate", "identity"}, {"charter", "pydantic", "firebox", "yaml"}),
    "runtime": ({"log", "host", "actors", "gate", "trajectory"}, {"charter", "pydantic_ai", "firebox", "yaml"}),
}
"""For each service, the components that it combines, and the packages outside
the standard library that it may import."""

SURFACES: dict[str, tuple[set[str], set[str]]] = {
    "rest": ({"service", "runtime", "knowledge", "gate", "identity", "host", "trajectory"}, {"fastapi", "starlette", "pydantic", "charter", "uvicorn", "firebox"}),
    "tools": ({"service", "runtime", "knowledge", "gate", "actors"}, {"pydantic_ai", "firebox"}),
    "bridge": ({"service", "runtime", "knowledge", "gate", "host", "log"}, {"charter", "pydantic", "firebox"}),
    "mcp": ({"runtime", "actors"}, {"pydantic_ai", "pydantic", "fastmcp", "firebox"}),
    "limits": ({"runtime"}, {"pydantic", "firebox"}),
    "promotion": ({"service", "knowledge", "gate"}, {"pydantic", "firebox"}),
    "schedule": ({"runtime"}, {"charter", "pydantic", "firebox"}),
}
"""For each surface, the services and the components that it may import, and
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
            # The commands of a package are Typer's, in the one module that runs it from a shell.
            if not (parts[0] in COMMANDS and where.endswith("/__main__.py")):
                found.append(f"{where} imports {name}")
    return found


def test_only_the_commands_of_a_package_import_typer() -> None:
    """Typer is for the module that runs a package from a shell, and that
    module is imported by no other: a package used as a library, a component
    above all, needs none of it."""
    for package in (*COMPONENTS, *SERVICES, *SURFACES):
        found = imports(package)
        assert [where for where, name in found if name.split(".")[0] in COMMANDS and not where.endswith("/__main__.py")] == [], package
        assert [where for where, name in found if name.endswith(".__main__") and not where.endswith("/__main__.py")] == [], package
    with_commands = sorted(package for package in (*COMPONENTS, *SERVICES, *SURFACES) if (PACKAGES / package / "__main__.py").is_file())
    assert with_commands == ["gate", "identity", "log", "rest", "runtime", "service"]
    for package in with_commands:
        assert any(name == "typer" for where, name in imports(package) if where.endswith("/__main__.py")), f"the commands of {package} are Typer's"


def test_each_package_is_of_one_kind_and_there_is_no_module_at_the_top() -> None:
    kinds = [*COMPONENTS, *SERVICES, *SURFACES]
    assert sorted(path.name for path in PACKAGES.iterdir() if path.name != "__pycache__") == sorted(kinds)
    assert len(kinds) == len(set(kinds)) and all((PACKAGES / package).is_dir() for package in kinds)


def test_no_component_imports_another_package_of_tinderbox() -> None:
    assert [found for component, others in COMPONENTS.items() for found in wrong(component, set(), others)] == []


def test_a_service_imports_components_and_nothing_above_it() -> None:
    for service, (components, others) in SERVICES.items():
        assert components <= set(COMPONENTS), f"{service} combines components"
        assert wrong(service, components, others) == []


def test_a_surface_imports_services_and_components_and_no_surface() -> None:
    for surface, (below, others) in SURFACES.items():
        assert below <= set(COMPONENTS) | set(SERVICES), f"{surface} is over services and components"
        assert wrong(surface, below, others) == []


def test_a_service_and_a_surface_keep_no_store() -> None:
    """Every durable thing is in a component: a service and a surface open no
    database of their own."""
    for package in (*SERVICES, *SURFACES):
        opened = [where for where, name in imports(package) if name.split(".")[0] in ("sqlite3", "dbm", "shelve", "pickle")]
        assert opened == [], f"{package} keeps a store"


def test_no_component_imports_the_kernel() -> None:
    """A component runs alone, with no kernel: firebox is for the services and
    the surfaces, whose plugins mount the components."""
    assert all("firebox" not in others for others in COMPONENTS.values())
    assert [found for component in COMPONENTS for found in (f"{where} imports {name}" for where, name in imports(component) if name.split(".")[0] == "firebox")] == []
