"""The runtime as somebody from outside uses it: as one role, or as an
operator.

    desk = runtime.acting("Refund/support")       # a caller whose token is for that role
    desk.turns()                                  # what the role can send now, in each enactment
    desk.submit(transaction, by="alice")          # the engine decides; the entry says who sent it

    held = Scopes(["runtime.parked:write", "runtime.consumers:read"])     # what the gate says the caller's role holds
    runtime.operating(held).release("Refund/support", {"returnId": "R-1"})
    await runtime.operating(held).consumers()            # how far each consumer of the log has come

A role of a protocol is the right to act as it: whoever is let in as
``Refund/support`` reads that role's turns and sends its messages, and
nothing of another role.  Who is let in as a role is not asked here: a
surface has the role from a token (``tinderbox.identity``).

To operate a deployment takes scopes on the runtime's own nouns, each by
its name: ``runtime.log:read`` to see every entry of the log,
``runtime.parked:read`` and ``:write`` to see the parked turns and to
release one, ``runtime.consumers:read`` and ``:write`` to see the
consumers and to have one retry or rewind.  An operator is any role that
holds some; there is no list of operators.  Which scopes a role holds is
the gate's to say (``tinderbox.gate``): they are handed in.

The rules are here, in the service, so that a surface has none of its own:
it hands on the role that its caller has, and answers with what this says.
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
    """The role is no role of a protocol of this runtime, so nobody acts
    as it here."""


OWNER = "runtime"
"""Whose the nouns below are: each is written with this before a dot."""

NOUNS = frozenset({"log", "parked", "consumers"})
"""The runtime's own nouns, as the gate is told of them."""

LOG = f"{OWNER}.log"
PARKED = f"{OWNER}.parked"
CONSUMERS = f"{OWNER}.consumers"


class ParkedTurn(TypedDict):
    """A parked turn as an operator is shown it: the role by the name of
    its protocol, the enactment, and the last failure."""

    role: str
    keys: dict[str, Any]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class Acting:
    """The runtime, as one role acts in it."""

    def __init__(self, runtime: Runtime, name: str, protocol: Protocol, role: str) -> None:
        self.runtime = runtime
        self.name = name
        """The role by the name of its protocol: ``Refund/support``."""
        self.protocol = protocol
        self.role = role

    def turns(self, limit: int = 50) -> list[Turn]:
        """What the role can send now: a turn for each enactment that it
        can send in, *limit* of them at most, the enactment that began
        first here first."""
        if limit < 1:
            raise ValueError("a limit is 1 or more")
        return self.runtime.host.turns(self.protocol.content_hash, self.role)[:limit]

    def opening(self, seed: Mapping[str, Any] | None = None) -> Turn | None:
        """The turn by which the role can begin an enactment, or ``None``
        when it can begin none."""
        return self.runtime.host.opening(self.protocol.content_hash, self.role, seed)

    def record(self, keys: Mapping[str, Any]) -> Record | None:
        """The role's record of the enactment that *keys* names, or
        ``None`` when it has none."""
        return self.runtime.host.record(self.protocol.content_hash, self.role, keys)

    def keys(self, turn: Turn) -> dict[str, Any]:
        """What names the enactment of *turn*: the value of each entry key
        that its record has."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in sorted(self.protocol.entry_keys()) if key in held}

    def submit(self, transaction: object, *, by: str, seed: Mapping[str, Any] | None = None) -> Submitted:
        """Send *transaction*, a filled template, as this role.  The engine
        decides, and what it says comes back; when it accepts, the entry
        of the message says who sent it: ``{"by": by}``.

        A transaction of another protocol is an error: this is the role of
        one protocol."""
        if not isinstance(transaction, Mapping) or transaction.get("protocol") != self.protocol.content_hash:
            raise ValueError(f"a message of '{self.name}' is of protocol '{self.protocol.name}': its 'protocol' is {self.protocol.content_hash}")
        return self.runtime.host.submit(self.role, transaction, seed=seed, envelope={"by": by})

    def shows(self, kept: Entry) -> bool:
        """Whether this role sees the entry *kept* of the log: the entry
        of a message that it sent or received, in its protocol.  It sees
        nothing of another role, and no turn that was parked: the entry
        of a turn has no message."""
        value = kept.value
        if not isinstance(value, Mapping) or value.get("role") != self.role:
            return False
        message = value.get("message")
        return isinstance(message, Mapping) and message.get("protocol") == self.protocol.content_hash


class Operating:
    """The runtime, as whoever holds *scopes* operates it: the same
    methods for everyone, each ``Refused`` (the gate's) unless a scope
    allows it.

    The scopes are the ones it was made with.  Make one for each request,
    so that a grant that is taken away is gone from the next.
    """

    def __init__(self, runtime: Runtime, scopes: Scopes) -> None:
        self.runtime = runtime
        self.scopes = scopes

    def shows(self, kept: Entry) -> bool:
        """Whether the entry *kept* of the log is seen: each one, with
        ``runtime.log:read``, and none without."""
        return self.scopes.allows(READ, LOG)

    def parked(self) -> list[ParkedTurn]:
        """The turns that are parked now, in the order in which they were
        parked.  Takes ``runtime.parked:read``."""
        self.scopes.need(READ, PARKED)
        return [self.shown(parked) for parked in self.runtime.parked()]

    def shown(self, parked: Parked) -> ParkedTurn:
        """A parked turn, with its role by the name of its protocol."""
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
        """Have the parked turn of *role* in the enactment that *keys*
        names asked again; while the runtime runs, at once.  ``False``
        when no such turn is parked.  A role that the runtime does not
        have is ``UnknownRole``.  Takes ``runtime.parked:write``."""
        self.scopes.need(WRITE, PARKED)
        return self.runtime.release(role, keys)

    async def consumers(self) -> list[Consuming]:
        """Each consumer of the log, in the order in which they were
        attached: the offset of the entry that it applies next, the end
        of the log, and what it has set aside.  Takes
        ``runtime.consumers:read``."""
        self.scopes.need(READ, CONSUMERS)
        places = [(name, await consumer.position()) for name, consumer in self.runtime.consumers().items()]
        # The end is read last, so that no consumer is shown beyond it.
        end = self.runtime.log.end()
        return [{"name": name, "offset": place.offset, "end": end, "set_aside": set_aside(place)} for name, place in places]

    async def retry(self, name: str) -> Retried:
        """Have the consumer *name* try what it set aside again: the
        offsets that are applied now, and what stays set aside.  A name
        that no consumer has is ``UnknownConsumer``.  Takes
        ``runtime.consumers:write``."""
        self.scopes.need(WRITE, CONSUMERS)
        consumer = self.runtime.consumer(name)
        applied = await consumer.retry()
        return {"applied": applied, "set_aside": set_aside(await consumer.position())}

    async def rewind(self, name: str, offset: int = 0) -> None:
        """Have the consumer *name* apply the log again from *offset*.
        Nothing that it made is taken away: what the entries make is made
        again.  An offset that the log does not have is the consumer's
        ``ValueError``.  Takes ``runtime.consumers:write``."""
        self.scopes.need(WRITE, CONSUMERS)
        await self.runtime.consumer(name).rewind(offset)
