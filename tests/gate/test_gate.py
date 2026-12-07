"""The gate (``docs/gate.md``, GATE-1 to GATE-10)."""

from __future__ import annotations

from pathlib import Path

import pytest
from charter.model.protocol import Protocol

from tinderbox.gate import GRANTS, Gate, InvalidScopeError, Scopes, SqliteGrantStore, UnknownNounError, UnknownRoleError
from tinderbox.gate.__main__ import main

NOUNS = ["Customer", "Order", "Ticket"]


async def test_gate_1_a_role_is_a_role_of_a_protocol_by_the_name_of_its_protocol(store: SqliteGrantStore, refund: Protocol, later: Protocol) -> None:
    gate = Gate(store, nouns=NOUNS)
    assert await gate.roles() == []
    await gate.load(refund)
    assert await gate.roles() == ["Refund/customer", "Refund/support"]
    assert await gate.validate_role("Refund/support") == "Refund/support"
    await gate.grant("Refund/support", "Order:read")
    # Another version of the protocol has another hash and the same name: the role keeps its grants.
    assert later.content_hash != refund.content_hash
    await gate.load(later)
    assert await gate.roles() == ["Refund/customer", "Refund/support", "Refund/warehouse"]
    assert await gate.scopes("Refund/support") == Scopes(["Order:read"])
    # The roles of a name are those of each version that was loaded, in whatever order they came.
    await gate.load(refund)
    assert await gate.roles() == ["Refund/customer", "Refund/support", "Refund/warehouse"]
    with pytest.raises(ValueError, match="a gate loads a protocol"):
        await gate.load("Refund")  # type: ignore[arg-type]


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
    with pytest.raises(UnknownRoleError, match="'clerk' is not a role of protocol 'Refund': customer, support"):
        await gate.grant("Refund/clerk", "Order:read")
    with pytest.raises(UnknownRoleError, match="no protocol 'Refnd' is loaded"):
        await gate.grant("Refnd/support", "Order:read")
    with pytest.raises(UnknownRoleError):
        await gate.scopes("Order/buyer")
    with pytest.raises(UnknownRoleError):
        await gate.validate_role("Refund/support/more")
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
    assert "loader" not in await gate.roles()


async def test_gate_5_a_scope_names_a_noun_that_the_gate_was_given(gate: Gate) -> None:
    with pytest.raises(UnknownNounError, match="'Ordr' of 'Ordr:read' is not a noun here: Customer, Order, Ticket"):
        await gate.grant("Refund/support", "Ordr:read")
    with pytest.raises(InvalidScopeError):
        await gate.grant("Refund/support", "Order")
    with pytest.raises(InvalidScopeError):
        await gate.grant("Refund/support", "Order:delete")
    assert await gate.grants() == {}
    await gate.grant("Refund/support", "*:read")
    await gate.grant("Refund/support", "Order:*")
    assert await gate.scopes("Refund/support") == Scopes(["*:read", "Order:*"])
    # The nouns are set again when they change.
    gate.nouns = frozenset({"Order", "Return"})
    await gate.grant("Refund/support", "Return:write")
    with pytest.raises(UnknownNounError):
        await gate.grant("Refund/support", "Ticket:read")


async def test_gate_6_the_roles_and_the_grants_are_in_the_store(tmp_path: Path, refund: Protocol) -> None:
    path = tmp_path / "grants.sqlite"
    with SqliteGrantStore.create(path) as store:
        first = Gate(store, nouns=NOUNS)
        await first.load(refund)
        await first.grant("Refund/support", "Order:read")
    with SqliteGrantStore.open(path) as again:
        # No protocol is handed over: the store has the roles.
        gate = Gate(again, nouns=NOUNS)
        assert await gate.roles() == ["Refund/customer", "Refund/support"]
        assert await gate.scopes("Refund/support") == Scopes(["Order:read"])


async def test_gate_7_a_grant_that_the_protocols_and_the_nouns_no_longer_bear_is_found_and_can_be_removed(gate: Gate) -> None:
    await gate.grant("Refund/support", "Order:read")
    await gate.grant("Refund/support", "Ticket:read")
    await gate.grant("loader", "Ticket:write")
    assert await gate.stale() == []
    # The ontology lost a type.
    gate.nouns = frozenset({"Customer", "Order"})
    assert await gate.stale() == [("Refund/support", "Ticket:read"), ("loader", "Ticket:write")]
    # The protocol is forgotten: its roles are gone, and their grants are stale.
    await gate.forget("Refund")
    assert await gate.roles() == []
    assert await gate.stale() == [("Refund/support", "Order:read"), ("Refund/support", "Ticket:read"), ("loader", "Ticket:write")]
    with pytest.raises(UnknownRoleError):
        await gate.scopes("Refund/support")
    # It is a finding, not a refusal: the other grants of the name are read as before.
    assert await gate.scopes("loader") == Scopes(["Ticket:write"])
    for role, scope in await gate.stale():
        await gate.revoke(role, scope)
    assert await gate.stale() == [] and await gate.grants() == {}


