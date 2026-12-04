"""The map of the system's primitives is a file that YAML reads, and what
it names is there (``docs/contributing/architecture/primitives.yaml``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
MAP = ROOT / "docs" / "contributing" / "architecture" / "primitives.yaml"
MEMBERS = ["adrs", "code", "docs", "group", "id", "name", "summary"]
"""What each primitive declares, ``adrs`` too when no record shapes it."""


def primitives() -> dict[str, Any]:
    made: dict[str, Any] = yaml.safe_load(MAP.read_text(encoding="utf-8"))
    return made


def test_the_map_is_read_by_a_yaml_parser() -> None:
    made = primitives()
    assert sorted(made) == ["groups", "primitives", "version"]
    assert made["primitives"]


def test_each_primitive_declares_its_members_and_a_group_that_is_there() -> None:
    made = primitives()
    groups = {group["id"] for group in made["groups"]}
    ids = [primitive["id"] for primitive in made["primitives"]]
    assert len(ids) == len(set(ids))
    for primitive in made["primitives"]:
        assert sorted(primitive) == MEMBERS, primitive["id"]
        assert primitive["group"] in groups, primitive["id"]
        assert isinstance(primitive["summary"], str) and primitive["summary"].strip(), primitive["id"]


def test_each_path_that_a_primitive_names_is_there() -> None:
    gone = [
        f"{primitive['id']}: {path}"
        for primitive in primitives()["primitives"]
        for kind in ("code", "docs", "adrs")
        for path in primitive[kind]
        if not (ROOT / path).exists()
    ]
    assert gone == []
