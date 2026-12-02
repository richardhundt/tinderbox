"""The host: the records of the roles that it takes, kept in a log."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol as Port, TypedDict

from flint.engine import Engine
from flint.engine.types import ACCEPTED, Outcome, Record, Template
from flint.model.check import type_problem
from flint.model.identity import canonical_json
from flint.model.models import MessageDefinition
from flint.model.normal_form import normalize_value
from flint.model.protocol import Protocol

from tinderbox.host.entries import PARKED, RECEIVED, SENT, TURN_FORM, LogDoesNotFit, Parked, checked, checked_turn, entry, parked_entry, released_entry


class Kept(Port):
    """An entry as a log gives it back: the value, and its offset."""

    @property
    def offset(self) -> int: ...

    @property
    def value(self) -> Any: ...


class Log(Port):
    """What a host needs of a log.  The log piece of this project gives it,
    and the host does not import that piece."""

    def append(self, value: Any) -> int: ...

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...


class NotAlone(Exception):
    """Another writer appended to the log of this host.  A log has one host
    at a time: an agent sends from one copy of its record (flint-lang's
    principle 3).  The host takes no further call."""


class Submitted(TypedDict):
    """What ``submit`` gives.  ``outcome`` is the engine's.  When it is
    ``accepted``, ``offset`` is where the entry of the send is in the log;
    otherwise ``None``.  ``delivery`` is the engine's outcome for the
    receiver, when the receiver is a role of this host; otherwise
    ``None``."""

    outcome: Outcome
    offset: int | None
    delivery: Outcome | None


class Received(TypedDict):
    """What ``receive`` gives: the engine's outcome, and where the entry is
    in the log when the outcome is ``accepted``."""

    outcome: Outcome
    offset: int | None


class Turn(TypedDict):
    """What a filler is handed for one enactment (``docs/fillers.md``): the
    hash of the protocol, the role, the message templates that the role can
    send now, and the record of the role.  The record has only what the
    role sent or received."""

    protocol: str
    role: str
    templates: list[Template]
    record: Record


class Undelivered(TypedDict):
    """A message that a role of this host sent, and that the record of its
    receiver, also a role of this host, does not take."""

    offset: int
    outcome: Outcome


class Host:
    """The records of some roles, each the fold of this host's log.

    A host is made from a log and the roles that it takes, each a protocol
    and the name of a role.  It keeps one record for each role and each
    enactment, as flint-lang's peers do, also for two roles that it takes
    itself: a message from one to the other is sent from the one record and
    received in the other.  So a role can send the same here as on a host
    of its own.

    When it is made, a host reads its log from the start, and then delivers
    each message that a role of it sent to a role of it and that the
    receiver does not have.  It writes an entry for each.
    """

    undelivered: list[Undelivered]
    """What could not be delivered between two roles of this host.  For a
    protocol that is shown safe it is empty."""

    def __init__(self, log: Log, roles: Iterable[tuple[Protocol, str]]) -> None:
        self._log = log
        self._engines: dict[str, Engine] = {}
        self._messages: dict[str, dict[str, MessageDefinition]] = {}
        self._entry_keys: dict[str, list[str]] = {}
        self._types: dict[str, dict[str, Any]] = {}
        self._records: dict[tuple[str, str], dict[bytes, Record]] = {}
        # The turns that are parked, by protocol, role and the name of the enactment, in the order of the log.
        self._parked: dict[tuple[str, str, bytes], Parked] = {}
        for protocol, role in roles:
            if not isinstance(protocol, Protocol):
                raise ValueError(f"a host takes a role of a protocol, not of {protocol!r}")
            if role not in {declared.name for declared in protocol.roles}:
                raise ValueError(f"{role!r} is not a role of protocol '{protocol.name}'")
            found = protocol.content_hash
            if found not in self._engines:
                self._engines[found] = Engine(protocol)
                self._messages[found] = {message.name: message for message in protocol.messages}
                self._entry_keys[found] = sorted(protocol.entry_keys())
                self._types[found] = {parameter.name: parameter.type for parameter in protocol.parameters}
            self._records.setdefault((found, role), {})
        self._lock = threading.RLock()
        self._stopped: NotAlone | None = None
        self._next = 0
        self.undelivered = []
        self._start()

    # -- what a caller asks ------------------------------------------------------------

    def records(self, protocol: str, role: str) -> list[Record]:
        """The records of *role*, one for each enactment that it sent or
        received a message of, in the order in which they began here.
        A caller reads them and changes none."""
        with self._lock:
            return list(self._of(protocol, role).values())

    def turns(self, protocol: str, role: str) -> list[Turn]:
        """What *role* may send now: a turn for each enactment that it has a
        record of and can send in."""
        with self._lock:
            records = self._of(protocol, role)
            engine = self._engines[protocol]
            turns: list[Turn] = []
            for record in records.values():
                templates = engine.enabled(record, role)
                if len(templates) > 0:
                    turns.append({"protocol": protocol, "role": role, "templates": templates, "record": record})
            return turns

    def turn(self, protocol: str, role: str, keys: Mapping[str, Any]) -> Turn | None:
        """The turn of *role* in the enactment that *keys* names: the keys
        of one of its messages, or the value of each entry key.  ``None``
        when the role has no record of that enactment, or can send nothing
        in it now."""
        with self._lock:
            records = self._of(protocol, role)
            engine = self._engines[protocol]
            enactment = self._enactment(engine, keys)
            record = records.get(enactment) if enactment is not None else None
            if record is None:
                return None
            templates = engine.enabled(record, role)
            if len(templates) == 0:
                return None
            return {"protocol": protocol, "role": role, "templates": templates, "record": record}

    def opening(self, protocol: str, role: str, seed: Mapping[str, Any] | None = None) -> Turn | None:
        """The turn by which *role* may begin an enactment that it has no
        record of, or ``None`` when it can begin none.  A protocol with
        external parameters needs the *seed* of that enactment; when the
        role already has a record of it, there is nothing to begin."""
        with self._lock:
            records = self._of(protocol, role)
            engine = self._engines[protocol]
            blank = engine.initial_record({} if seed is None else seed)
            if self._enactment(engine, blank["seed"]) in records:
                return None
            templates = engine.enabled(blank, role)
            if len(templates) == 0:
                return None
            return {"protocol": protocol, "role": role, "templates": templates, "record": blank}

    def submit(
        self, role: str, transaction: object, *, seed: Mapping[str, Any] | None = None, envelope: Mapping[str, Any] | None = None
    ) -> Submitted:
        """Hand *transaction* to the engine for the record of *role*.  When
        the engine accepts it, the message is in the log and in the record,
        and it is delivered when its receiver is a role of this host.

        *seed* begins an enactment of a protocol with external parameters;
        for an enactment that the role has a record of, it is left out or
        equal to the seed of the record.  *envelope* is kept with the entry
        and is not read."""
        with self._lock:
            self._check_running()
            engine, given = self._engine_of(transaction, "a transaction")
            found = engine.protocol.content_hash
            records = self._of(found, role)
            definition = self._messages[found].get(given["message"])
            if definition is not None and definition.sender != role:
                raise ValueError(f"'{role}' does not send '{definition.name}' of protocol '{engine.protocol.name}': '{definition.sender}' does")
            carried: dict[str, Any] = {}
            for member in ("keys", "out"):
                part = given.get(member)
                if isinstance(part, Mapping):
                    carried.update(part)
            enactment, record = self._record_for(engine, records, carried, seed)
            outcome = engine.decide(record, transaction)
            if outcome["outcome"] != ACCEPTED:
                return {"outcome": outcome, "offset": None, "delivery": None}
            message = engine.sent_message(outcome)
            place = self._held(engine, enactment)
            offset = self._append(entry(SENT, role, record["seed"], message, self._envelope(envelope)))
            records[place] = engine.apply(record, outcome)
            self._parked.pop((found, role, place), None)  # the record changed: it is a new turn
            delivery = self._deliver(offset, record["seed"], message)
            return {"outcome": outcome, "offset": offset, "delivery": delivery}

    def parked(self) -> list[Parked]:
        """The turns that are parked now, in the order in which they were
        parked.  A turn is parked from its ``parked`` entry until it is
        released, or until the record of its role in that enactment takes a
        message."""
        with self._lock:
            return list(self._parked.values())

    def park(self, parked: Parked) -> int:
        """Write that a turn is parked: the offset of the entry.  The role
        has a record of that enactment."""
        with self._lock:
            self._check_running()
            given = checked_turn(parked_entry(parked), self._next)
            key = self._turn_key(given, "a parked turn")
            offset = self._append(given)
            self._parked[key] = parked
            return offset

    def release(self, protocol: str, role: str, keys: Mapping[str, Any]) -> int | None:
        """Write that the parked turn of *role* in the enactment that
        *keys* names is released: the offset of the entry, or ``None`` when
        no such turn is parked."""
        with self._lock:
            self._check_running()
            if protocol not in self._engines or (protocol, role) not in self._records:
                return None
            name = self._enactment(self._engines[protocol], keys)
            if name is None or (protocol, role, name) not in self._parked:
                return None
            offset = self._append(released_entry(protocol, role, keys))
            del self._parked[(protocol, role, name)]
            return offset

    def receive(self, sent: object, *, seed: Mapping[str, Any] | None = None, envelope: Mapping[str, Any] | None = None) -> Received:
        """Take *sent*, a sent message from another host, into the record of
        its receiver, which is a role of this host.  It can come late, in
        any order, and more than once.  *seed* and *envelope* are as for
        ``submit``."""
        with self._lock:
            self._check_running()
            engine, given = self._engine_of(sent, "a sent message")
            found = engine.protocol.content_hash
            definition = self._messages[found].get(given["message"])
            if definition is None:
                # The engine says what is wrong with it; no record is needed for that.
                return {"outcome": engine.receive(engine.initial_record({} if seed is None else seed), sent), "offset": None}
            outcome, offset = self._take(engine, definition.receiver, seed, given, self._envelope(envelope), write=True)
            return {"outcome": outcome, "offset": offset}

    # -- the log -----------------------------------------------------------------------

    def _start(self) -> None:
        """Read the log from its start, and then deliver what a role of this
        host sent to a role of this host and the receiver does not have."""
        sent: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
        while True:
            batch = self._log.read(self._next, 500)
            if len(batch) == 0:
                break
            for kept in batch:
                if kept.offset != self._next:
                    raise LogDoesNotFit(f"the log gave the entry at offset {kept.offset} where offset {self._next} is expected")
                self._fold(kept.offset, kept.value)
                if kept.value["kind"] == SENT:
                    sent.append((kept.offset, kept.value["seed"], kept.value["message"]))
                self._next += 1
        for offset, seed, message in sent:
            self._deliver(offset, seed, message)

    def _fold(self, offset: int, value: object) -> None:
        """Put the entry at *offset* in the record of its role.  The record
        takes it as a message that arrives: the test of a second value is
        made again, and what the sender knew is not.  An entry of a turn
        parks the turn or releases it."""
        where = f"the entry at offset {offset}"
        if isinstance(value, Mapping) and value.get("form") == TURN_FORM:
            given = checked_turn(value, offset)
            try:
                key = self._turn_key(given, where)
            except ValueError as error:
                raise LogDoesNotFit(str(error)) from error
            if given["kind"] == PARKED:
                self._parked[key] = {member: given[member] for member in given if member not in ("form", "kind")}  # type: ignore[assignment]  # its members were checked
            elif self._parked.pop(key, None) is None:
                raise LogDoesNotFit(f"{where} releases a turn that is not parked")
            return
        kept = checked(value, offset)
        message = kept["message"]
        engine = self._engines.get(message["protocol"])
        if engine is None:
            raise LogDoesNotFit(f"{where} is of the protocol {message['protocol']}, which this host was not given")
        definition = self._messages[message["protocol"]].get(message["message"])
        if definition is None:
            raise LogDoesNotFit(f"{where}: '{message['message']}' is not a message of protocol '{engine.protocol.name}'")
        role = definition.sender if kept["kind"] == SENT else definition.receiver
        if kept["role"] != role:
            raise LogDoesNotFit(f"{where} says that '{kept['role']}' {kept['kind']} '{definition.name}'; that is '{role}'")
        if (message["protocol"], role) not in self._records:
            raise LogDoesNotFit(f"{where} is of the role '{role}' of protocol '{engine.protocol.name}', which this host does not take")
        try:
            outcome, _ = self._take(engine, role, kept["seed"], message, {}, write=False)
        except ValueError as error:
            raise LogDoesNotFit(f"{where}: {error}") from error
        if outcome["outcome"] != ACCEPTED:
            raise LogDoesNotFit(f"{where}: the record of '{role}' does not take it: {outcome}")

    def _append(self, value: Mapping[str, Any]) -> int:
        """Add *value* to the log.  The offset is the one that this host
        expects, or another writer has the log too."""
        offset = self._log.append(value)
        if offset != self._next:
            self._stopped = NotAlone(
                f"the entry went to offset {offset} of the log, and this host expected offset {self._next}: another writer appended to the log"
            )
            raise self._stopped
        self._next += 1
        return offset

    def _check_running(self) -> None:
        if self._stopped is not None:
            raise self._stopped

    # -- the records -------------------------------------------------------------------

    def _take(
        self, engine: Engine, role: str, seed: Mapping[str, Any] | None, message: Mapping[str, Any], envelope: Mapping[str, Any], *, write: bool
    ) -> tuple[Outcome, int | None]:
        """Receive *message* in the record of *role*.  When the engine
        accepts it, the record has it; with *write*, the log has an entry
        for it first."""
        records = self._of(engine.protocol.content_hash, role)
        keys = message.get("keys")
        enactment, record = self._record_for(engine, records, keys if isinstance(keys, Mapping) else {}, seed)
        outcome = engine.receive(record, message)
        if outcome["outcome"] != ACCEPTED:
            return outcome, None
        place = self._held(engine, enactment)
        offset = None
        if write:
            offset = self._append(entry(RECEIVED, role, record["seed"], engine.sent_message(outcome), envelope))
        records[place] = engine.apply(record, outcome)
        self._parked.pop((engine.protocol.content_hash, role, place), None)  # the record changed: it is a new turn
        return outcome, offset

    def _deliver(self, offset: int, seed: Mapping[str, Any], message: Mapping[str, Any]) -> Outcome | None:
        """Give *message*, which the entry at *offset* sent, to its receiver
        when that is a role of this host.  A receiver that has it already
        says ``duplicate``, and nothing is written."""
        found = message["protocol"]
        definition = self._messages[found][message["message"]]
        if (found, definition.receiver) not in self._records:
            return None
        outcome, _ = self._take(self._engines[found], definition.receiver, seed, message, {"sent_at": offset}, write=True)
        if outcome["outcome"] not in (ACCEPTED, "duplicate"):
            self.undelivered.append({"offset": offset, "outcome": outcome})
        return outcome

    def _record_for(
        self, engine: Engine, records: Mapping[bytes, Record], carried: Mapping[str, Any], seed: Mapping[str, Any] | None
    ) -> tuple[bytes | None, Record]:
        """The record of the enactment that *carried*, the keys of a
        message, names: the one among *records*, or a new one from *seed*.
        With it, the name of the enactment, or ``None`` when *carried* does
        not give one; the engine then says what is wrong with the message."""
        enactment = self._enactment(engine, carried)
        record = records.get(enactment) if enactment is not None else None
        if record is None:
            return enactment, engine.initial_record({} if seed is None else seed)
        if seed is not None and canonical_json(engine.initial_record(seed)["seed"]) != canonical_json(record["seed"]):
            raise ValueError("another seed: the record of this enactment has a seed, and the seed that is given is not equal to it")
        return enactment, record

    def _enactment(self, engine: Engine, carried: Mapping[str, Any]) -> bytes | None:
        """The name of an enactment here: the canonical JSON of the value of
        each entry key, each in its normal form.  Each message has each
        entry key (flint-lang's ``MSG-9``).  ``None`` when *carried* lacks
        one or has a value that is not of the key's type."""
        types = self._types[engine.protocol.content_hash]
        values: dict[str, Any] = {}
        for key in self._entry_keys[engine.protocol.content_hash]:
            if key not in carried or type_problem(carried[key], types[key], []) is not None:
                return None
            values[key] = normalize_value(carried[key], types[key])
        return canonical_json(values)

    def _turn_key(self, given: Mapping[str, Any], what: str) -> tuple[str, str, bytes]:
        """What names the turn of the entry *given* here: the protocol, the
        role, and the name of the enactment, of which the role has a
        record."""
        found, role = given["protocol"], given["role"]
        if found not in self._engines:
            raise ValueError(f"{what} is of the protocol {found}, which this host was not given")
        name = self._enactment(self._engines[found], given["keys"])
        if (found, role) not in self._records or name is None or name not in self._records[(found, role)]:
            raise ValueError(f"{what} is of the role {role!r} in an enactment that this host has no record of")
        return found, role, name

    @staticmethod
    def _held(engine: Engine, enactment: bytes | None) -> bytes:
        if enactment is None:
            raise ValueError(
                f"protocol '{engine.protocol.name}': the engine accepted a message that does not have each entry key; "
                "a protocol that a loader accepts has it (MSG-9)"
            )
        return enactment

    def _of(self, protocol: str, role: str) -> dict[bytes, Record]:
        records = self._records.get((protocol, role))
        if records is None:
            if protocol not in self._engines:
                self._unknown(protocol)
            raise ValueError(f"this host does not take the role {role!r} of protocol '{self._engines[protocol].protocol.name}'")
        return records

    def _engine_of(self, given: object, what: str) -> tuple[Engine, Mapping[str, Any]]:
        """The engine of the protocol that *given* names, and *given* as the
        object that it is."""
        if not isinstance(given, Mapping) or not isinstance(given.get("protocol"), str) or "message" not in given:
            raise ValueError(f"{what}: an object that names its 'protocol' and its 'message' is expected")
        if given["protocol"] not in self._engines:
            self._unknown(given["protocol"])
        return self._engines[given["protocol"]], given

    def _unknown(self, protocol: object) -> Any:
        raise ValueError(f"this host was not given the protocol {protocol!r}")

    @staticmethod
    def _envelope(envelope: Mapping[str, Any] | None) -> Mapping[str, Any]:
        if envelope is None:
            return {}
        if not isinstance(envelope, Mapping):
            raise ValueError(f"an envelope is an object, not {envelope!r}")
        return envelope


__all__ = ["Host", "Kept", "Log", "NotAlone", "Received", "Submitted", "Turn", "Undelivered"]
