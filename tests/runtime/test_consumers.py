"""The consumers of the runtime's log, as an operator sees them
(``docs/runtime.md``, CONSUMER-1 to CONSUMER-3).

The consumer here is a small one of the tests' own, which counts the
entries of the log.  The bridge as a consumer, over HTTP, is CONSUMER-4
(``tests/bridge/test_consumer_routes.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

import pytest
from charter.model.protocol import Protocol
from runtime_data import DESK

from tinderbox.log import Log, SqliteLog
from tinderbox.gate import PermissionDeniedError, Scopes
from tinderbox.runtime import DuplicateConsumerError, Runtime, UnknownConsumerError


@dataclass(frozen=True)
class Kept:
    offset: int
    error: str
    why: str


@dataclass(frozen=True)
class At:
    offset: int = 0
    set_aside: tuple[Kept, ...] = ()


class Tally:
    """A consumer that notes the offset of each entry of a log.  While it
    is ``broken`` it applies none, and sets each aside."""

    def __init__(self, log: Log) -> None:
        self.log = log
        self.at = At()
        self.applied: list[int] = []
        self.broken = False

    def take(self) -> None:
        """Apply what the log has got."""
        for kept in self.log.read(self.at.offset, 100):
            if self.broken:
                self.at = At(kept.offset + 1, (*self.at.set_aside, Kept(kept.offset, "Broken", "the tally is broken")))
            else:
                self.applied.append(kept.offset)
                self.at = replace(self.at, offset=kept.offset + 1)

    async def position(self) -> At:
        return self.at

    async def retry(self) -> list[int]:
        if self.broken:
            self.at = replace(self.at, set_aside=tuple(replace(one, why="the tally is still broken") for one in self.at.set_aside))
            return []
        now = [one.offset for one in self.at.set_aside]
        self.applied.extend(now)
        self.at = replace(self.at, set_aside=())
        return now

    async def rewind(self, offset: int = 0) -> None:
        if offset < 0 or offset > self.log.end():
            raise ValueError(f"the log has no offset {offset}")
        self.at = At(offset, tuple(one for one in self.at.set_aside if one.offset < offset))


def test_consumer_1_a_consumer_is_attached_by_a_name_until_the_block_is_left(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    first, second = Tally(log), Tally(log)
    assert runtime.consumers() == {}
    with runtime.attach("bridge", first):
        with runtime.attach("index", second):
            # By its name, in the order in which they were attached.
            assert list(runtime.consumers().items()) == [("bridge", first), ("index", second)]
            assert runtime.consumer("bridge") is first and runtime.consumer("index") is second
            # A second one by a name is refused, and takes nothing away.
            with pytest.raises(DuplicateConsumerError, match="a consumer 'bridge' is attached already"):
                with runtime.attach("bridge", second):
                    pass
            assert runtime.consumer("bridge") is first
            # What is handed out is a copy: nobody attaches by writing to it.
            runtime.consumers()["other"] = second
            assert sorted(runtime.consumers()) == ["bridge", "index"]
        assert list(runtime.consumers()) == ["bridge"]
        with pytest.raises(UnknownConsumerError, match="there is no consumer 'index': the consumers are bridge"):
            runtime.consumer("index")
    assert runtime.consumers() == {}
    with pytest.raises(UnknownConsumerError, match="the consumers are none"):
        runtime.consumer("bridge")
    assert issubclass(UnknownConsumerError, LookupError) and issubclass(DuplicateConsumerError, ValueError)
    # The runtime asks nothing of a consumer by itself: attaching one moved nothing.
    assert first.at == At() and first.applied == []


async def test_consumer_2_an_operator_sees_how_far_each_consumer_has_come(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    ahead, behind = Tally(log), Tally(log)
    with runtime.attach("ahead", ahead), runtime.attach("behind", behind):
        # Only who holds the scope to read the consumers: to write them is another, and so is every entity type.
        for held in (Scopes(), Scopes(["runtime.consumers:write", "runtime.parked:read", "*:read"])):
            with pytest.raises(PermissionDeniedError, match="no scope lets a caller read runtime.consumers: it takes runtime.consumers:read"):
                await runtime.operating(held).consumers()
        operator = runtime.operating(Scopes(["runtime.consumers:read"]))
        assert await operator.consumers() == [{"name": "ahead", "offset": 0, "end": 0, "set_aside": []}, {"name": "behind", "offset": 0, "end": 0, "set_aside": []}]

        # Two returns are two entries each.  One consumer applies them; the other has not looked yet.
        DESK.begin(runtime.host, refund, 2)
        ahead.take()
        assert await operator.consumers() == [{"name": "ahead", "offset": 4, "end": 4, "set_aside": []}, {"name": "behind", "offset": 0, "end": 4, "set_aside": []}]

        # What a consumer could not apply is shown with its offset, the name of the error, and what it said.
        behind.broken = True
        behind.take()
        shown = (await operator.consumers())[1]
        assert (shown["name"], shown["offset"], shown["end"]) == ("behind", 4, 4)
        assert shown["set_aside"] == [{"offset": offset, "error": "Broken", "why": "the tally is broken"} for offset in range(4)]
        assert json.dumps(await operator.consumers())  # what an operator is shown is JSON
    assert await runtime.operating(Scopes(["runtime.consumers:read"])).consumers() == []


async def test_consumer_3_an_operator_has_a_consumer_retry_and_rewind(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    tally, other = Tally(log), Tally(log)
    DESK.begin(runtime.host, refund, 2)
    with runtime.attach("tally", tally), runtime.attach("other", other):
        operator = runtime.operating(Scopes(["runtime.consumers:write", "runtime.consumers:read"]))
        tally.broken = True
        tally.take()
        # A retry and a rewind take the scope to write the consumers; who may only see them does neither, and nothing is done.
        looking = runtime.operating(Scopes(["runtime.consumers:read", "runtime.parked:write"]))
        for refused in (looking.retry("tally"), looking.rewind("tally", 0)):
            with pytest.raises(PermissionDeniedError, match="no scope lets a caller write runtime.consumers: it takes runtime.consumers:write"):
                await refused
        assert len(tally.at.set_aside) == 4 and tally.applied == []
        # A retry while what was wrong is still wrong: nothing is applied, and what stays is shown as it was said this time.
        again = await operator.retry("tally")
        assert again["applied"] == [] and [(one["offset"], one["why"]) for one in again["set_aside"]] == [(offset, "the tally is still broken") for offset in range(4)]
        # Mended: the offsets that are applied now, and nothing stays.
        tally.broken = False
        assert await operator.retry("tally") == {"applied": [0, 1, 2, 3], "set_aside": []}
        assert tally.applied == [0, 1, 2, 3] and await operator.retry("tally") == {"applied": [], "set_aside": []}
        # It is the consumer of that name, and no other.
        assert other.applied == [] and other.at == At()

        # A rewind puts the consumer at an offset, and it applies the log again from there.
        await operator.rewind("tally", 2)
        assert (await operator.consumers())[0]["offset"] == 2
        tally.take()
        assert tally.applied == [0, 1, 2, 3, 2, 3]
        # With no offset, from the start of the log.
        await operator.rewind("tally")
        assert tally.at == At() and other.at == At()
        # An offset that the log does not have is the consumer's to refuse, and moves nothing.
        tally.take()
        for wrong in (5, -1):
            with pytest.raises(ValueError, match=f"the log has no offset {wrong}"):
                await operator.rewind("tally", wrong)
        assert tally.at.offset == 4

        # A name that no consumer has.
        with pytest.raises(UnknownConsumerError, match="there is no consumer 'nobody'"):
            await operator.retry("nobody")
        with pytest.raises(UnknownConsumerError, match="there is no consumer 'nobody'"):
            await operator.rewind("nobody", 0)
