"""How a caller from outside uses the runtime: as one role, or as an
operator.

    desk = runtime.acting("Refund/support")       # a caller whose token is for that role
    desk.turns()                                  # what the role can send now, in each enactment
    desk.submit(transaction, by="alice")          # the engine decides; the entry says who sent it

    held = Scopes(["runtime.parked:write", "runtime.consumers:read"])     # what the gate says the caller's role holds
    runtime.operating(held).release("Refund/support", {"returnId": "R-1"})
    await runtime.operating(held).consumers()            # how far each consumer of the log has come

A role of a protocol is the right to act as that role.  A caller who is
admitted as ``Refund/support`` reads that role's turns and sends its
messages, and cannot read or send anything of another role.  This module
does not check who is admitted as a role: a surface takes the role from a
token (``tinderbox.identity``).

Operating a deployment requires scopes on the runtime's own nouns, each
scope by its name: ``runtime.log:read`` to see every entry of the log,
``runtime.parked:read`` and ``:write`` to see the parked turns and to
release one, and ``runtime.consumers:read`` and ``:write`` to see the
consumers and to have one retry or rewind.  An operator is any role that
holds some of these scopes; there is no list of operators.  The gate
decides which scopes a role holds (``tinderbox.gate``), and the caller
passes those scopes in.

The rules are here, in the service, so that a surface does not have rules
of its own.  A surface passes on its caller's role and answers with what
this module returns.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypedDict

from flint.engine.types import Record
from flint.model.protocol import Protocol

from tinderbox.gate import READ, WRITE, Scopes
from tinderbox.host import Parked, Submitted, Turn
from tinderbox.log import Entry
from tinderbox.runtime.consuming import Consuming, Retried, set_aside

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime


class MayNotAct(PermissionError):
    """The role is not a role of any protocol of this runtime, so nobody
    can act as it here."""


OWNER = "runtime"
"""The owner of the nouns below: each noun is written with this prefix and
a dot, as in ``runtime.log``."""

NOUNS = frozenset({"log", "parked", "consumers"})
"""The runtime's own nouns, in the form in which they are registered with
the gate (``Gate.own``)."""

LOG = f"{OWNER}.log"
PARKED = f"{OWNER}.parked"
CONSUMERS = f"{OWNER}.consumers"


class ParkedTurn(TypedDict):
    """A parked turn as an operator sees it: the role, named with its
    protocol, the enactment, and the last failure."""

    role: str
    keys: dict[str, Any]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class Acting:
    """The runtime as a caller that acts as one role uses it."""

    def __init__(self, runtime: Runtime, name: str, protocol: Protocol, role: str) -> None:
        self.runtime = runtime
        self.name = name
        """The role's name, with its protocol: ``Refund/support``."""
        self.protocol = protocol
        self.role = role

    def turns(self, limit: int = 50) -> list[Turn]:
        """Return the turns in which the role can send now: one turn for
        each enactment that the role can send in, at most *limit* turns.
        The turns are ordered by when each enactment began on this host,
        earliest first."""
        if limit < 1:
            raise ValueError("a limit is 1 or more")
        return self.runtime.host.turns(self.protocol.content_hash, self.role)[:limit]

    def opening(self, seed: Mapping[str, Any] | None = None) -> Turn | None:
        """The turn by which the role can begin an enactment, or ``None``
        when the role cannot begin one."""
        return self.runtime.host.opening(self.protocol.content_hash, self.role, seed)

    def record(self, keys: Mapping[str, Any]) -> Record | None:
        """The role's record of the enactment that *keys* names, or
        ``None`` when the role does not have a record of it."""
        return self.runtime.host.record(self.protocol.content_hash, self.role, keys)

    def keys(self, turn: Turn) -> dict[str, Any]:
        """The keys that name the enactment of *turn*: the value of each
        entry key that the turn's record has."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in sorted(self.protocol.entry_keys()) if key in held}

    def submit(self, transaction: object, *, by: str, seed: Mapping[str, Any] | None = None) -> Submitted:
        """Send *transaction*, a filled template, as this role, and return
        the engine's decision.  When the engine accepts the message, the
        message's entry says who sent it, in its envelope:
        ``{"by": by}``.

        A transaction of another protocol raises ``ValueError``, because
        this is the role of one protocol."""
        if not isinstance(transaction, Mapping) or transaction.get("protocol") != self.protocol.content_hash:
            raise ValueError(f"a message of '{self.name}' is of protocol '{self.protocol.name}': its 'protocol' is {self.protocol.content_hash}")
        return self.runtime.host.submit(self.role, transaction, seed=seed, envelope={"by": by})

    def shows(self, kept: Entry) -> bool:
        """Whether this role sees the log entry *kept*.  The role sees
        the entry of each message that it sent or received in its
        protocol.  It does not see anything of another role, and it does
        not see a parked turn, because the entry of a parked turn does
        not have a message."""
        value = kept.value
        if not isinstance(value, Mapping) or value.get("role") != self.role:
            return False
        message = value.get("message")
        return isinstance(message, Mapping) and message.get("protocol") == self.protocol.content_hash


class Operating:
    """The runtime as an operator who holds *scopes* uses it: the same
    methods for everyone, each ``Refused`` (the gate's) unless a scope
    allows it.

    An ``Operating`` keeps the scopes that it was made with.  Make one for
    each request, so that a grant that is revoked no longer applies to the
    next request.
    """

    def __init__(self, runtime: Runtime, scopes: Scopes) -> None:
        self.runtime = runtime
        self.scopes = scopes

    def shows(self, kept: Entry) -> bool:
        """Whether the operator sees the log entry *kept*.  With
        ``runtime.log:read`` the operator sees every entry; without it,
        the operator does not see any entry."""
        return self.scopes.allows(READ, LOG)

    def parked(self) -> list[ParkedTurn]:
        """The turns that are parked now, in the order in which they were
        parked.  Requires ``runtime.parked:read``."""
        self.scopes.need(READ, PARKED)
        return [self.shown(parked) for parked in self.runtime.parked()]

    def shown(self, parked: Parked) -> ParkedTurn:
        """*parked* as an operator sees it, with its role named with its
        protocol."""
        return {
            "role": self.runtime.name(parked["protocol"], parked["role"]),
            "keys": parked["keys"],
            "cause": parked["cause"],
            "error": parked["error"],
            "why": parked["why"],
            "reason": parked["reason"],
            "attempts": parked["attempts"],
        }

    def release(self, role: str, keys: Mapping[str, Any]) -> bool:
        """Release the parked turn of *role* in the enactment that *keys*
        names, so that it is asked again; while the runtime runs, it is
        asked at once.  Return ``False`` when no such turn is parked.  A
        role that the runtime does not have raises ``UnknownRole``.
        Requires ``runtime.parked:write``."""
        self.scopes.need(WRITE, PARKED)
        return self.runtime.release(role, keys)

    async def consumers(self) -> list[Consuming]:
        """Each consumer of the log, in the order in which the consumers
        were attached, with the offset of the entry that the consumer
        applies next, the end of the log, and the entries that the
        consumer has set aside: the entries that it could not apply.
        Requires ``runtime.consumers:read``."""
        self.scopes.need(READ, CONSUMERS)
        places = [(name, await consumer.position()) for name, consumer in self.runtime.consumers().items()]
        # The end is read last, so that no consumer is shown beyond it.
        end = self.runtime.log.end()
        return [{"name": name, "offset": place.offset, "end": end, "set_aside": set_aside(place)} for name, place in places]

    async def retry(self, name: str) -> Retried:
        """Have the consumer *name* try the entries that it set aside
        again.  Return the offsets that are applied now, and the entries
        that stay set aside.  A name that no consumer has raises
        ``UnknownConsumer``.  Requires ``runtime.consumers:write``."""
        self.scopes.need(WRITE, CONSUMERS)
        consumer = self.runtime.consumer(name)
        applied = await consumer.retry()
        return {"applied": applied, "set_aside": set_aside(await consumer.position())}

    async def rewind(self, name: str, offset: int = 0) -> None:
        """Have the consumer *name* apply the log again from *offset*.
        The rewind does not delete what the consumer wrote before: the
        consumer applies each entry again and writes its result again.
        The consumer raises ``ValueError`` for an offset that the log does
        not have.  Requires ``runtime.consumers:write``."""
        self.scopes.need(WRITE, CONSUMERS)
        await self.runtime.consumer(name).rewind(offset)
