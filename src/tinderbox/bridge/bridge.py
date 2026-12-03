"""The bridge: it follows the host's log, and writes the facts of each
message to the knowledge base.

    bridge = Bridge(log, knowledge, [refund], Facts.of({"Refund": {...}}))
    await bridge.run()                 # from where it is, until ``stop``

The log is what is true.  What the bridge writes is made from it, at least
once: for each message that was sent, the facts that the deployment says
it makes (``facts.py``).  How far the bridge has come is a mark in the
knowledge base, kept in the same step as the facts, so the two are never
apart; the log knows nothing of the bridge.

An entry that cannot be applied, a fact that the ontology does not take or
a link to an entity that is not there, is set aside with its offset and
the reason, and the stream goes on.  It is tried again at each start, and
when ``retry`` is called.  That is safe because a fact is a value that a
message binds, once: applying an entry late gives the same facts.

The dispatcher does not wait for the bridge: an agent can be asked before
the facts of the entry that caused its turn are written
(``docs/contributing/decisions/0001``).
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
"""How long the bridge waits for an entry before it looks whether it was
asked to stop, in seconds."""

NOT_APPLIED = (ValueError, LookupError, PermissionError)
"""What a knowledge base says of changes that it does not make: they do
not fit the ontology, an entity is not there, or a scope is missing.  An
entry whose changes are answered so is set aside.  Any other error is a
fault, and ends the run."""


class MarkDoesNotFit(Exception):
    """The mark in the knowledge base is not of this log: the log ends
    before it, or the entry before it is another one.  The bridge does not
    start; ``rewind`` puts it at a place of this log."""


@dataclass(frozen=True)
class SetAside:
    """An entry whose facts could not be written: where it is in the log,
    the name of the class of the error, and what the error says."""

    offset: int
    error: str
    why: str


@dataclass(frozen=True)
class Position:
    """How far the bridge has come.  ``offset`` is the offset of the next
    entry of the log to apply, and ``digest`` is of the entry before it.
    ``set_aside`` is each entry before ``offset`` that is not applied."""

    offset: int = 0
    digest: str | None = None
    set_aside: tuple[SetAside, ...] = ()

    def document(self) -> JsonValue:
        """The position as the mark that the knowledge base keeps."""
        return {"offset": self.offset, "digest": self.digest, "set_aside": [{"offset": one.offset, "error": one.error, "why": one.why} for one in self.set_aside]}

    @classmethod
    def of(cls, document: Any) -> Position:
        """The position of a mark, or the start of the log for none."""
        if document is None:
            return cls()
        return cls(document["offset"], document["digest"], tuple(SetAside(one["offset"], one["error"], one["why"]) for one in document["set_aside"]))


def digest(value: object) -> str:
    """A digest of an entry, by which a mark knows the log that it is
    of."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


class Bridge:
    """Writes the facts of the messages of a log to a knowledge base.

    *knowledge* is what it writes to.  *protocols* are the ones whose
    messages make facts, and *facts* says which.  *name* is the name of
    its mark: two bridges on one knowledge base have two.

    A subclass can change a step: ``seen`` gives the knowledge base for a
    batch, ``changes`` says which changes an entry makes, and ``aside``
    is what is done when an entry is set aside.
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
        """The knowledge base, as the bridge may write it now.  It is
        asked for each batch."""
        return self.knowledge

    def changes(self, entry: Mapping[str, Any], ontology: Ontology) -> list[Change]:
        """The changes that *entry* makes: for a message that a role sent,
        the facts that the deployment names for it; for any other entry,
        none.  Each message is sent once, so each makes its facts once."""
        if entry.get("form") != FORM or entry.get("kind") != SENT:
            return []
        message = entry["message"]
        protocol = self._names.get(message["protocol"])
        if protocol is None:
            return []
        values = {**message.get("keys", {}), **message.get("in", {}), **message.get("out", {})}
        return self.facts.changes(protocol, message["message"], values, ontology)

    def aside(self, kept: Entry, error: Exception) -> None:
        """What is done when the entry *kept* is set aside.  Here: a line
        in the log of the program."""
        logger.error("NOT APPLIED the entry at offset %s (%s: %s): it is set aside, and tried again at the next start", kept.offset, type(error).__name__, error)

    # -- where it is -------------------------------------------------------------------

    async def check(self) -> None:
        """``BadFacts``, unless the facts fit the protocols and the
        ontology of the knowledge base."""
        self.facts.check(self.protocols, (await self.seen()).ontology)

    async def position(self) -> Position:
        """How far the bridge has come, as the knowledge base has it."""
        return Position.of(await (await self.seen()).mark(self.name))

    @property
    def offset(self) -> int | None:
        """The offset of the next entry to apply, as the bridge that runs
        has it; ``None`` before it has started."""
        return None if self._position is None else self._position.offset

    async def _start(self) -> Position:
        """Take the place that the mark says, having checked that it is a
        place of this log."""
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
        """Apply the log from where the bridge is, until ``stop``.  What
        was set aside is tried again first."""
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
        """Have ``run`` end when it has come to the end of the log: what
        the log has is applied first, so a deployment that stops leaves
        the facts of each message that was sent.  With nothing to apply it
        ends within ``idle`` seconds."""
        self._stopping = True

    async def _take(self, entries: list[Entry]) -> None:
        """Apply *entries*, which begin where the bridge is.  The facts of
        an entry and the place after it are one write."""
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
        """Try each entry that is set aside again.  The offsets of the
        ones that are applied now; the others stay, with what was said
        this time."""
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
        """Put the bridge at *offset* of the log: each entry from there on
        is applied again.  For a deployment whose facts were changed.
        What was set aside from there on is dropped: it comes again."""
        if offset < 0 or offset > self.log.end():
            raise ValueError(f"the log has no offset {offset}")
        async with self._one:
            position = self._position if self._position is not None else await self.position()
            before = None if offset == 0 else digest(self.log.read(offset - 1, 1)[0].value)
            position = Position(offset, before, tuple(one for one in position.set_aside if one.offset < offset))
            await (await self.seen()).apply([], mark=(self.name, position.document()))
            self._position = position
