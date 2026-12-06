"""The turn: what an actor is called with (``docs/actors.md``)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, TypedDict

from flint.engine.types import Record, Template
from flint.model.identity import canonical_json
from flint.model.protocol import Protocol

MEMBERS = frozenset({"protocol", "role", "templates", "record"})


class Turn(TypedDict):
    """One enactment in which a role can send: the hash of the protocol,
    the role, the message templates that the role can send now, and the
    record of the role, which has only what the role sent or received.  A
    host makes the turn.  This piece reads it and does not import the
    host."""

    protocol: str
    role: str
    templates: list[Template]
    record: Record


def checked(protocol: Protocol, turn: object) -> Turn:
    """*turn*, after checking that it has the form of a turn and is a turn
    of *protocol*; raises ``ValueError`` otherwise.  flint-lang, not this
    function, checks what the templates and the record hold."""
    if not isinstance(turn, Mapping) or set(turn) != MEMBERS:
        raise ValueError(f"a turn: an object with exactly {sorted(MEMBERS)} is expected")
    if turn["protocol"] != protocol.content_hash:
        raise ValueError(f"a turn: it is of protocol {turn['protocol']!r}, and this is protocol '{protocol.name}' ({protocol.content_hash})")
    if turn["role"] not in {declared.name for declared in protocol.roles}:
        raise ValueError(f"a turn: {turn['role']!r} is not a role of protocol '{protocol.name}'")
    if not isinstance(turn["templates"], list) or len(turn["templates"]) == 0:
        raise ValueError("a turn: its templates are a list of one or more message templates")
    if not isinstance(turn["record"], Mapping):
        raise ValueError("a turn: its record is an object")
    return turn  # type: ignore[return-value]  # each member was checked


def template_of(turn: Turn, message: object, keys: object) -> Template | None:
    """The template of *turn* that has this *message* and these *keys*, or
    ``None``.  Two sets of keys are the same when their canonical JSON is
    the same text, which is flint-lang's equality of values."""
    if not isinstance(keys, Mapping):
        return None
    try:
        wanted = canonical_json(dict(keys))
    except (TypeError, ValueError):
        return None
    for template in turn["templates"]:
        if template["message"] == message and canonical_json(dict(template["keys"])) == wanted:
            return template
    return None


_NAMES = {"string": "String", "integer": "Integer", "number": "Float", "boolean": "Boolean", "array": "a list", "object": "an object"}


def nullable(schema: Mapping[str, Any]) -> bool:
    """Whether the JSON Schema *schema*, one that flint-lang publishes for a
    parameter, accepts ``null``."""
    kinds = schema.get("type")
    if kinds == "null" or (isinstance(kinds, list) and "null" in kinds):
        return True
    return any(isinstance(part, Mapping) and part.get("type") == "null" for part in schema.get("anyOf", []))


def kind(schema: Mapping[str, Any]) -> str:
    """A few words for a person or a model on what *schema* accepts: the
    name of the type as a charter has it, or the values of an
    enumeration."""
    if "enum" in schema:
        words = "one of " + ", ".join(json.dumps(value, ensure_ascii=False) for value in schema["enum"] if value is not None)
    elif "x-type" in schema:
        words = str(schema["x-type"])
    else:
        kinds = schema.get("type")
        named = [name for name in (kinds if isinstance(kinds, list) else [kinds]) if name != "null"]
        first = str(named[0]) if len(named) > 0 else ""
        words = _NAMES.get(first, first) if first != "" else "a value"
    return words + " or null" if nullable(schema) else words
