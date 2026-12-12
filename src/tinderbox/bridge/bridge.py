"""Log-to-knowledge-base projector.

Tails a host log and applies deployment-declared message facts (``facts.py``) to a
knowledge base at least once::

    bridge = Bridge(log, knowledge, [refund], Facts.from_mapping({"Refund": {...}}))
    await bridge.run()                 # runs from persisted mark until ``stop``

The host log is the source of truth and has no awareness of the bridge. The bridge
persists its log cursor as a mark in the knowledge base in the same transaction as
the facts, ensuring cursor and data never diverge.

If the knowledge base rejects an entry (for example, an ontology mismatch, a
missing link target, or a missing scope), the bridge records the entry as set
aside with its offset and error details, then continues to the next entry.
Set-aside entries are retried on every startup and whenever ``retry`` is called.
Late or repeated application is safe because each message parameter is bound once
per enactment.

The dispatcher does not wait for the bridge, so an agent turn may execute before
the bridge has projected the triggering log entry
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

from charter.model.protocol import Protocol
from pydantic import JsonValue

from tinderbox.bridge.facts import Facts
from tinderbox.host import FORM, PROTOCOL_FORM, SENT
from tinderbox.knowledge import AuthorityTier, Change, Knowledge, Ontology
from tinderbox.log import Entry, Log

logger = logging.getLogger(__name__)

MARK = "host-log"
"""Default mark name storing the bridge's log position in the knowledge base."""

IDLE = 0.5
"""Seconds to wait for new log entries before re-checking whether ``stop`` was requested."""

NOT_APPLIED = (ValueError, LookupError, PermissionError)
"""Knowledge base exceptions treated as non-fatal per-entry rejections.

Covers ontology violations, missing entities, and missing scopes. Entries
raising one of these are set aside for later retry; any other exception is
treated as a fatal fault and terminates ``run``.
"""


class MarkMismatchError(Exception):
    """Raised on startup if the persisted mark does not match the current log.

    Occurs if the log ends before the mark's offset or if the entry preceding
    that offset has a different digest. Use ``rewind`` to reposition the bridge
    to a valid offset in the log.
    """


@dataclass(frozen=True)
class SetAside:
    """Record of a log entry whose facts could not be applied.

    Attributes:
        offset: Log offset of the rejected entry.
        error: Exception class name.
        why: Exception message.
    """

    offset: int
    error: str
    why: str


@dataclass(frozen=True)
class Position:
    """Persisted bridge cursor in the host log.

    Attributes:
        offset: Offset of the next log entry to process.
        digest: SHA-256 digest of the entry immediately preceding ``offset``, or
            ``None`` at offset 0.
        set_aside: Entries before ``offset`` that failed to apply and await retry.
    """

    offset: int = 0
    digest: str | None = None
    set_aside: tuple[SetAside, ...] = ()

    def document(self) -> JsonValue:
        """Serialize this position to the JSON mark document persisted in the knowledge base."""
        return {"offset": self.offset, "digest": self.digest, "set_aside": [{"offset": one.offset, "error": one.error, "why": one.why} for one in self.set_aside]}

    @classmethod
    def of(cls, document: Any) -> Position:
        """Deserialize a position from *document*, or return offset 0 if *document* is ``None``."""
        if document is None:
            return cls()
        return cls(document["offset"], document["digest"], tuple(SetAside(one["offset"], one["error"], one["why"]) for one in document["set_aside"]))


