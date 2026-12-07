"""Protocol host maintaining per-role enactment records backed by a log and ``StateStore``.

The log is the source of truth. Beside the log, the host maintains keyed
enactment rows in a ``StateStore`` (``state.py``) so callers can query one
enactment at a time without caching records in memory between calls.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Protocol as Port, TypedDict

from charter.engine import Engine
from charter.engine.types import ACCEPTED, Outcome, Record, Template
from charter.model.check import type_problem
from charter.model.identity import canonical_json
from charter.model.models import MessageDefinition
from charter.model.normal_form import normalize_value
from charter.model.protocol import Protocol

from tinderbox.host.entries import (
    FORM,
    PARKED,
    PROTOCOL_FORM,
    RECEIVED,
    RELEASED,
    SENT,
    TURN_FORM,
    InvalidLogEntryError,
    Parked,
    make_entry,
    parked_entry,
    protocol_entry,
    released_entry,
    validate_entry,
    validate_protocol_entry,
    validate_turn_entry,
)
from tinderbox.host.state import Mark, MemoryState, Row, StateMismatchError, StateStore

BATCH = 500
"""Number of log entries read per startup batch; modified state rows are flushed once per batch."""


class LogEntry(Port):
    """Minimal view of a log entry returned by ``Log.read``: its ``offset`` and ``value``."""

    @property
    def offset(self) -> int: ...

    @property
    def value(self) -> Any: ...


class Log(Port):
    """Minimal log protocol required by ``Host``.

    Implemented by ``tinderbox.log`` without requiring a direct import.
    """

    def append(self, value: Any) -> int: ...

    def read(self, start: int, limit: int) -> Sequence[LogEntry]: ...


class ConcurrentWriterError(Exception):
    """Raised when another writer has appended to this host's log.

    A log may have only one active host writer at a time so each agent sends
    from a single copy of its record (``charter`` principle 3). Once raised,
    the host refuses all subsequent mutating calls.
    """


class SubmitResult(TypedDict):
    """Result of ``Host.submit``.

    Attributes:
        outcome: Engine decision outcome.
        offset: Log offset of the sent entry if ``outcome`` is ``"accepted"``,
            otherwise ``None``.
        delivery: Engine receive outcome if the receiver is also hosted here
            and the send was accepted, otherwise ``None``.
    """

    outcome: Outcome
    offset: int | None
    delivery: Outcome | None


class ReceiveResult(TypedDict):
    """Result of ``Host.receive``.

    Attributes:
        outcome: Engine receive outcome.
        offset: Log offset of the received entry if ``outcome`` is
            ``"accepted"``, otherwise ``None``.
    """

    outcome: Outcome
    offset: int | None


class Turn(TypedDict):
    """Input passed to an actor for one enactment (``docs/actors.md``).

    Attributes:
        protocol: Protocol content hash.
        role: Role name.
        templates: Message templates currently enabled for the role.
        record: Role's record containing only messages it has sent or received.
    """

    protocol: str
    role: str
    templates: list[Template]
    record: Record


def template_values(template: Template) -> dict[str, Any]:
    """Return all bound inputs of *template*: ``template["keys"]`` merged with ``template["in"]``.

    In ``charter`` templates, ``@key`` parameters live in ``template["keys"]``
    while non-key ``in`` parameters live in ``template["in"]``. This helper
    exposes both in a single mapping so actors can read any input parameter
    uniformly.
    """
    return {**template["keys"], **template["in"]}


def record_values(record: Record) -> dict[str, Any]:
    """Return every parameter bound in *record*, merging entry ``@key`` bindings
    from ``record["entry"]`` with cell values from ``record["cells"]``."""
    values: dict[str, Any] = dict(record["entry"])
    for cell in record["cells"]:
        values.update(cell["values"])
    return values


def turn_values(turn: Turn, message: str | None = None) -> dict[str, Any]:
    """Return all bound parameter values available in *turn* (including ``@key`` parameters).

    When *message* is given, returns ``template_values(template)`` for the
    matching enabled template (raising ``KeyError`` if *message* is not among
    ``turn["templates"]``). When *message* is ``None``, merges
    ``record_values(turn["record"])`` with every enabled template's ``keys``
    and ``in`` bindings.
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


