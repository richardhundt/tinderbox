"""Log entry schemas and validators for host messages and turn parking/release (``docs/host.md``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypedDict

FORM = "host.entry/1"
"""Schema identifier for message entries (``"host.entry/1"``)."""

SENT = "sent"
"""Entry kind for a message sent by a local role."""

RECEIVED = "received"
"""Entry kind for a message received by a local role."""

MEMBERS = frozenset({"form", "kind", "role", "seed", "message", "envelope"})

TURN_FORM = "host.turn/1"
"""Schema identifier for turn lifecycle entries (``"host.turn/1"``)."""

PARKED = "parked"
"""Entry kind for a turn parked until released by an operator or superseded by a new message."""

RELEASED = "released"
"""Entry kind for a parked turn released by an operator for redispatch."""

RELEASED_MEMBERS = frozenset({"form", "kind", "protocol", "role", "keys"})
PARKED_MEMBERS = RELEASED_MEMBERS | {"cause", "error", "why", "reason", "attempts"}

PROTOCOL_FORM = "host.protocol/1"
"""Schema identifier for self-describing protocol definition entries (``"host.protocol/1"``)."""

DEFINED = "defined"
"""Entry kind for a protocol definition recorded in the log."""

PROTOCOL_MEMBERS = frozenset({"form", "kind", "protocol", "body"})


class HostEntry(TypedDict):
    """Log entry representing a single sent or received message in a role's record.

    Attributes:
        form: Schema identifier (``FORM``).
        kind: ``"sent"`` or ``"received"``.
        role: Local role whose record this entry updates.
        seed: Seed of the role's record.
        message: Normalized ``charter`` sent message.
        envelope: Caller-owned metadata; opaque to the host.
    """

    form: str
    kind: Literal["sent", "received"]
    role: str
    seed: dict[str, Any]
    message: dict[str, Any]
    envelope: dict[str, Any]


class Parked(TypedDict):
    """Metadata for a parked turn, persisted in the log and passed to escalation handlers.

    Attributes:
        protocol: Protocol content hash.
        role: Role name.
        keys: Entry-key values identifying the enactment.
        cause: Offset of the triggering log entry, or ``None``.
        error: Exception class name of the final failure.
        why: Exception message string of the final failure.
        reason: ``"permanent"`` for an immediate permanent failure, or
            ``"exhausted"`` after transient retries ran out.
        attempts: Total number of attempts made before parking.
    """

    protocol: str
    role: str
    keys: dict[str, Any]
    cause: int | None
    error: str
    why: str
    reason: Literal["permanent", "exhausted"]
    attempts: int


class InvalidLogEntryError(Exception):
    """Raised when a log entry cannot be replayed into this host's records.

    Occurs if an entry has an invalid schema, references a protocol or role
    unknown to the host, or is rejected by the role's record.
    """


def make_entry(kind: Literal["sent", "received"], role: str, seed: Mapping[str, Any], message: Mapping[str, Any], envelope: Mapping[str, Any]) -> HostEntry:
    """Build a message ``HostEntry`` dict from its components."""
    return {"form": FORM, "kind": kind, "role": role, "seed": dict(seed), "message": dict(message), "envelope": dict(envelope)}


def validate_entry(value: object, offset: int) -> HostEntry:
    """Validate that *value* at *offset* matches the ``HostEntry`` schema and return it.

    The engine validates the message payload separately.

    Raises:
        InvalidLogEntryError: If *value* does not match the ``host.entry/1`` schema.
    """
    where = f"the entry at offset {offset}"
    if not isinstance(value, Mapping) or set(value) != MEMBERS:
        raise InvalidLogEntryError(f"{where} is not an entry of a host: an object with exactly {sorted(MEMBERS)} is expected")
    if value["form"] != FORM:
        raise InvalidLogEntryError(f"{where} has the form {value['form']!r}, not {FORM!r}")
    if value["kind"] not in (SENT, RECEIVED):
        raise InvalidLogEntryError(f"{where} has the kind {value['kind']!r}, not 'sent' or 'received'")
    if not isinstance(value["role"], str):
        raise InvalidLogEntryError(f"{where}: its role is not a name")
    for member in ("seed", "message", "envelope"):
        if not isinstance(value[member], Mapping):
            raise InvalidLogEntryError(f"{where}: its {member} is not an object")
    if not isinstance(value["message"].get("protocol"), str) or not isinstance(value["message"].get("message"), str):
        raise InvalidLogEntryError(f"{where}: its message does not name a protocol and a message")
    return value  # type: ignore[return-value]  # All required fields have been validated.


def parked_entry(parked: Mapping[str, Any]) -> dict[str, Any]:
    """Build a ``host.turn/1`` log entry for a parked turn."""
    return {"form": TURN_FORM, "kind": PARKED, **parked}


def released_entry(protocol: str, role: str, keys: Mapping[str, Any]) -> dict[str, Any]:
    """Build a ``host.turn/1`` log entry releasing a parked turn."""
    return {"form": TURN_FORM, "kind": RELEASED, "protocol": protocol, "role": role, "keys": dict(keys)}


def validate_turn_entry(value: Mapping[str, Any], offset: int) -> Mapping[str, Any]:
    """Validate that *value* at *offset* matches a parked or released turn entry and return it.

    Raises:
        InvalidLogEntryError: If *value* does not match the ``host.turn/1`` schema.
    """
    where = f"the entry at offset {offset}"
    kind = value.get("kind")
    if kind not in (PARKED, RELEASED):
        raise InvalidLogEntryError(f"{where} has the kind {kind!r}, not 'parked' or 'released'")
    members = PARKED_MEMBERS if kind == PARKED else RELEASED_MEMBERS
    if set(value) != members:
        raise InvalidLogEntryError(f"{where} is not an entry of a {kind} turn: an object with exactly {sorted(members)} is expected")
    if not isinstance(value["protocol"], str) or not isinstance(value["role"], str) or not isinstance(value["keys"], Mapping):
        raise InvalidLogEntryError(f"{where}: a turn names a protocol, a role and the keys of an enactment")
    if kind == PARKED:
        fits = (
            (value["cause"] is None or isinstance(value["cause"], int))
            and isinstance(value["error"], str)
            and isinstance(value["why"], str)
            and value["reason"] in ("permanent", "exhausted")
            and isinstance(value["attempts"], int)
        )
        if not fits:
            raise InvalidLogEntryError(f"{where}: a parked turn has a cause, an error, why, a reason and a count of attempts")
    return value


def protocol_entry(protocol: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Build a ``host.protocol/1`` log entry recording a protocol's canonical body."""
    return {"form": PROTOCOL_FORM, "kind": DEFINED, "protocol": protocol, "body": dict(body)}


def validate_protocol_entry(value: Mapping[str, Any], offset: int) -> Mapping[str, Any]:
    """Validate that *value* at *offset* matches the ``host.protocol/1`` schema.

    Raises:
        InvalidLogEntryError: If *value* does not match the ``host.protocol/1`` schema.
    """
    where = f"the entry at offset {offset}"
    if set(value) != PROTOCOL_MEMBERS:
        raise InvalidLogEntryError(f"{where} is not a protocol entry: an object with exactly {sorted(PROTOCOL_MEMBERS)} is expected")
    if value["form"] != PROTOCOL_FORM:
        raise InvalidLogEntryError(f"{where} has the form {value['form']!r}, not {PROTOCOL_FORM!r}")
    if value["kind"] != DEFINED:
        raise InvalidLogEntryError(f"{where} has the kind {value['kind']!r}, not 'defined'")
    if not isinstance(value["protocol"], str) or not isinstance(value["body"], Mapping):
        raise InvalidLogEntryError(f"{where}: a protocol entry names a protocol hash and a canonical body object")
    return value