async def test_gate_8_a_noun_with_a_dot_is_its_owners_and_the_gate_is_told_which_there_are(gate: Gate) -> None:
    assert gate.owned == {}
    # A noun of an owner that the gate was not told of is not checked: it is whatever its owner says it is.
    await gate.grant("operator", "runtime.anything:read")
    with gate.own("runtime", ["log", "parked", "consumers"]):
        assert gate.owned == {"runtime": {"log", "parked", "consumers"}}
        # Now a scope on a noun of that owner names one that it has.
        await gate.grant("operator", "runtime.parked:write")
        with pytest.raises(UnknownNounError, match="'runtime.parkd' of 'runtime.parkd:read' is not a noun of 'runtime': it has consumers, log, parked"):
            await gate.grant("operator", "runtime.parkd:read")
        # A grant from before on a noun that the owner has not is stale, and can be removed.
        assert await gate.stale() == [("operator", "runtime.anything:read")]
        await gate.revoke("operator", "runtime.anything:read")
        # Another owner is still not checked, and an entity type is one of the gate's nouns as before.
        await gate.grant("operator", "elsewhere.thing:read")
        with pytest.raises(UnknownNounError, match="'Parcel' of 'Parcel:read' is not a noun here"):
            await gate.grant("operator", "Parcel:read")
        # The same names again are no error, and whoever said them second takes nothing away when it is done.
        with gate.own("runtime", ["consumers", "parked", "log"]):
            pass
        assert "runtime" in gate.owned
        # Other names for an owner that has some are an error; so is what names no noun.
        with pytest.raises(ValueError, match="'runtime' has the nouns consumers, log, parked already"):
            with gate.own("runtime", ["log"]):
                pass
        for owner, names in (("run.time", ["log"]), ("", ["log"]), ("runtime2", ["a.b"]), ("runtime2", [""])):
            with pytest.raises(ValueError, match="does not name nouns"):
                with gate.own(owner, names):
                    pass
    # Until the block is left.
    assert gate.owned == {} and await gate.stale() == []
    await gate.grant("operator", "runtime.parkd:read")


async def test_gate_9_what_a_role_holds_is_its_scopes_and_none_for_a_role_that_the_gate_has_not(gate: Gate) -> None:
    await gate.grant("Refund/support", "Order:read")
    await gate.grant("operator", "runtime.parked:read")
    assert await gate.effective_scopes("Refund/support") == Scopes(["Order:read"]) and await gate.effective_scopes("operator") == Scopes(["runtime.parked:read"])
    # A role with no grant holds nothing; and so does a role that no loaded protocol has, where `scopes` refuses.
    assert await gate.effective_scopes("Refund/customer") == Scopes() and await gate.effective_scopes("somebody") == Scopes()
    for gone in ("Refund/warehouse", "Order/buyer"):
        assert await gate.effective_scopes(gone) == Scopes()
        with pytest.raises(UnknownRoleError):
            await gate.scopes(gone)


async def test_gate_10_a_gate_in_a_directory_of_its_own(tmp_path: Path, refund: Protocol) -> None:
    where = tmp_path / "scopes"
    with Gate.create(where) as made:
        assert [file.name for file in where.iterdir() if not file.name.endswith(("-wal", "-shm"))] == [GRANTS] == ["grants.sqlite"]
        await made.load(refund)
        await made.grant("Refund/support", "runtime.parked:read")
    # Opened again it has its roles and its grants.  It has no entity types: a scope here is on a noun that is somebody's own.
    with Gate.open(where) as again:
        assert await again.roles() == ["Refund/customer", "Refund/support"] and await again.effective_scopes("Refund/support") == Scopes(["runtime.parked:read"])
        with pytest.raises(UnknownNounError):
            await again.grant("Refund/support", "Order:read")
    with pytest.raises(Exception, match="closed"):
        await again.grants()
    # A directory that has things is not made into one; one that is none is not opened.
    with pytest.raises(FileExistsError, match="is not empty"):
        Gate.create(where)
    with pytest.raises(FileNotFoundError):
        Gate.open(tmp_path / "nowhere")



def test_gate_10_the_commands_for_a_gate_in_a_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # From a shell, for a deployment with no knowledge service.
    other, document = str(tmp_path / "other"), str(Path(__file__).resolve().parents[2] / "examples" / "returns-desk" / "refund.protocol.json")
    assert main(["create", other]) == 0 and main(["load", other, document]) == 0 and capsys.readouterr().out == "Refund\n"
    assert main(["grant", other, "operator", "runtime.parked:read"]) == 0 and main(["grant", other, "operator", "runtime.log:read"]) == 0
    assert main(["grant", other, "Refund/finance", "runtime.parked:write"]) == 0
    assert main(["grants", other]) == 0 and capsys.readouterr().out == "Refund/finance runtime.parked:write\noperator runtime.log:read runtime.parked:read\n"
    assert main(["revoke", other, "operator", "runtime.log:read"]) == 0
    assert main(["grants", other]) == 0 and capsys.readouterr().out == "Refund/finance runtime.parked:write\noperator runtime.parked:read\n"
    # What is wrong is said in one line, and the code is 1.
    for arguments, said in (
        (["grant", other, "Refund/nobody", "runtime.parked:read"], "UnknownRoleError: 'nobody' is not a role of protocol 'Refund'"),
        (["grant", other, "operator", "Order:read"], "UnknownNounError: 'Order' of 'Order:read' is not a noun here"),
        (["grant", other, "operator", "parked"], "InvalidScopeError: 'parked' is not a scope"),
        (["create", other], "FileExistsError"),
        (["grants", str(tmp_path / "nowhere")], "FileNotFoundError"),
    ):
        assert main(arguments) == 1 and capsys.readouterr().err.startswith(said), arguments

