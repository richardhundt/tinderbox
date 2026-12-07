"""The bridge (``docs/bridge.md``, FACT-1 and 2, BRIDGE-1 to BRIDGE-8):
the log of the returns desk, with a function at each role, and a knowledge
base of a shop.  No test reaches a model.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from bridge_data import DESK, FACTS, QUICK, ROLES, SHOP, applied, desk_run, running, until, whole
from charter.model.protocol import Protocol
from pydantic import JsonValue, ValidationError

from tinderbox.bridge import Bridge, EntityFact, Facts, InvalidFactsError, LinkFact, MarkMismatchError, Position, SetAside, digest
from tinderbox.host import Host
from tinderbox.knowledge import Change, Join, KnowledgeBase, Merge, Ontology, Ref, SqliteStore
from tinderbox.log import Entry, SqliteLog

R1 = Ref(type="Return", id="R-1")


def bridge_of(log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol, facts: Mapping[str, Any] = FACTS, **more: Any) -> Bridge:
    return Bridge(log, knowledge, [refund], Facts.from_mapping(facts), idle=QUICK, **more)


def with_facts(**by_message: Any) -> dict[str, Any]:
    """The facts of the desk, with those of some messages replaced."""
    return {"Refund": {**FACTS["Refund"], **by_message}}


def test_fact_1_a_fact_is_an_entity_with_its_properties_or_a_link_between_two(refund: Protocol) -> None:
    facts = Facts.from_mapping(FACTS)
    entity, link = facts.for_message("Refund", "RequestReturn")
    assert isinstance(entity, EntityFact) and (entity.entity, entity.id, entity.set) == ("Return", "returnId", {"item": "item", "reason": "reason"})
    assert isinstance(link, LinkFact) and link.link == "of_order" and link.ends() == (("Return", "returnId"), ("Order", "orderId"))
    # A message that the deployment names nothing for makes no fact; so does a protocol that it does not name.
    assert facts.for_message("Refund", "Ship") == [] and facts.for_message("Order", "Ask") == [] and Facts.from_mapping({}).for_message("Refund", "Approve") == []
    # The changes of a message, with its values: an entity is merged by its identity, and a link is joined.
    values = {"returnId": "R-1", "orderId": "O-1", "item": "Shoes", "reason": "Too small"}
    assert facts.changes("Refund", "RequestReturn", values, Ontology.model_validate(SHOP)) == [
        Merge(type="Return", properties={"return_id": "R-1", "item": "Shoes", "reason": "Too small"}),
        Join(source=R1, type="of_order", target=Ref(type="Order", id="O-1")),
    ]
    # What is no fact is refused where the deployment file is read: another member, neither kind, an end that names two.
    for wrong in (
        [{"entity": "Return", "id": "returnId", "const": {"status": "open"}}],
        [{"property": "item"}],
        [{"link": "of_order", "from": {"Return": "returnId", "Order": "orderId"}, "to": {"Order": "orderId"}}],
        [{"link": "of_order", "from": {"Return": "returnId"}}],
    ):
        with pytest.raises(ValidationError):
            Facts.from_mapping({"Refund": {"RequestReturn": wrong}})


def test_fact_2_facts_that_do_not_fit_the_protocols_and_the_ontology_are_refused(refund: Protocol) -> None:
    ontology = Ontology.model_validate(SHOP)
    Facts.from_mapping(FACTS).validate([refund], ontology)
    Facts.from_mapping({}).validate([refund], ontology)
    entity = {"entity": "Return", "id": "returnId"}
    for facts, said in (
        ({"Order": {"Ask": [entity]}}, "there is no protocol 'Order': the protocols are Refund"),
        (with_facts(Cancel=[entity]), "'Cancel' is no message of protocol 'Refund'"),
        (with_facts(Approve=[{**entity, "id": "orderId"}]), "Refund.Approve has no value for 'orderId': a fact is made from a parameter that the message binds"),
        # A parameter that the message says is not bound has no value there.
        (with_facts(Approve=[{**entity, "set": {"reason": "rejection"}}]), "Refund.Approve has no value for 'rejection'"),
        (with_facts(Approve=[{"entity": "Ticket", "id": "returnId"}]), "the ontology has no entity type 'Ticket'"),
        (with_facts(Approve=[{**entity, "set": {"colour": "decision"}}]), "'colour' is not a property of 'Return'"),
        (with_facts(Approve=[{**entity, "set": {"return_id": "returnId"}}]), "'return_id' is the identity of 'Return', which 'id' gives"),
        (with_facts(RequestReturn=[{"link": "placed_by", "from": {"Return": "returnId"}, "to": {"Order": "orderId"}}]), "no relationship 'placed_by' joins a Return to a Order"),
        (with_facts(RequestReturn=[{"link": "of_order", "from": {"Order": "orderId"}, "to": {"Return": "returnId"}}]), "no relationship 'of_order' joins a Order to a Return"),
        (with_facts(RequestReturn=[{"link": "of_order", "from": {"Return": "returnId"}, "to": {"Order": "label"}}]), "Refund.RequestReturn has no value for 'label'"),
    ):
        with pytest.raises(InvalidFactsError, match=said):
            Facts.from_mapping(facts).validate([refund], ontology)


async def test_bridge_1_the_facts_of_each_message_are_in_the_knowledge_base(log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 3)
    bridge = bridge_of(log, knowledge, refund)
    assert bridge.offset is None and await bridge.position() == Position()
    await applied(bridge, log)
    # The first return was approved, received and refunded: each value is the one that its message bound.
    first = (await knowledge.get("Return", "R-1")).properties
    assert first == {
        "return_id": "R-1",
        "item": "Trail Runner shoes, size 44",
        "reason": "A full size too small",
        "decision": "approved",
        "label": "DHL-RET-R-1",
        "received": "2026-11-05T15:30:00.000000Z",
        "amount": "89.90",
        "settlement": "refunded",
    }
    # The second was of a worn item, and rejected: it has what its messages bound, and no more.
    second = (await knowledge.get("Return", "R-2")).properties
    assert (second["decision"], second["settlement"]) == ("rejected", "none") and "label" not in second and "amount" not in second
    # Each return is linked to its order.
    assert [(link.source.id, link.target.id) for link in await knowledge.links(type="of_order")] == [("R-1", "O-1"), ("R-2", "O-2"), ("R-3", "O-3")]
    assert [one.id for one in await knowledge.neighbours(Ref(type="Order", id="O-1"), "of_order", incoming=True)] == ["R-1"]
    # The bridge is at the end of the log, with a digest of the last entry, and nothing is set aside.
    position = await bridge.position()
    assert (position.offset, position.set_aside) == (log.end(), ()) and position.digest == digest(log.read(log.end() - 1, 1)[0].value)
    assert bridge.offset == log.end() and await knowledge.mark("host-log") == position.document()


async def test_bridge_2_a_message_makes_its_facts_once_and_no_other_entry_makes_any(tmp_path: Path, log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    seen: list[tuple[int, str, str]] = []

    class Watched(Bridge):
        def changes(self, entry: Mapping[str, Any], ontology: Ontology) -> list[Change]:
            made = super().changes(entry, ontology)
            if len(made) > 0:
                seen.append((len(made), entry["kind"], entry["message"]["message"]))
            return made

    host = Host(log, [(refund, role) for role in ROLES])
    DESK.begin(host, refund, 1)
    # A turn that is parked and released: two entries that are of no message.
    host.park({"protocol": refund.content_hash, "role": "support", "keys": {"returnId": "R-1"}, "cause": 1, "error": "E", "why": "w", "reason": "permanent", "attempts": 1})
    host.release(refund.content_hash, "support", {"returnId": "R-1"})
    await desk_run(log, refund, 1)
    bridge = Watched(log, knowledge, [refund], Facts.from_mapping(FACTS), idle=QUICK)
    await applied(bridge, log)
    # Facts come from the entry of a message that was sent: once for each, and not again from the entry of its receipt.
    assert seen == [(2, "sent", "RequestReturn"), (1, "sent", "Approve"), (1, "sent", "Received"), (1, "sent", "Refund"), (1, "sent", "Refunded")]
    kinds = [kept.value["kind"] for kept in log.read(0, 100)]
    assert kinds.count("received") == kinds.count("sent") and "parked" in kinds and "released" in kinds
    # A message that the deployment names nothing for makes no fact, and the bridge passes it all the same.
    assert "Ship" in [kept.value["message"]["message"] for kept in log.read(0, 100) if kept.value["kind"] == "sent"] and bridge.offset == log.end()
    # A bridge that was not given the protocol of an entry makes nothing of it, whatever its facts name.
    other = Bridge(log, knowledge, [], Facts.from_mapping(FACTS), name="nothing", idle=QUICK)
    assert all(other.changes(kept.value, knowledge.ontology) == [] for kept in log.read(0, 100))
    # A fact is made from any parameter of the message: also from one that it read, as ``Approve`` reads the item and the reason.
    with SqliteStore.create(tmp_path / "reads.sqlite") as store:
        fresh = KnowledgeBase.create(store, Ontology.model_validate(SHOP))
        await applied(bridge_of(log, fresh, refund, {"Refund": {"Approve": [{"entity": "Return", "id": "returnId", "set": {"item": "item", "reason": "reason"}}]}}), log)
        assert (await fresh.get("Return", "R-1")).properties == {"return_id": "R-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small"}


async def test_bridge_3_an_entry_that_is_applied_again_or_late_gives_the_same_facts(tmp_path: Path, log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 3)
    bridge = bridge_of(log, knowledge, refund)
    await applied(bridge, log)
    once = await whole(knowledge)
    # The whole log again, from its start: the same facts.
    await bridge.rewind(0)
    assert (await bridge.position()).offset == 0
    await applied(bridge, log)
    assert await whole(knowledge) == once
    # And in another order: on a knowledge base where each entry is applied last first, by hand.
    with SqliteStore.create(tmp_path / "backwards.sqlite") as store:
        backwards = KnowledgeBase.create(store, Ontology.model_validate({**SHOP, "entity_types": [SHOP["entity_types"][0], {**SHOP["entity_types"][1], "properties": [{**one, "required": False} for one in SHOP["entity_types"][1]["properties"]]}]}))
        for number in (1, 2, 3):
            await backwards.put("Order", {"order_id": f"O-{number}", "item": "Trail Runner shoes, size 44"})
        late = bridge_of(log, backwards, refund)
        for kept in reversed(log.read(0, 1000)):
            changes = late.changes(kept.value, backwards.ontology)
            # The link of a return waits for the return itself, which its last entry here makes: it is made with it.
            await backwards.apply([change for change in changes if isinstance(change, Merge)])
        for kept in log.read(0, 1000):
            await backwards.apply([change for change in late.changes(kept.value, backwards.ontology) if not isinstance(change, Merge)])
        assert await whole(backwards) == once


async def test_bridge_4_an_entry_that_cannot_be_applied_is_set_aside_and_the_stream_goes_on(log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol, caplog: pytest.LogCaptureFixture) -> None:
    await desk_run(log, refund, 3)
    # The order of the second return is not in the knowledge base: its link has no target.
    await knowledge.delete("Order", "O-2")
    bridge = bridge_of(log, knowledge, refund)
    with caplog.at_level(logging.ERROR, logger="tinderbox.bridge.bridge"):
        await applied(bridge, log)
    # The bridge came to the end of the log, and the other returns have their facts.
    position = await bridge.position()
    assert position.offset == log.end() and (await knowledge.get("Return", "R-1")).properties["settlement"] == "refunded" and (await knowledge.get("Return", "R-3")).properties["settlement"] == "refunded"
    # Each entry of the second return is set aside, with what was wrong: first the link, and then, since the return was
    # not made, each later fact of it, which alone lacks what a return requires.
    assert [(one.error, one.why) for one in position.set_aside] == [
        ("NotFoundError", "there is no Order 'O-2'"),
        ("SchemaViolationError", "a Return has 'item'"),
    ]
    aside = [one.offset for one in position.set_aside]
    assert [log.read(offset, 1)[0].value["message"]["keys"] for offset in aside] == [{"returnId": "R-2"}] * 2 and aside == sorted(aside)
    with pytest.raises(LookupError):
        await knowledge.get("Return", "R-2")
    # Each is said, at the level of an error.
    assert [record.getMessage() for record in caplog.records] == [
        f"NOT APPLIED the entry at offset {aside[0]} (NotFoundError: there is no Order 'O-2'): it is set aside, and tried again at the next start",
        f"NOT APPLIED the entry at offset {aside[1]} (SchemaViolationError: a Return has 'item'): it is set aside, and tried again at the next start",
    ]

    # Tried again while what is wrong is still wrong: nothing is applied, and each stays.
    assert await bridge.retry() == [] and [one.offset for one in (await bridge.position()).set_aside] == aside
    # The operator puts the order in, and the entries are tried again, the earliest first: all go through.
    await knowledge.put("Order", {"order_id": "O-2", "item": "Trail Runner shoes, size 44"})
    assert await bridge.retry() == aside and (await bridge.position()).set_aside == ()
    second = (await knowledge.get("Return", "R-2")).properties
    assert (second["item"], second["decision"], second["settlement"]) == ("Trail Runner shoes, size 44", "rejected", "none")
    assert [(link.source.id, link.target.id) for link in await knowledge.links(type="of_order")] == [("R-1", "O-1"), ("R-2", "O-2"), ("R-3", "O-3")]

    # What is set aside is tried again at each start, with nobody asking.
    await knowledge.delete("Return", "R-2")
    await bridge.rewind(0)
    await knowledge.delete("Order", "O-2")
    await applied(bridge, log)
    assert len((await bridge.position()).set_aside) == 2
    await knowledge.put("Order", {"order_id": "O-2", "item": "Trail Runner shoes, size 44"})
    await applied(bridge_of(log, knowledge, refund), log)
    assert (await bridge.position()).set_aside == () and (await knowledge.get("Return", "R-2")).properties["decision"] == "rejected"


class Faulty:
    """A knowledge base whose store fails at a write: a fault, and no
    refusal of the knowledge base."""

    def __init__(self, knowledge: KnowledgeBase, at: int) -> None:
        self._knowledge, self.left = knowledge, at
        self.ontology = knowledge.ontology

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        self.left -= 1
        if self.left == -1:
            # This one write fails, and the store is fine after: an error that is set aside would go unseen.
            raise OSError("the disk is full")
        await self._knowledge.apply(changes, mark=mark)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._knowledge, name)


class From:
    """A log that is not read below an offset."""

    def __init__(self, log: SqliteLog, least: int) -> None:
        self._log, self.least = log, least

    def read(self, start: int, limit: int) -> list[Entry]:
        if start < self.least:
            raise AssertionError(f"the log was read from offset {start}, below {self.least}")
        return self._log.read(start, limit)

    def append(self, value: Any) -> int:
        return self._log.append(value)

    def end(self) -> int:
        return self._log.end()

    def wait(self, offset: int, timeout: float) -> bool:
        return self._log.wait(offset, timeout)


async def test_bridge_5_a_bridge_goes_on_from_its_mark_and_the_facts_and_the_mark_are_never_apart(tmp_path: Path, log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 1)
    await applied(bridge_of(log, knowledge, refund), log)
    end = log.end()
    # A new bridge on the same knowledge base starts at the mark: it reads the entry before it, to know the log, and nothing below.
    await desk_run(log, refund, 2)
    watched = From(log, end - 1)
    again = Bridge(watched, knowledge, [refund], Facts.from_mapping(FACTS), idle=QUICK)
    await applied(again, log)
    assert again.offset == log.end() and (await knowledge.get("Return", "R-2")).properties["decision"] == "rejected"
    reference = await whole(knowledge)

    # A bridge whose writes fail, at any of them, leaves facts and mark as one write left them; the next goes on, and the end is the same.
    for failing in range(8):
        with SqliteStore.create(tmp_path / f"fails-{failing}.sqlite") as store:
            other = KnowledgeBase.create(store, Ontology.model_validate(SHOP))
            for number in (1, 2):
                await other.put("Order", {"order_id": f"O-{number}", "item": "Trail Runner shoes, size 44"})
            with pytest.raises(OSError, match="the disk is full"):
                await applied(Bridge(log, Faulty(other, failing), [refund], Facts.from_mapping(FACTS), idle=QUICK), log)  # type: ignore[arg-type]
            # The mark says exactly which entries have their facts: every message before it, and none from it on.
            position = Position.of(await other.mark("host-log"))
            written = {one.id for one in await other.find("Return")}
            before = {kept.value["message"]["keys"]["returnId"] for kept in log.read(0, 1000)[: position.offset] if kept.value["kind"] == "sent" and kept.value["message"]["message"] == "RequestReturn"}
            assert written == before
            await applied(bridge_of(log, other, refund), log)
            assert await whole(other) == reference


async def test_bridge_6_a_mark_that_is_not_of_this_log_is_refused_and_a_rewind_puts_it_right(tmp_path: Path, log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 2)
    await applied(bridge_of(log, knowledge, refund), log)
    # A log that ends before the mark: the log has lost entries, or the knowledge base is of another log.
    with SqliteLog.create(tmp_path / "short.sqlite") as short:
        for kept in log.read(0, 5):
            short.append(kept.value)
        with pytest.raises(MarkMismatchError, match=f"is at offset {log.end()}, and the log ends before that"):
            async with asyncio.timeout(5):
                await bridge_of(short, knowledge, refund).run()
    # A log that is as long, and has another entry before the mark.
    with SqliteLog.create(tmp_path / "other.sqlite") as other:
        entries = [kept.value for kept in log.read(0, 1000)]
        for value in entries[:-1]:
            other.append(value)
        other.append({**entries[-1], "envelope": {"another": "log"}})
        bridge = bridge_of(other, knowledge, refund)
        with pytest.raises(MarkMismatchError, match="of another log: the entry before that offset is not the one"):
            async with asyncio.timeout(5):
                await bridge.run()
        # The operator says from where: the bridge is put at a place of this log, and applies it from there.
        await bridge.rewind(0)
        await applied(bridge, other)
        assert (await bridge.position()).digest == digest(other.read(other.end() - 1, 1)[0].value)
    # The mark fits its own log again only when it is put there.
    with pytest.raises(MarkMismatchError):
        async with asyncio.timeout(5):
            await bridge_of(log, knowledge, refund).run()


async def test_bridge_7_a_rewind_applies_the_log_again_from_an_offset(log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 2)
    # At first the deployment names no fact for the reason of a return.
    slim = with_facts(RequestReturn=[{"entity": "Return", "id": "returnId", "set": {"item": "item"}}])
    await applied(bridge_of(log, knowledge, refund, slim), log)
    assert "reason" not in (await knowledge.get("Return", "R-1")).properties
    # Its facts are changed.  A bridge with the new ones goes on from the mark, and what is before it stays as it was...
    bridge = bridge_of(log, knowledge, refund)
    await applied(bridge, log)
    assert "reason" not in (await knowledge.get("Return", "R-1")).properties
    # ...until it is put at the start again: then each message makes the facts that are named for it now.
    await bridge.rewind()
    await applied(bridge, log)
    assert (await knowledge.get("Return", "R-1")).properties["reason"] == "A full size too small" and len(await knowledge.links(type="of_order")) == 2

    # A rewind to an offset keeps what was set aside before it, and drops what was set aside from it on: that comes again.
    aside = (SetAside(1, "SchemaViolationError", "one"), SetAside(4, "NotFoundError", "another"))
    await knowledge.apply([], mark=("host-log", Position(log.end(), digest(log.read(log.end() - 1, 1)[0].value), aside).document()))
    await bridge_of(log, knowledge, refund).rewind(3)
    position = Position.of(await knowledge.mark("host-log"))
    assert (position.offset, position.digest, position.set_aside) == (3, digest(log.read(2, 1)[0].value), aside[:1])
    for wrong in (-1, log.end() + 1):
        with pytest.raises(ValueError, match="the log has no offset"):
            await bridge.rewind(wrong)
    # A rewind while the bridge runs: it applies from there, with no restart.
    await knowledge.apply([], mark=("host-log", Position().document()))
    runner = bridge_of(log, knowledge, refund)
    async with running(runner):
        await until(lambda: runner.offset == log.end())
        await knowledge.delete("Return", "R-2")
        await runner.rewind(0)
        # The bridge that runs is at the start again, and comes to the end a second time.
        assert runner.offset == 0
        await until(lambda: runner.offset == log.end())
        assert (await knowledge.get("Return", "R-2")).properties["decision"] == "rejected"


async def test_bridge_8_the_steps_are_the_deployments_to_change_and_two_bridges_have_two_marks(log: SqliteLog, knowledge: KnowledgeBase, refund: Protocol) -> None:
    await desk_run(log, refund, 2)
    asides: list[tuple[int, str]] = []

    class OwnFacts(Bridge):
        """Which facts an entry makes, written in code: a return for each request, with its item in capitals."""

        def changes(self, entry: Mapping[str, Any], ontology: Ontology) -> list[Change]:
            if entry.get("kind") != "sent" or entry["message"]["message"] != "RequestReturn":
                return []
            name, item = entry["message"]["keys"]["returnId"], entry["message"]["out"]["item"].upper()
            # The second return gets a property that a return does not have.
            return [Merge(type="Return", properties={"return_id": name, "item": item, **({"colour": "red"} if name == "R-2" else {})})]

        def on_set_aside(self, kept: Entry, error: Exception) -> None:
            asides.append((kept.offset, type(error).__name__))

    own = OwnFacts(log, knowledge, [refund], Facts.from_mapping({}), name="in-capitals", idle=QUICK)
    await applied(own, log)
    assert (await knowledge.get("Return", "R-1")).properties == {"return_id": "R-1", "item": "TRAIL RUNNER SHOES, SIZE 44"}
    # What its own step makes and the knowledge base does not take is set aside like any other, and its own step is told.
    assert len(asides) == 1 and asides[0][1] == "SchemaViolationError" and [one.offset for one in (await own.position()).set_aside] == [asides[0][0]]

    # A second bridge on the same knowledge base, under another name, has a mark of its own and starts at the start.
    plain = bridge_of(log, knowledge, refund)
    assert await plain.position() == Position() and (await own.position()).offset == log.end()
    await applied(plain, log)
    assert (await knowledge.get("Return", "R-1")).properties["decision"] == "approved" and (await plain.position()).set_aside == ()
    assert await knowledge.mark("in-capitals") != await knowledge.mark("host-log")

    # A stop ends the run, and a bridge that stopped runs again.
    async with running(plain) as task:
        await until(lambda: plain.offset == log.end())
    assert task.done() and task.exception() is None
    await applied(plain, log)
    # A bridge that is asked to stop first comes to the end of the log: here, one that is stopped before it has read anything.
    await desk_run(log, refund, 3)
    eager = bridge_of(log, knowledge, refund, name="eager")
    eager.stop()
    async with asyncio.timeout(5):
        await eager.run()
    assert eager.offset == log.end() and (await knowledge.get("Return", "R-3")).properties["settlement"] == "refunded"
    # Facts that do not fit are refused when the run begins, and nothing is read.
    with pytest.raises(InvalidFactsError, match="'Cancel' is no message"):
        async with asyncio.timeout(5):
            await bridge_of(log, knowledge, refund, with_facts(Cancel=[]), name="unfit").run()
    assert await knowledge.mark("unfit") is None
