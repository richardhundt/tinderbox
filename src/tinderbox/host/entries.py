"""The form of an entry that a host writes to its log (``docs/host.md``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypedDict

FORM = "host.entry/1"
"""The name of the form, in each entry."""

SENT = "sent"
"""An entry of a message that a role of this host sent."""

RECEIVED = "received"
"""An entry of a message that a role of this host received."""

MEMBERS = frozenset({"form", "kind", "role", "seed", "message", "envelope"})


class Entry(TypedDict):
    """One message in the record of one role: the role sent it, or the role
    received it.  ``message`` is a sent message of flint-lang, with each
    value in its normal form.  ``seed`` is the seed of the record.
    ``envelope`` is the caller's: the host does not read it."""

    form: str
    kind: Literal["sent", "received"]
    role: str
    seed: dict[str, Any]
    message: dict[str, Any]
    envelope: dict[str, Any]


class LogDoesNotFit(Exception):
    """The log has an entry that this host cannot take: it is not an entry
    of a host, or it is of a protocol or a role that the host was not
    given, or the record of its role refuses it."""


def entry(kind: Literal["sent", "received"], role: str, seed: Mapping[str, Any], message: Mapping[str, Any], envelope: Mapping[str, Any]) -> Entry:
    """An entry, from its parts."""
    return {"form": FORM, "kind": kind, "role": role, "seed": dict(seed), "message": dict(message), "envelope": dict(envelope)}


def checked(value: object, offset: int) -> Entry:
    """*value*, the entry at *offset* of a log, having checked its form.
    What its message holds is the engine's to check."""
    where = f"the entry at offset {offset}"
    if not isinstance(value, Mapping) or set(value) != MEMBERS:
        raise LogDoesNotFit(f"{where} is not an entry of a host: an object with exactly {sorted(MEMBERS)} is expected")
    if value["form"] != FORM:
        raise LogDoesNotFit(f"{where} has the form {value['form']!r}, not {FORM!r}")
    if value["kind"] not in (SENT, RECEIVED):
        raise LogDoesNotFit(f"{where} has the kind {value['kind']!r}, not 'sent' or 'received'")
    if not isinstance(value["role"], str):
        raise LogDoesNotFit(f"{where}: its role is not a name")
    for member in ("seed", "message", "envelope"):
        if not isinstance(value[member], Mapping):
            raise LogDoesNotFit(f"{where}: its {member} is not an object")
    if not isinstance(value["message"].get("protocol"), str) or not isinstance(value["message"].get("message"), str):
        raise LogDoesNotFit(f"{where}: its message does not name a protocol and a message")
    return value  # type: ignore[return-value]  # each member was checked
