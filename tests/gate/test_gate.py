"""The gate (``docs/gate.md``, GATE-1 to GATE-7)."""

from __future__ import annotations

from pathlib import Path

import pytest
from flint.model.protocol import Protocol

from tinderbox.gate import Gate, NotAScope, Scopes, SqliteGrantStore, UnknownNoun, UnknownRole

NOUNS = ["Customer", "Order", "Ticket"]


async def test_gate_1_a_role_is_a_role_of_a_protocol_by_the_name_of_its_protocol(store: SqliteGrantStore, refund: Protocol, later: Protocol) -> None:
    gate = Gate(store, nouns=NOUNS)
    assert gate.roles() == []
    gate.load(refund)
    assert gate.roles() == ["Refund/customer", "Refund/support"]
    await gate.grant("Refund/support", "Order:read")
    # Another version of the protocol has another hash and the same name: the role keeps its grants.
    assert later.content_hash != refund.content_hash
    gate.load(later)
    assert gate.roles() == ["Refund/customer", "Refund/support", "Refund/warehouse"]
    assert await gate.scopes("Refund/support") == Scopes(["Order:read"])
    # With two versions in force, the roles are those of either, in whatever order they come.
    assert Gate(store, nouns=NOUNS, protocols=[later, refund]).roles() == ["Refund/customer", "Refund/support", "Refund/warehouse"]
    with pytest.raises(ValueError, match="a gate loads a protocol"):
        gate.load("Refund")  # type: ignore[arg-type]


async def test_gate_2_a_grant_gives_a_role_a_scope_and_a_revoke_takes_it(gate: Gate) -> None:
    assert await gate.scopes("Refund/support") == Scopes() and await gate.grants() == {}
    await gate.grant("Refund/support", "Order:read")
    await gate.grant("Refund/support", "Customer:read")
    await gate.grant("Refund/support", "Order:read")
    await gate.grant("Refund/customer", "Ticket:write")
    assert await gate.scopes("Refund/support") == Scopes(["Customer:read", "Order:read"])
    assert await gate.grants() == {"Refund/customer": Scopes(["Ticket:write"]), "Refund/support": Scopes(["Customer:read", "Order:read"])}
    await gate.revoke("Refund/support", "Order:read")
    await gate.revoke("Refund/support", "Order:read")
    assert await gate.scopes("Refund/support") == Scopes(["Customer:read"])
    # One role's grants are not another's.
    assert await gate.scopes("Refund/customer") == Scopes(["Ticket:write"])


async def test_gate_3_a_role_that_no_loaded_protocol_has_is_refused(gate: Gate) -> None:
    with pytest.raises(UnknownRole, match="'clerk' is not a role of protocol 'Refund': customer, support"):
        await gate.grant("Refund/clerk", "Order:read")
    with pytest.raises(UnknownRole, match="no protocol 'Refnd' is loaded"):
        await gate.grant("Refnd/support", "Order:read")
    with pytest.raises(UnknownRole):
        await gate.scopes("Order/buyer")
    with pytest.raises(UnknownRole):
        await gate.grant("Refund/support/more", "Order:read")
    for name in ("", " loader"):
        with pytest.raises(ValueError, match="is not the name of a role"):
            await gate.grant(name, "Order:read")
    assert await gate.grants() == {}


async def test_gate_4_a_name_outside_any_protocol_holds_scopes_in_the_same_way(gate: Gate) -> None:
    await gate.grant("loader", "*:write")
    await gate.grant("loader", "Order:read")
    assert await gate.scopes("loader") == Scopes(["*:write", "Order:read"])
    await gate.revoke("loader", "Order:read")
    assert await gate.scopes("loader") == Scopes(["*:write"])
    # Such a name is not checked: one with no grant has no scope, and is allowed nothing.
    assert await gate.scopes("browser") == Scopes() and not (await gate.scopes("browser")).allows("read", "Order")
    assert "loader" not in gate.roles()


async def test_gate_5_a_scope_names_a_noun_that_the_gate_was_given(gate: Gate) -> None:
    with pytest.raises(UnknownNoun, match="'Ordr' of 'Ordr:read' is not a noun here: Customer, Order, Ticket"):
        await gate.grant("Refund/support", "Ordr:read")
    with pytest.raises(NotAScope):
        await gate.grant("Refund/support", "Order")
    with pytest.raises(NotAScope):
        await gate.grant("Refund/support", "Order:delete")
    assert await gate.grants() == {}
    await gate.grant("Refund/support", "*:read")
    await gate.grant("Refund/support", "Order:*")
    assert await gate.scopes("Refund/support") == Scopes(["*:read", "Order:*"])


async def test_gate_6_the_grants_are_in_the_store_and_the_protocols_are_given_each_time(tmp_path: Path, refund: Protocol) -> None:
    path = tmp_path / "grants.sqlite"
    with SqliteGrantStore.create(path) as store:
        await Gate(store, nouns=NOUNS, protocols=[refund]).grant("Refund/support", "Order:read")
    with SqliteGrantStore.open(path) as again:
        assert await Gate(again, nouns=NOUNS, protocols=[refund]).scopes("Refund/support") == Scopes(["Order:read"])
        # A gate that is not given the protocol does not have its roles, whatever the store has.
        with pytest.raises(UnknownRole):
            await Gate(again, nouns=NOUNS).scopes("Refund/support")


async def test_gate_7_a_grant_that_the_protocols_and_the_nouns_no_longer_bear_is_found_and_can_be_removed(store: SqliteGrantStore, refund: Protocol) -> None:
    before = Gate(store, nouns=NOUNS, protocols=[refund])
    await before.grant("Refund/support", "Order:read")
    await before.grant("Refund/support", "Ticket:read")
    await before.grant("loader", "Ticket:write")
    assert await before.stale() == []
    # The ontology lost a type, and the protocol is not in force.
    after = Gate(store, nouns=["Customer", "Order"])
    assert await after.stale() == [("Refund/support", "Order:read"), ("Refund/support", "Ticket:read"), ("loader", "Ticket:write")]
    # It is a finding, not a refusal: the other grants of the name are read as before.
    assert await after.scopes("loader") == Scopes(["Ticket:write"])
    for role, scope in await after.stale():
        await after.revoke(role, scope)
    assert await after.stale() == [] and await after.grants() == {}
