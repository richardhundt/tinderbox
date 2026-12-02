"""The forms of the entries that a host writes to its log (``docs/host.md``):
an entry of a message, and an entry of a turn that is parked or released."""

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

TURN_FORM = "host.turn/1"
"""The name of the form of an entry of a turn."""

PARKED = "parked"
"""An entry of a turn that is not asked again until somebody acts."""

RELEASED = "released"
"""An entry of a parked turn that the operator has asked again."""

RELEASED_MEMBERS = frozenset({"form", "kind", "protocol", "role", "keys"})
PARKED_MEMBERS = RELEASED_MEMBERS | {"cause", "error", "why", "reason", "attempts"}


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


class Parked(TypedDict):
    """A turn that is not asked again until somebody acts: what the
    operator is told, and what the log keeps.  ``keys`` names the
    enactment: the value of each entry key.  ``cause`` is the offset of the
    entry that led to the turn, or ``None``.  ``error`` and ``why`` are of
    the last failure.  ``reason`` is ``permanent`` for a failure of that
    kind, and ``exhausted`` for a transient one that the policy gave up
    after ``attempts`` asks."""

    protocol: str
    role: str
    keys: dict[str, Any]
    cause: int | None
    error: str
    why: str
    reason: Literal["permanent", "exhausted"]
    attempts: int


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


def parked_entry(parked: Mapping[str, Any]) -> dict[str, Any]:
    """The entry of a turn that is parked."""
    return {"form": TURN_FORM, "kind": PARKED, **parked}


def released_entry(protocol: str, role: str, keys: Mapping[str, Any]) -> dict[str, Any]:
    """The entry of a parked turn that is released."""
    return {"form": TURN_FORM, "kind": RELEASED, "protocol": protocol, "role": role, "keys": dict(keys)}


def checked_turn(value: Mapping[str, Any], offset: int) -> Mapping[str, Any]:
    """*value*, the entry of a turn at *offset* of a log, having checked
    its form."""
    where = f"the entry at offset {offset}"
    kind = value.get("kind")
    if kind not in (PARKED, RELEASED):
        raise LogDoesNotFit(f"{where} has the kind {kind!r}, not 'parked' or 'released'")
    members = PARKED_MEMBERS if kind == PARKED else RELEASED_MEMBERS
    if set(value) != members:
        raise LogDoesNotFit(f"{where} is not an entry of a {kind} turn: an object with exactly {sorted(members)} is expected")
    if not isinstance(value["protocol"], str) or not isinstance(value["role"], str) or not isinstance(value["keys"], Mapping):
        raise LogDoesNotFit(f"{where}: a turn names a protocol, a role and the keys of an enactment")
    if kind == PARKED:
        fits = (
            (value["cause"] is None or isinstance(value["cause"], int))
            and isinstance(value["error"], str)
            and isinstance(value["why"], str)
            and value["reason"] in ("permanent", "exhausted")
            and isinstance(value["attempts"], int)
        )
        if not fits:
            raise LogDoesNotFit(f"{where}: a parked turn has a cause, an error, why, a reason and a count of attempts")
    return value
