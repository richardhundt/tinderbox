"""``Turn`` data structure and schema helpers (see ``docs/actors.md``)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, TypedDict

from flint.engine.types import Record, Template
from flint.model.identity import canonical_json
from flint.model.protocol import Protocol

MEMBERS = frozenset({"protocol", "role", "templates", "record"})


class Turn(TypedDict):
    """Payload passed to an actor when its role can send in an enactment.

    Constructed by the host and read by actors without importing the host.

    Attributes:
        protocol: Content hash of the protocol.
        role: Name of the acting role.
        templates: Non-empty list of message templates the role can currently send.
        record: The role's local record (only messages it sent or received).
    """

    protocol: str
    role: str
    templates: list[Template]
    record: Record


def validate_turn(protocol: Protocol, turn: object) -> Turn:
    """Validate that ``turn`` has the ``Turn`` shape and matches ``protocol``.

    Structural validation of ``templates`` and ``record`` contents is left to
    flint-lang.

    Returns:
        ``turn`` typed as ``Turn``.

    Raises:
        ValueError: If ``turn`` lacks exact required keys, has a mismatched
            protocol hash or unknown role, has an empty/non-list ``templates``,
            or has a non-mapping ``record``.
    """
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
    return turn  # type: ignore[return-value]  # All required Turn keys and types have been validated above.


def template_values(template: Template) -> dict[str, Any]:
    """Return all bound inputs of ``template``: ``template["keys"]`` merged with ``template["in"]``.

    In ``flint-lang`` templates, ``@key`` parameters live in ``template["keys"]``
    while non-key ``in`` parameters live in ``template["in"]``. This helper
    exposes both uniformly.
    """
    return {**template["keys"], **template["in"]}


def record_values(record: Record) -> dict[str, Any]:
    """Return every parameter bound in ``record``, merging entry ``@key`` bindings
    from ``record["entry"]`` with cell values from ``record["cells"]``."""
    values: dict[str, Any] = dict(record["entry"])
    for cell in record["cells"]:
        values.update(cell["values"])
    return values


def turn_values(turn: Turn, message: str | None = None) -> dict[str, Any]:
    """Return all bound parameter values available in ``turn`` (including ``@key`` parameters).

    When ``message`` is given, returns ``template_values(template)`` for the
    matching enabled template (raising ``KeyError`` if absent). When ``message``
    is ``None``, merges ``record_values(turn["record"])`` with every enabled
    template's ``keys`` and ``in`` bindings.
    """
    if message is not None:
        for template in turn["templates"]:
            if template["message"] == message:
                return template_values(template)
        raise KeyError(message)
    values = record_values(turn["record"])
    for template in turn["templates"]:
        values.update(template["keys"])
        values.update(template["in"])
    return values


def template_of(turn: Turn, message: object, keys: object) -> Template | None:
    """Return the template in ``turn`` matching ``message`` and ``keys``, or ``None``.

    Key equality uses ``canonical_json``, matching flint-lang's value equality.
    """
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


def is_nullable(schema: Mapping[str, Any]) -> bool:
    """Return whether the flint-lang parameter JSON Schema ``schema`` permits ``null``."""
    kinds = schema.get("type")
    if kinds == "null" or (isinstance(kinds, list) and "null" in kinds):
        return True
    return any(isinstance(part, Mapping) and part.get("type") == "null" for part in schema.get("anyOf", []))


def describe_schema(schema: Mapping[str, Any]) -> str:
    """Return a concise human- and model-readable type description for ``schema`` (charter type name or enum values)."""
    if "enum" in schema:
        words = "one of " + ", ".join(json.dumps(value, ensure_ascii=False) for value in schema["enum"] if value is not None)
    elif "x-type" in schema:
        words = str(schema["x-type"])
    else:
        kinds = schema.get("type")
        named = [name for name in (kinds if isinstance(kinds, list) else [kinds]) if name != "null"]
        first = str(named[0]) if len(named) > 0 else ""
        words = _NAMES.get(first, first) if first != "" else "a value"
    return words + " or null" if is_nullable(schema) else words
