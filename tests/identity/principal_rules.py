"""The rules of every principal store, as tests (``docs/identity.md``,
PRINCIPAL-1 and PRINCIPAL-2).  A test module of one store calls each with
a function that makes an empty store."""

from __future__ import annotations

from collections.abc import Callable

from tinderbox.identity import PrincipalStore

Make = Callable[[], PrincipalStore]


def seeded(make: Make) -> PrincipalStore:
    store = make()
    store.put("desk-agent", "hash-1")
    store.put("loader", "hash-2")
    store.bind("desk-agent", "Refund/support")
    store.bind("desk-agent", "Order/seller")
    return store


def principal_1_a_principal_is_a_name_and_the_hash_of_its_key(make: Make) -> None:
    store = seeded(make)
    assert store.principals() == ["desk-agent", "loader"]
    assert store.key("desk-agent") == "hash-1" and store.key("nobody") is None
    # The same name again has another hash, and is one principal with the roles it had.
    store.put("desk-agent", "hash-3")
    assert store.key("desk-agent") == "hash-3" and store.principals() == ["desk-agent", "loader"]
    assert store.roles("desk-agent") == ["Order/seller", "Refund/support"]
    # A principal that is removed takes its roles with it.
    store.remove("desk-agent")
    store.remove("nobody")
    assert store.principals() == ["loader"] and store.key("desk-agent") is None and store.roles("desk-agent") == []


def principal_2_a_principal_is_bound_to_roles(make: Make) -> None:
    store = seeded(make)
    assert store.roles("desk-agent") == ["Order/seller", "Refund/support"] and store.roles("loader") == []
    store.bind("desk-agent", "Refund/support")
    assert store.roles("desk-agent") == ["Order/seller", "Refund/support"]
    store.unbind("desk-agent", "Order/seller")
    store.unbind("desk-agent", "Order/seller")
    store.unbind("nobody", "Order/seller")
    assert store.roles("desk-agent") == ["Refund/support"]
    # A store does not read a role: it keeps the text.
    store.bind("loader", "any text")
    assert store.roles("loader") == ["any text"]
