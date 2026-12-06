"""The bridge: it follows the host's log, and writes the facts of each
message to the knowledge base.

    bridge = Bridge(log, knowledge, [refund], Facts.of({"Refund": {...}}))
    await bridge.run()                 # from where it is, until ``stop``

The log is the source of truth.  The bridge derives what it writes from
the log, at least once: for each message that was sent, it writes the
facts that the deployment names for that message (``facts.py``).  The
bridge's position is a mark in the knowledge base, written in the same
step as the facts, so the mark and the facts never disagree.  The log does
not know about the bridge.

When the knowledge base cannot apply an entry, for example because the
ontology does not accept a fact or a link points to an entity that does
not exist, the bridge sets the entry aside with its offset and the reason,
and continues with the next entry.  The bridge tries the entry again at
each start and when ``retry`` is called.  Trying again is safe because a
fact is a value that a message binds once, so applying an entry late
gives the same facts.

The dispatcher does not wait for the bridge, so an agent can be asked
before the bridge has written the facts of the entry that caused the
agent's turn (``docs/contributing/decisions/0001``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from flint.model.protocol import Protocol
from pydantic import JsonValue

from tinderbox.bridge.facts import Facts
from tinderbox.host import FORM, SENT
from tinderbox.knowledge import Change, Knowledge, Ontology
from tinderbox.log import Entry, Log

logger = logging.getLogger(__name__)

MARK = "host-log"
"""The name of the bridge's mark in the knowledge base."""

IDLE = 0.5
"""How long, in seconds, the bridge waits for an entry before it checks
whether it was asked to stop."""

NOT_APPLIED = (ValueError, LookupError, PermissionError)
"""The errors that a knowledge base raises for changes that it does not
apply: the changes do not fit the ontology, an entity does not exist, or
a scope is missing.  The bridge sets aside an entry whose changes raise
one of these errors.  Any other error is a fault, and it ends the run."""


class MarkDoesNotFit(Exception):
    """The mark in the knowledge base does not belong to this log: the log
    ends before the mark's offset, or the entry before that offset is a
    different entry.  The bridge does not start.  ``rewind`` moves the
    bridge to a position in this log."""


@dataclass(frozen=True)
class SetAside:
    """An entry whose facts could not be written: its offset in the log,
    the name of the error's class, and the error's message."""

    offset: int
    error: str
    why: str


@dataclass(frozen=True)
class Position:
    """The bridge's position in the log.  ``offset`` is the offset of the
    next entry to apply, and ``digest`` is the digest of the entry before
    it.  ``set_aside`` holds each entry before ``offset`` that the bridge
    has not applied."""

    offset: int = 0
    digest: str | None = None
    set_aside: tuple[SetAside, ...] = ()

    def document(self) -> JsonValue:
        """Return the position as the mark document that the knowledge base
        keeps."""
        return {"offset": self.offset, "digest": self.digest, "set_aside": [{"offset": one.offset, "error": one.error, "why": one.why} for one in self.set_aside]}

    @classmethod
    def of(cls, document: Any) -> Position:
        """Return the position that a mark holds, or the start of the log
        when there is no mark (*document* is ``None``)."""
        if document is None:
            return cls()
        return cls(document["offset"], document["digest"], tuple(SetAside(one["offset"], one["error"], one["why"]) for one in document["set_aside"]))