def digest(value: object) -> str:
    """Return a canonical SHA-256 hex digest of a log entry value for log-identity verification."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


class Bridge:
    """Tails a host log and projects declared message facts into a knowledge base.

    Args:
        log: Host log to consume.
        knowledge: Target knowledge base.
        protocols: Protocols whose sent messages produce facts.
        facts: Declarative message-to-fact mappings.
        name: Mark name storing cursor state (allows multiple independent bridges
            on one knowledge base).
        idle: Poll wait timeout in seconds when caught up to the log tail.
        batch: Maximum log entries read per iteration.

    Subclass hooks:
        get_knowledge: Return the ``Knowledge`` handle used for the current batch.
        changes: Translate a log entry into knowledge base ``Change`` operations.
        on_set_aside: Handle notification or logging when an entry is set aside.
    """

    def __init__(
        self,
        log: Log,
        knowledge: Knowledge,
        protocols: Iterable[Protocol],
        facts: Facts,
        *,
        name: str = MARK,
        idle: float = IDLE,
        batch: int = 100,
        default_tier: AuthorityTier | None = None,
        actor: str | None = None,
    ) -> None:
        self.log = log
        self.knowledge = knowledge
        self.protocols = list(protocols)
        self.facts = facts
        self.name = name
        self.idle = idle
        self.batch = batch
        self.default_tier = default_tier
        self.actor = actor
        self._names = {protocol.content_hash: protocol.name for protocol in self.protocols}
        self._known_protocol_names = {protocol.name for protocol in self.protocols}
        self._position: Position | None = None
        self._stopping = False
        # Serialize batch application, retry, and rewind operations.
        self._one = asyncio.Lock()

    # -- subclass hooks ----------------------------------------------------------------

    async def get_knowledge(self) -> Knowledge:
        """Return the ``Knowledge`` handle used to apply the current batch."""
        return self.knowledge

    def changes(self, entry: Mapping[str, Any], ontology: Ontology) -> list[Change]:
        """Return the ``Change`` operations produced by *entry*.

        Learns protocol content-hash to name mappings from ``host.protocol/1``
        entries, emits declared facts for sent messages (``form == FORM`` and
        ``kind == SENT``) belonging to a configured or learned protocol, and
        returns an empty list for all other entries. Because each message is
        sent once, its facts are emitted once.
        """
        if entry.get("form") == PROTOCOL_FORM:
            protocol_hash = entry.get("protocol")
            body = entry.get("body")
            if isinstance(protocol_hash, str) and isinstance(body, Mapping) and isinstance(body.get("name"), str):
                if body["name"] in self._known_protocol_names:
                    self._names.setdefault(protocol_hash, body["name"])
            return []
        if entry.get("form") != FORM or entry.get("kind") != SENT:
            return []
        message = entry["message"]
        protocol = self._names.get(message["protocol"])
        if protocol is None:
            return []
        values = {**message.get("keys", {}), **message.get("in", {}), **message.get("out", {})}
        return self.facts.changes(
            protocol,
            message["message"],
            values,
            ontology,
            default_tier=self.default_tier,
            actor=self.actor,
        )

    def on_set_aside(self, entry: Entry, error: Exception) -> None:
        """Handle a rejected entry that has been set aside.

        Logs one ``ERROR`` message to the application logger by default.
        """
        logger.error("NOT APPLIED the entry at offset %s (%s: %s): it is set aside, and tried again at the next start", entry.offset, type(error).__name__, error)

    # -- validation and cursor state ---------------------------------------------------

    async def check(self) -> None:
        """Validate configured facts against the protocols and knowledge base ontology.

        Raises:
            InvalidFactsError: If any declared fact is invalid.
        """
        self.facts.validate(self.protocols, (await self.get_knowledge()).ontology)

    async def position(self) -> Position:
        """Return the bridge's current ``Position`` as persisted in the knowledge base mark."""
        return Position.of(await (await self.get_knowledge()).mark(self.name))

    @property
    def offset(self) -> int | None:
        """Offset of the next entry to apply in the running bridge, or ``None`` before startup."""
        return None if self._position is None else self._position.offset

    async def _start(self) -> Position:
        """Load the persisted mark, verify it matches ``self.log``, and initialize ``self._position``."""
        position = await self.position()
        if position.offset > 0:
            before = self.log.read(position.offset - 1, 1)
            if len(before) == 0:
                raise MarkMismatchError(f"the mark '{self.name}' is at offset {position.offset}, and the log ends before that: the log has lost entries, or the knowledge base is of another log")
            if digest(before[0].value) != position.digest:
                raise MarkMismatchError(f"the mark '{self.name}' is at offset {position.offset} of another log: the entry before that offset is not the one that it has")
        self._position = position
        return position

    # -- main loop ---------------------------------------------------------------------

    async def run(self) -> None:
        """Tail the log from the persisted position until ``stop`` is called.

        Validates facts, verifies the stored mark, and retries all set-aside
        entries before consuming new entries.
        """
        try:
            async with self._one:
                await self.check()
                await self._start()
                await self._retry()
            while True:
                async with self._one:
                    # Hold the lock across read and apply so rewind never interleaves between them.
                    assert self._position is not None
                    entries = self.log.read(self._position.offset, self.batch)
                    if len(entries) > 0:
                        await self._apply_batch(entries)
                if len(entries) == 0:
                    if self._stopping:
                        break
                    # Offload blocking log.wait to a worker thread so the event loop stays responsive.
                    await asyncio.to_thread(self.log.wait, self._position.offset, self.idle)
        finally:
            self._stopping = False

    def stop(self) -> None:
        """Request a graceful shutdown once ``run`` drains the current log tail.

        ``run`` finishes applying every entry already present in the log before
        exiting within ``idle`` seconds once caught up.
        """
        self._stopping = True

    async def _apply_batch(self, entries: list[Entry]) -> None:
        """Apply a contiguous batch of *entries* starting at the current position.

        Commits each entry's facts and updated cursor position in a single
        transaction.
        """
        knowledge = await self.get_knowledge()
        position = self._position
        assert position is not None
        written = True
        for kept in entries:
            after = replace(position, offset=kept.offset + 1, digest=digest(kept.value))
            changes = self.changes(kept.value, knowledge.ontology)
            if len(changes) == 0:
                # Entry produces no facts: advance cursor in memory and flush with the next write.
                position, written = after, False
                continue
            try:
                await knowledge.apply(changes, mark=(self.name, after.document()))
                position = after
            except NOT_APPLIED as error:
                position = replace(after, set_aside=(*after.set_aside, SetAside(kept.offset, type(error).__name__, str(error))))
                await knowledge.apply([], mark=(self.name, position.document()))
                self.on_set_aside(kept, error)
            written = True
        if not written:
            await knowledge.apply([], mark=(self.name, position.document()))
        self._position = position

    # -- operator controls -------------------------------------------------------------

    async def retry(self) -> list[int]:
        """Retry all set-aside entries and return the offsets that succeeded.

        Entries that still fail remain set aside with updated error details.
        """
        async with self._one:
            if self._position is None:
                await self._start()
            return await self._retry()

    async def _retry(self) -> list[int]:
        knowledge = await self.get_knowledge()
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
        """Reset the bridge cursor to *offset* so entries from *offset* onward are re-applied.

        Intended for deployments whose fact mappings have changed. Drops any
        set-aside entries at or after *offset* since they will be visited again.

        Raises:
            ValueError: If *offset* is outside ``0..log.end()``.
        """
        if offset < 0 or offset > self.log.end():
            raise ValueError(f"the log has no offset {offset}")
        async with self._one:
            position = self._position if self._position is not None else await self.position()
            before = None if offset == 0 else digest(self.log.read(offset - 1, 1)[0].value)
            position = Position(offset, before, tuple(one for one in position.set_aside if one.offset < offset))
            await (await self.get_knowledge()).apply([], mark=(self.name, position.document()))
            self._position = position