class UndeliveredMessage(TypedDict):
    """Local-to-local message rejected by its receiver's record on this host.

    Attributes:
        offset: Log offset of the sent entry.
        outcome: Engine outcome explaining why the receiver rejected it.
    """

    offset: int
    outcome: Outcome


class Host:
    """Manages per-role enactment records as a fold over an append-only log.

    Maintains an isolated record per ``(protocol, role, enactment)`` matching
    ``charter``'s peer model. Even when both sender and receiver are roles
    on the same ``Host``, a message is sent from the sender's record and
    delivered into the receiver's record, ensuring identical behavior to
    separate hosts.

    Materialized rows are stored in *state* (defaulting to in-memory
    ``MemoryState``) and flushed once per call after the corresponding log
    entries are appended. On startup, the host validates *state* against *log*
    and *roles* (raising ``StateMismatchError`` on mismatch), replays any entries
    past the stored mark, and delivers any local-to-local sends that have not
    yet reached their receiver (appending a delivery entry for each).

    Args:
        log: Append-only log serving as the source of truth.
        roles: Iterable of ``(protocol, role_name)`` pairs hosted here.
        state: Optional ``StateStore`` for materialized records; defaults to
            ``MemoryState``.
    """

    undelivered: list[UndeliveredMessage]
    """Local-to-local messages rejected by their receiver since this host started.

    Always empty for protocols verified as safe.
    """

    def __init__(self, log: Log, roles: Iterable[tuple[Protocol, str]], state: StateStore | None = None) -> None:
        self._log = log
        self._state: StateStore = state if state is not None else MemoryState()
        self._engines: dict[str, Engine] = {}
        self._protocols: dict[str, Protocol] = {}
        self._messages: dict[str, dict[str, MessageDefinition]] = {}
        self._entry_keys: dict[str, list[str]] = {}
        self._types: dict[str, dict[str, Any]] = {}
        self._roles_set: set[tuple[str, str]] = set()
        self._configured_names: dict[str, set[str]] = {}
        self._configured_full: set[str] = set()
        self._draining: set[str] = set()
        self._recorded_protocols: set[str] = set()
        self._changed_protocols: dict[str, dict[str, Any]] = {}
        for protocol, role in roles:
            if not isinstance(protocol, Protocol):
                raise ValueError(f"a host takes a role of a protocol, not of {protocol!r}")
            if role not in {declared.name for declared in protocol.roles}:
                raise ValueError(f"{role!r} is not a role of protocol '{protocol.name}'")
            self._register_protocol(protocol, (role,), draining=False)
            self._configured_names.setdefault(protocol.name, set()).add(role)
        for protocol in list(self._protocols.values()):
            declared = {r.name for r in protocol.roles}
            if declared and declared <= self._configured_names.get(protocol.name, set()):
                self._configured_full.add(protocol.name)
        # Canonical JSON representation of hosted (protocol_hash, role) pairs for state validation.
        self._roles_json = self._compute_roles_json()
        self._lock = threading.RLock()
        self._stopped: ConcurrentWriterError | None = None
        self._next = 0
        self._last: object = None
        """Log entry value immediately preceding ``_next``."""
        self._changed: dict[tuple[str, str, bytes], Row] = {}
        """Rows modified during the current operation, pending flush to state."""
        self._undelivered_offset: int | None = None
        """Offset of the earliest sent entry not yet offered to its local receiver, or ``None`` if all are delivered."""
        self._written_at: tuple[int, int] | None = None
        self.undelivered = []
        self._start()

    # -- Public queries and mutations --------------------------------------------------

    @property
    def protocols(self) -> dict[str, Protocol]:
        """All protocols hosted here (active and draining), keyed by content hash."""
        with self._lock:
            return dict(self._protocols)

    @property
    def draining_protocols(self) -> frozenset[str]:
        """Content hashes of historical protocol versions recovered from the log for draining."""
        with self._lock:
            return frozenset(self._draining)

    def _compute_roles_json(self) -> str:
        return json.dumps(sorted([found, role] for found, role in self._roles_set), separators=(",", ":"))

    def _register_protocol(self, protocol: Protocol, role_names: Iterable[str], *, draining: bool) -> None:
        found = protocol.content_hash
        if found not in self._engines:
            self._engines[found] = Engine(protocol)
            self._protocols[found] = protocol
            self._messages[found] = {message.name: message for message in protocol.messages}
            self._entry_keys[found] = sorted(protocol.entry_keys())
            self._types[found] = {parameter.name: parameter.type for parameter in protocol.parameters}
            if draining:
                self._draining.add(found)
        for role in role_names:
            self._roles_set.add((found, role))
        self._roles_json = self._compute_roles_json()

    def _draining_roles_for(self, protocol: Protocol) -> set[str]:
        declared = {r.name for r in protocol.roles}
        if protocol.name in self._configured_full:
            return declared
        return declared & self._configured_names.get(protocol.name, set())

    def _ensure_protocol_recorded(self, protocol_hash: str) -> None:
        if protocol_hash in self._recorded_protocols:
            return
        body = self._protocols[protocol_hash].to_body()
        self._append(protocol_entry(protocol_hash, body))
        self._recorded_protocols.add(protocol_hash)
        self._changed_protocols[protocol_hash] = body

    def must_take(self, protocol: str, role: str) -> None:
        """Validate that this host takes *role* of protocol hash *protocol*, raising ``ValueError`` if not."""
        if (protocol, role) not in self._roles_set:
            if protocol not in self._engines:
                self._raise_unknown_protocol(protocol)
            raise ValueError(f"this host does not take the role {role!r} of protocol '{self._engines[protocol].protocol.name}'")

    def records(self, protocol: str, role: str) -> list[Record]:
        """Return all records for *role* across enactments in creation order.

        Callers must treat returned records as read-only. Reads every row for
        the role; use ``record()`` to fetch a single enactment.
        """
        with self._lock:
            self.must_take(protocol, role)
            return [row.record for row in self._state.rows(protocol, role)]

    def record(self, protocol: str, role: str, keys: Mapping[str, Any]) -> Record | None:
        """Return the record of *role* in the enactment identified by *keys*, or ``None`` if absent."""
        with self._lock:
            self.must_take(protocol, role)
            enactment = self._enactment(self._engines[protocol], keys)
            row = self._row(protocol, role, enactment) if enactment is not None else None
            return None if row is None else row.record

    def turns(self, protocol: str, role: str) -> list[Turn]:
        """Return a ``Turn`` for every enactment where *role* has a record and can currently send.

        Scans only open rows in the state store.
        """
        with self._lock:
            self.must_take(protocol, role)
            engine = self._engines[protocol]
            return [{"protocol": protocol, "role": role, "templates": engine.enabled(row.record, role), "record": row.record} for row in self._state.open_rows(protocol, role)]

    def turn(self, protocol: str, role: str, keys: Mapping[str, Any]) -> Turn | None:
        """Return the current ``Turn`` for *role* in the enactment identified by *keys*, or ``None``.

        *keys* may be a message's keys mapping or entry-key values. Returns
        ``None`` if *role* has no record for that enactment or has no enabled
        message.
        """
        with self._lock:
            self.must_take(protocol, role)
            engine = self._engines[protocol]
            enactment = self._enactment(engine, keys)
            row = self._row(protocol, role, enactment) if enactment is not None else None
            if row is None or not row.open:
                return None
            return {"protocol": protocol, "role": role, "templates": engine.enabled(row.record, role), "record": row.record}

    def opening(self, protocol: str, role: str, seed: Mapping[str, Any] | None = None) -> Turn | None:
        """Return the opening ``Turn`` allowing *role* to start a new enactment, or ``None``.

        Protocols with external parameters require *seed*. Returns ``None`` if
        *role* cannot initiate an enactment or already has a record for the
        enactment identified by *seed*.
        """
        with self._lock:
            self.must_take(protocol, role)
            engine = self._engines[protocol]
            blank = engine.initial_record({} if seed is None else seed)
            enactment = self._enactment(engine, blank["seed"])
            if enactment is not None and self._row(protocol, role, enactment) is not None:
                return None
            templates = engine.enabled(blank, role)
            if len(templates) == 0:
                return None
            return {"protocol": protocol, "role": role, "templates": templates, "record": blank}

    def submit(
        self, role: str, transaction: object, *, seed: Mapping[str, Any] | None = None, envelope: Mapping[str, Any] | None = None
    ) -> SubmitResult:
        """Evaluate *transaction* against *role*'s record and append accepted sends to the log.

        If the engine accepts *transaction*, persists the sent entry, updates
        the sender's record, and delivers the message locally if the receiver
        is also hosted here.

        Args:
            role: Sending role name.
            transaction: Transaction payload to pass to ``Engine.decide``.
            seed: Enactment seed required to start a protocol with external
                parameters. For existing enactments, omit or pass an equal seed.
            envelope: Optional caller-owned metadata persisted with the log
                entry; never inspected by the host.

        Returns:
            A ``SubmitResult`` dict containing the engine outcome, log offset, and
            optional local delivery outcome.
        """
        with self._lock:
            self._check_running()
            engine, given = self._resolve_engine(transaction, "a transaction")
            found = engine.protocol.content_hash
            self.must_take(found, role)
            definition = self._messages[found].get(given["message"])
            if definition is not None and definition.sender != role:
                raise ValueError(f"'{role}' does not send '{definition.name}' of protocol '{engine.protocol.name}': '{definition.sender}' does")
            carried: dict[str, Any] = {}
            for member in ("keys", "out"):
                part = given.get(member)
                if isinstance(part, Mapping):
                    carried.update(part)
            enactment, record = self._record_for(engine, role, carried, seed)
            outcome = engine.decide(record, transaction)
            if outcome["outcome"] != ACCEPTED:
                return {"outcome": outcome, "offset": None, "delivery": None}
            message = engine.sent_message(outcome)
            place = self._require_enactment(engine, enactment)
            entry = make_entry(SENT, role, record["seed"], message, self._validate_envelope(envelope))
            # Validate JSON serialization before recording any protocol entry so invalid envelopes write nothing.
            self._validate_json(entry)
            try:
                self._ensure_protocol_recorded(found)
                offset = self._append(entry)
                # Record the sent offset as undelivered until offered to its local receiver.
                self._undelivered_offset = offset
                self._stage_record(found, role, place, engine.apply(record, outcome))
                delivery = self._deliver(offset, record["seed"], message)
                self._undelivered_offset = None
                return {"outcome": outcome, "offset": offset, "delivery": delivery}
            finally:
                self._write()

    def parked(self) -> list[Parked]:
        """Return currently parked turns in the order they were parked.

        A turn remains parked from its ``parked`` entry until it is released
        or a message updates that role's record in the enactment.
        """
        with self._lock:
            return [row.parked for row in self._state.parked() if row.parked is not None]

    def park(self, parked: Parked) -> int:
        """Append a parking entry for *parked* and return its log offset.

        Raises:
            ValueError: If the role has no record for the referenced enactment.
        """
        with self._lock:
            self._check_running()
            given = validate_turn_entry(parked_entry(parked), self._next)
            key, row = self._resolve_turn_row(given, "a parked turn")
            try:
                offset = self._append(given)
                self._changed[key] = replace(row, parked=parked, parked_at=offset)
                return offset
            finally:
                self._write()

    def release(self, protocol: str, role: str, keys: Mapping[str, Any]) -> int | None:
        """Append a release entry for a parked turn and return its log offset, or ``None`` if not parked."""
        with self._lock:
            self._check_running()
            if (protocol, role) not in self._roles_set:
                return None
            name = self._enactment(self._engines[protocol], keys)
            row = self._row(protocol, role, name) if name is not None else None
            if row is None or row.parked is None:
                return None
            try:
                offset = self._append(released_entry(protocol, role, keys))
                self._changed[row.key] = replace(row, parked=None, parked_at=None)
                return offset
            finally:
                self._write()

    def receive(self, sent: object, *, seed: Mapping[str, Any] | None = None, envelope: Mapping[str, Any] | None = None) -> ReceiveResult:
        """Deliver a sent message from another host into its local receiver's record.

        Tolerates late, out-of-order, and duplicate delivery. *seed* and
        *envelope* behave as in ``submit()``.
        """
        with self._lock:
            self._check_running()
            engine, given = self._resolve_engine(sent, "a sent message")
            found = engine.protocol.content_hash
            definition = self._messages[found].get(given["message"])
            if definition is None:
                # Let the engine report the malformed/unknown message without needing an enactment record.
                return {"outcome": engine.receive(engine.initial_record({} if seed is None else seed), sent), "offset": None}
            try:
                outcome, offset = self._apply_receive(engine, definition.receiver, seed, given, self._validate_envelope(envelope), write=True)
                return {"outcome": outcome, "offset": offset}
            finally:
                self._write()

    # -- Log replay and persistence ----------------------------------------------------

    def _start(self) -> None:
        """Replay log entries past the state mark, then deliver any unoffered local-to-local sends."""
        delivery_cursor = self._resume_from_mark()
        # 1. Fold all log entries written since the stored mark into per-role records.
        while True:
            batch = self._log.read(self._next, BATCH)
            if len(batch) == 0:
                break
            for kept in batch:
                if kept.offset != self._next:
                    raise InvalidLogEntryError(f"the log gave the entry at offset {kept.offset} where offset {self._next} is expected")
                self._fold(kept.offset, kept.value)
                self._next += 1
                self._last = kept.value
            # Local sends in these batches have not been offered yet; preserve the delivery cursor in the mark.
            self._undelivered_offset = delivery_cursor
            self._write()
        # 2. Offer every sent entry from ``delivery_cursor`` onward to its local receiver. Because all
        #    entries have already been folded, previously delivered messages return ``"duplicate"``.
        end = self._next
        while delivery_cursor < end:
            batch = self._log.read(delivery_cursor, BATCH)
            for kept in batch:
                if kept.offset >= end:
                    break
                if kept.value.get("form") == FORM and kept.value.get("kind") == SENT:
                    self._deliver(kept.offset, kept.value["seed"], kept.value["message"])
            delivery_cursor = min(end, batch[-1].offset + 1)
            self._undelivered_offset = delivery_cursor if delivery_cursor < end else None
            self._write()
        self._undelivered_offset = None
        self._write()

    def _resume_from_mark(self) -> int:
        """Validate the stored mark against the log and roles, advance ``_next``, and return the delivery cursor.

        Adding strictly new protocols to an existing state store is permitted:
        because the previous host folded ``log[0 .. mark.offset - 1]`` and
        rejected any protocol not in its role set, the log before ``mark.offset``
        is guaranteed to contain no entries for newly added protocols. Removing
        a role, swapping protocols, or adding a role to an already-present
        protocol still raises ``StateMismatchError``.

        Returns:
            The log offset from which local sends may not yet have been offered
            to their receivers.
        """
        mark = self._state.mark()
        if mark is None:
            return 0
        # Restore historical protocols recorded in the state store before validating roles.
        for proto_hash, body in self._state.protocols().items():
            self._recorded_protocols.add(proto_hash)
            if proto_hash not in self._engines:
                try:
                    proto = Protocol.from_body(body)
                except ValueError as error:
                    raise StateMismatchError(f"cached protocol {proto_hash} in state store is invalid: {error}") from error
                if proto.content_hash != proto_hash:
                    raise StateMismatchError(f"cached protocol hash mismatch in state store: {proto_hash} != {proto.content_hash}")
                if proto.name in self._configured_names:
                    self._register_protocol(proto, self._draining_roles_for(proto), draining=True)
        roles_changed = False
        if mark.roles != self._roles_json:
            stored = _parse_roles_json(mark.roles)
            if stored is None:
                raise StateMismatchError("the state is of a host that takes other roles than this one")
            if mark.offset > 0:
                removed = stored - self._roles_set
                for proto_hash, _ in removed:
                    if proto_hash in self._engines or self._state.has_rows(proto_hash):
                        raise StateMismatchError("the state is of a host that takes other roles than this one")
                stored_protocols = {proto_hash for proto_hash, _ in stored}
                added = self._roles_set - stored
                for proto_hash, _ in added:
                    if proto_hash in stored_protocols and self._state.has_rows(proto_hash):
                        raise StateMismatchError("the state is of a host that takes other roles than this one")
            roles_changed = True
        if mark.offset > 0:
            before = self._log.read(mark.offset - 1, 1)
            if len(before) == 0:
                raise StateMismatchError(f"the state is as of offset {mark.offset}, and the log ends before that: the log has lost entries, or the state is of another log")
            if _digest(before[0].value) != mark.digest:
                raise StateMismatchError(f"the state is as of offset {mark.offset} of another log: the entry before that offset is not the one that the state has")
            self._last = before[0].value
        self._next = mark.offset
        self._written_at = None if roles_changed else (mark.offset, mark.delivered)
        return mark.delivered

    def _write(self) -> None:
        """Flush pending row updates, cached protocols, and the current ``Mark`` to the state store.

        Called once per host operation after its log entries have been appended.
        """
        delivered = self._next if self._undelivered_offset is None else self._undelivered_offset
        if len(self._changed) == 0 and len(self._changed_protocols) == 0 and self._written_at == (self._next, delivered):
            return
        self._state.write(
            list(self._changed.values()),
            Mark(self._next, _digest(self._last) if self._next > 0 else None, self._roles_json, delivered),
            list(self._changed_protocols.items()),
        )
        self._changed.clear()
        self._changed_protocols.clear()
        self._written_at = (self._next, delivered)

    def _fold(self, offset: int, value: object) -> None:
        """Replay the log entry at *offset* into the appropriate role record, protocol cache, or parked state.

        Protocol definition entries (``host.protocol/1``) restore historical
        versions of configured protocol names for draining. Message entries are
        replayed through ``engine.receive``; turn entries park or release the
        corresponding row.
        """
        where = f"the entry at offset {offset}"
        if isinstance(value, Mapping) and value.get("form") == PROTOCOL_FORM:
            given_proto = validate_protocol_entry(value, offset)
            try:
                proto = Protocol.from_body(given_proto["body"])
            except ValueError as error:
                raise InvalidLogEntryError(f"{where}: invalid protocol body: {error}") from error
            if proto.content_hash != given_proto["protocol"]:
                raise InvalidLogEntryError(f"{where}: protocol hash {given_proto['protocol']} does not match body hash {proto.content_hash}")
            if proto.content_hash not in self._engines:
                if proto.name not in self._configured_names:
                    raise InvalidLogEntryError(f"{where} is of the protocol {proto.content_hash}, which this host was not given")
                self._register_protocol(proto, self._draining_roles_for(proto), draining=True)
            self._recorded_protocols.add(proto.content_hash)
            self._changed_protocols[proto.content_hash] = dict(given_proto["body"])
            return
        if isinstance(value, Mapping) and value.get("form") == TURN_FORM:
            given = validate_turn_entry(value, offset)
            try:
                key, row = self._resolve_turn_row(given, where)
            except ValueError as error:
                raise InvalidLogEntryError(str(error)) from error
            if given["kind"] == PARKED:
                parked: Any = {member: given[member] for member in given if member not in ("form", "kind")}  # Fields validated by validate_turn_entry.
                self._changed[key] = replace(row, parked=parked, parked_at=offset)
            elif row.parked is None:
                raise InvalidLogEntryError(f"{where} releases a turn that is not parked")
            else:
                self._changed[key] = replace(row, parked=None, parked_at=None)
            return
        kept = validate_entry(value, offset)
        message = kept["message"]
        engine = self._engines.get(message["protocol"])
        if engine is None:
            raise InvalidLogEntryError(f"{where} is of the protocol {message['protocol']}, which this host was not given")
        definition = self._messages[message["protocol"]].get(message["message"])
        if definition is None:
            raise InvalidLogEntryError(f"{where}: '{message['message']}' is not a message of protocol '{engine.protocol.name}'")
        role = definition.sender if kept["kind"] == SENT else definition.receiver
        if kept["role"] != role:
            raise InvalidLogEntryError(f"{where} says that '{kept['role']}' {kept['kind']} '{definition.name}'; that is '{role}'")
        if (message["protocol"], role) not in self._roles_set:
            raise InvalidLogEntryError(f"{where} is of the role '{role}' of protocol '{engine.protocol.name}', which this host does not take")
        try:
            outcome, _ = self._apply_receive(engine, role, kept["seed"], message, {}, write=False)
        except ValueError as error:
            raise InvalidLogEntryError(f"{where}: {error}") from error
        if outcome["outcome"] != ACCEPTED:
            raise InvalidLogEntryError(f"{where}: the record of '{role}' does not take it: {outcome}")

    def _append(self, value: Mapping[str, Any]) -> int:
        """Append *value* to the log and verify contiguous offset progression.

        Raises:
            ConcurrentWriterError: If the returned offset does not match ``_next``,
                indicating another writer appended first. Permanently halts
                this host instance.
        """
        offset = self._log.append(value)
        if offset != self._next:
            self._stopped = ConcurrentWriterError(
                f"the entry went to offset {offset} of the log, and this host expected offset {self._next}: another writer appended to the log"
            )
            raise self._stopped
        self._next += 1
        self._last = value
        return offset

    def _check_running(self) -> None:
        if self._stopped is not None:
            raise self._stopped

    # -- Enactment record helpers ------------------------------------------------------

    def _row(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        """Return the current ``Row`` for *role* in *enactment* from pending writes or the state store."""
        key = (protocol, role, enactment)
        return self._changed[key] if key in self._changed else self._state.get(protocol, role, enactment)

    def _stage_record(self, protocol: str, role: str, enactment: bytes, record: Record) -> None:
        """Stage an updated *record* for *role* in *enactment*, recomputing ``open`` and clearing any parked turn."""
        can_send = len(self._engines[protocol].enabled(record, role)) > 0
        self._changed[(protocol, role, enactment)] = Row(protocol, role, enactment, record, can_send)

    def _apply_receive(
        self, engine: Engine, role: str, seed: Mapping[str, Any] | None, message: Mapping[str, Any], envelope: Mapping[str, Any], *, write: bool
    ) -> tuple[Outcome, int | None]:
        """Apply *message* to *role*'s record via ``engine.receive``, optionally appending a ``received`` entry first."""
        found = engine.protocol.content_hash
        self.must_take(found, role)
        keys = message.get("keys")
        enactment, record = self._record_for(engine, role, keys if isinstance(keys, Mapping) else {}, seed)
        outcome = engine.receive(record, message)
        if outcome["outcome"] != ACCEPTED:
            return outcome, None
        place = self._require_enactment(engine, enactment)
        offset = None
        if write:
            entry = make_entry(RECEIVED, role, record["seed"], engine.sent_message(outcome), envelope)
            self._validate_json(entry)
            self._ensure_protocol_recorded(found)
            offset = self._append(entry)
        self._stage_record(found, role, place, engine.apply(record, outcome))
        return outcome, offset

    def _deliver(self, offset: int, seed: Mapping[str, Any], message: Mapping[str, Any]) -> Outcome | None:
        """Deliver the sent *message* at *offset* to its receiver if hosted here.

        Already-delivered messages return ``"duplicate"`` without writing;
        other non-accepted outcomes are appended to ``self.undelivered``.
        """
        found = message["protocol"]
        definition = self._messages[found][message["message"]]
        if (found, definition.receiver) not in self._roles_set:
            return None
        outcome, _ = self._apply_receive(self._engines[found], definition.receiver, seed, message, {"sent_at": offset}, write=True)
        if outcome["outcome"] not in (ACCEPTED, "duplicate"):
            self.undelivered.append({"offset": offset, "outcome": outcome})
        return outcome

    def _record_for(self, engine: Engine, role: str, values: Mapping[str, Any], seed: Mapping[str, Any] | None) -> tuple[bytes | None, Record]:
        """Look up *role*'s existing record for *values* keys, or create an initial record from *seed*.

        Returns ``(enactment, record)``, where *enactment* is ``None`` if
        *values* does not form a valid enactment key (allowing the engine to
        report the message error).

        Raises:
            ValueError: If *seed* conflicts with the existing record's seed.
        """
        enactment = self._enactment(engine, values)
        row = self._row(engine.protocol.content_hash, role, enactment) if enactment is not None else None
        if row is None:
            return enactment, engine.initial_record({} if seed is None else seed)
        if seed is not None and canonical_json(engine.initial_record(seed)["seed"]) != canonical_json(row.record["seed"]):
            raise ValueError("another seed: the record of this enactment has a seed, and the seed that is given is not equal to it")
        return enactment, row.record

    def _enactment(self, engine: Engine, values: Mapping[str, Any]) -> bytes | None:
        """Encode *values*'s entry-key values into normalized canonical JSON bytes, or return ``None``.

        Every valid message carries all entry keys (``charter`` ``MSG-9``).
        Returns ``None`` if any entry key is missing or fails type checking.
        """
        types = self._types[engine.protocol.content_hash]
        normalized: dict[str, Any] = {}
        for key in self._entry_keys[engine.protocol.content_hash]:
            if key not in values or type_problem(values[key], types[key], []) is not None:
                return None
            normalized[key] = normalize_value(values[key], types[key])
        return canonical_json(normalized)

    def _resolve_turn_row(self, entry: Mapping[str, Any], context: str) -> tuple[tuple[str, str, bytes], Row]:
        """Resolve the state key and ``Row`` referenced by turn entry *entry*.

        Raises:
            ValueError: If the protocol is unknown or the role has no record
                for that enactment.
        """
        found, role = entry["protocol"], entry["role"]
        if found not in self._engines:
            raise ValueError(f"{context} is of the protocol {found}, which this host was not given")
        name = self._enactment(self._engines[found], entry["keys"])
        row = self._row(found, role, name) if (found, role) in self._roles_set and name is not None else None
        if row is None:
            raise ValueError(f"{context} is of the role {role!r} in an enactment that this host has no record of")
        return row.key, row

    @staticmethod
    def _require_enactment(engine: Engine, enactment: bytes | None) -> bytes:
        if enactment is None:
            raise ValueError(
                f"protocol '{engine.protocol.name}': the engine accepted a message that does not have each entry key; "
                "a protocol that a loader accepts has it (MSG-9)"
            )
        return enactment

    def _resolve_engine(self, payload: object, context: str) -> tuple[Engine, Mapping[str, Any]]:
        """Validate that *payload* names a hosted protocol and message, returning ``(engine, payload)``."""
        if not isinstance(payload, Mapping) or not isinstance(payload.get("protocol"), str) or "message" not in payload:
            raise ValueError(f"{context}: an object that names its 'protocol' and its 'message' is expected")
        if payload["protocol"] not in self._engines:
            self._raise_unknown_protocol(payload["protocol"])
        return self._engines[payload["protocol"]], payload

    def _raise_unknown_protocol(self, protocol: object) -> Any:
        raise ValueError(f"this host was not given the protocol {protocol!r}")

    @staticmethod
    def _validate_envelope(envelope: Mapping[str, Any] | None) -> Mapping[str, Any]:
        if envelope is None:
            return {}
        if not isinstance(envelope, Mapping):
            raise ValueError(f"an envelope is an object, not {envelope!r}")
        return envelope

    @staticmethod
    def _validate_json(entry: Mapping[str, Any]) -> None:
        try:
            json.dumps(entry, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise ValueError(f"an entry is a JSON value: {error}") from error


def _parse_roles_json(raw: str) -> set[tuple[str, str]] | None:
    """Parse canonical ``Mark.roles`` JSON into a set of ``(protocol_hash, role)`` pairs, or ``None`` if malformed."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, list):
        return None
    result: set[tuple[str, str]] = set()
    for item in parsed:
        if not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str) or not isinstance(item[1], str):
            return None
        result.add((item[0], item[1]))
    return result


def _digest(value: object) -> str:
    """Return the SHA-256 hex digest of a canonicalized entry value for state-to-log verification."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


__all__ = [
    "BATCH",
    "ConcurrentWriterError",
    "Host",
    "Log",
    "LogEntry",
    "ReceiveResult",
    "SubmitResult",
    "Turn",
    "UndeliveredMessage",
    "record_values",
    "template_values",
    "turn_values",
]