def digest(value: object) -> str:
    """Return a digest of an entry.  A mark keeps this digest to recognise
    the log that the mark belongs to."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


class Bridge:
    """Writes the facts of the messages of a log to a knowledge base.

    *knowledge* is the knowledge base that the bridge writes to.
    *protocols* are the protocols whose messages make facts, and *facts*
    says which facts each message makes.  *name* is the name of the
    bridge's mark, so two bridges on one knowledge base have two marks.

    A subclass can override a step: ``seen`` returns the knowledge base for
    a batch, ``changes`` returns the changes that an entry makes, and
    ``aside`` runs when an entry is set aside.
    """

    def __init__(self, log: Log, knowledge: Knowledge, protocols: Iterable[Protocol], facts: Facts, *, name: str = MARK, idle: float = IDLE, batch: int = 100) -> None:
        self.log = log
        self.knowledge = knowledge
        self.protocols = list(protocols)
        self.facts = facts
        self.name = name
        self.idle = idle
        self.batch = batch
        self._names = {protocol.content_hash: protocol.name for protocol in self.protocols}
        self._position: Position | None = None
        self._stopping = False
        # One at a time: a batch of the run, a retry, a rewind.
        self._one = asyncio.Lock()

    # -- the steps ---------------------------------------------------------------------

    async def seen(self) -> Knowledge:
        """Return the knowledge base as the bridge may write it now.  The
        bridge calls this method for each batch."""
        return self.knowledge

    def changes(self, entry: Mapping[str, Any], ontology: Ontology) -> list[Change]:
        """Return the changes that *entry* makes.  For a message that a role
        sent, these are the facts that the deployment names for the
        message.  For any other entry, the list is empty.  Each message is
        sent once, so each message makes its facts once."""
        if entry.get("form") != FORM or entry.get("kind") != SENT:
            return []
        message = entry["message"]
        protocol = self._names.get(message["protocol"])
        if protocol is None:
            return []
        values = {**message.get("keys", {}), **message.get("in", {}), **message.get("out", {})}
        return self.facts.changes(protocol, message["message"], values, ontology)

    def aside(self, kept: Entry, error: Exception) -> None:
        """Called when the entry *kept* is set aside.  This implementation
        writes one line at the error level to the program's log."""
        logger.error("NOT APPLIED the entry at offset %s (%s: %s): it is set aside, and tried again at the next start", kept.offset, type(error).__name__, error)

    # -- where it is -------------------------------------------------------------------

    async def check(self) -> None:
        """Raise ``BadFacts`` unless the facts fit the protocols and the
        ontology of the knowledge base."""
        self.facts.check(self.protocols, (await self.seen()).ontology)

    async def position(self) -> Position:
        """Return the bridge's position as the knowledge base records it."""
        return Position.of(await (await self.seen()).mark(self.name))

    @property
    def offset(self) -> int | None:
        """The offset of the next entry to apply, as the running bridge
        holds it, or ``None`` before the bridge has started."""
        return None if self._position is None else self._position.offset

    async def _start(self) -> Position:
        """Move to the position that the mark records, after checking that
        the position belongs to this log."""
        position = await self.position()
        if position.offset > 0:
            before = self.log.read(position.offset - 1, 1)
            if len(before) == 0:
                raise MarkDoesNotFit(f"the mark '{self.name}' is at offset {position.offset}, and the log ends before that: the log has lost entries, or the knowledge base is of another log")
            if digest(before[0].value) != position.digest:
                raise MarkDoesNotFit(f"the mark '{self.name}' is at offset {position.offset} of another log: the entry before that offset is not the one that it has")
        self._position = position
        return position

    # -- the run -----------------------------------------------------------------------

    async def run(self) -> None:
        """Apply the log from the bridge's position until ``stop`` is
        called.  First, try again each entry that was set aside."""
        try:
            async with self._one:
                await self.check()
                await self._start()
                await self._retry()
            while True:
                async with self._one:
                    # Read and applied as one step: a rewind comes before it or after it, and never between.
                    assert self._position is not None
                    entries = self.log.read(self._position.offset, self.batch)
                    if len(entries) > 0:
                        await self._take(entries)
                if len(entries) == 0:
                    if self._stopping:
                        break
                    # The log's wait blocks, so it has a thread; the loop is free meanwhile.
                    await asyncio.to_thread(self.log.wait, self._position.offset, self.idle)
        finally:
            self._stopping = False

    def stop(self) -> None:
        """Make ``run`` end when it reaches the end of the log.  ``run``
        first applies every entry that the log has, so a deployment that
        stops leaves the facts of each message that was sent.  When there
        is nothing left to apply, ``run`` ends within ``idle`` seconds."""
        self._stopping = True

    async def _take(self, entries: list[Entry]) -> None:
        """Apply *entries*, which begin at the bridge's position.  The
        bridge writes the facts of an entry and the position after that
        entry in one write."""
        knowledge = await self.seen()
        position = self._position
        assert position is not None
        written = True
        for kept in entries:
            after = replace(position, offset=kept.offset + 1, digest=digest(kept.value))
            changes = self.changes(kept.value, knowledge.ontology)
            if len(changes) == 0:
                # An entry that makes no fact moves the place, which is written with the next write.
                position, written = after, False
                continue
            try:
                await knowledge.apply(changes, mark=(self.name, after.document()))
                position = after
            except NOT_APPLIED as error:
                position = replace(after, set_aside=(*after.set_aside, SetAside(kept.offset, type(error).__name__, str(error))))
                await knowledge.apply([], mark=(self.name, position.document()))
                self.aside(kept, error)
            written = True
        if not written:
            await knowledge.apply([], mark=(self.name, position.document()))
        self._position = position

    # -- the operator ------------------------------------------------------------------

    async def retry(self) -> list[int]:
        """Try again each entry that is set aside, and return the offsets
        of the entries that are applied now.  The other entries stay set
        aside, with the error that this attempt raised."""
        async with self._one:
            if self._position is None:
                await self._start()
            return await self._retry()

    async def _retry(self) -> list[int]:
        knowledge = await self.seen()
        position = self._position
        assert position is not None
        applied: list[int] = []
        for one in position.set_aside:
            kept = self.log.read(one.offset, 1)[0]
            rest = tuple(other for other in position.set_aside if other.offset != one.offset)
            try:
                await knowledge.apply(self.changes(kept.value, knowledge.ontology), mark=(self.name, replace(position, set_aside=rest).document()))
                position = replace(position, set_aside=rest)
                applied.append(one.offset)
            except NOT_APPLIED as error:
                said = SetAside(one.offset, type(error).__name__, str(error))
                position = replace(position, set_aside=tuple(said if other.offset == one.offset else other for other in position.set_aside))
                await knowledge.apply([], mark=(self.name, position.document()))
        self._position = position
        return applied

    async def rewind(self, offset: int = 0) -> None:
        """Move the bridge to *offset* in the log, so that the bridge
        applies each entry from *offset* on again.  A rewind is for a
        deployment whose facts were changed.  The rewind drops each
        set-aside entry at or after *offset*, because the bridge reaches
        that entry again."""
        if offset < 0 or offset > self.log.end():
            raise ValueError(f"the log has no offset {offset}")
        async with self._one:
            position = self._position if self._position is not None else await self.position()
            before = None if offset == 0 else digest(self.log.read(offset - 1, 1)[0].value)
            position = Position(offset, before, tuple(one for one in position.set_aside if one.offset < offset))
            await (await self.seen()).apply([], mark=(self.name, position.document()))
            self._position = position
