"""The rules of every grant store, as tests (``docs/gate.md``, GRANT-1 to
GRANT-3 and GRANT-6).  A test module of one store calls each with a function that
makes an empty store."""

from __future__ import annotations

from collections.abc import Callable

from tinderbox.gate import GrantStore

Make = Callable[[], GrantStore]


def seeded(make: Make) -> GrantStore:
    store = make()
    store.grant("Refund/support", "Order:read")
    store.grant("Refund/support", "Customer:read")
    store.grant("loader", "*:write")
    return store


def grant_1_a_grant_is_a_role_and_a_scope_and_the_same_again_is_one(make: Make) -> None:
    store = seeded(make)
    assert store.scopes("Refund/support") == ["Customer:read", "Order:read"]
    assert store.scopes("loader") == ["*:write"] and store.scopes("Refund/customer") == []
    store.grant("Refund/support", "Order:read")
    assert store.scopes("Refund/support") == ["Customer:read", "Order:read"]
    # A store does not read a role or a scope: it keeps the text.
    store.grant("any text", "any other")
    assert store.scopes("any text") == ["any other"]


def grant_2_a_grant_that_is_revoked_is_gone_and_one_that_is_not_there_is_no_error(make: Make) -> None:
    store = seeded(make)
    store.revoke("Refund/support", "Order:read")
    assert store.scopes("Refund/support") == ["Customer:read"] and store.scopes("loader") == ["*:write"]
    store.revoke("Refund/support", "Order:read")
    store.revoke("nobody", "Order:read")
    assert store.scopes("Refund/support") == ["Customer:read"]


def grant_3_each_grant_is_listed_in_order(make: Make) -> None:
    assert make().grants() == []
    assert seeded(make).grants() == [("Refund/support", "Customer:read"), ("Refund/support", "Order:read"), ("loader", "*:write")]


def grant_6_the_roles_of_a_protocol_are_kept_added_to_and_forgotten(make: Make) -> None:
    store = seeded(make)
    assert store.roles() == []
    store.learn("Refund", ["support", "customer"])
    store.learn("Order", ["buyer"])
    assert store.roles() == [("Order", "buyer"), ("Refund", "customer"), ("Refund", "support")]
    # What is learned again is added to what is there.
    store.learn("Refund", ["support", "warehouse"])
    assert store.roles() == [("Order", "buyer"), ("Refund", "customer"), ("Refund", "support"), ("Refund", "warehouse")]
    store.forget("Refund")
    store.forget("Nothing")
    # The roles are gone; the grants are not the store's to judge, and stay.
    assert store.roles() == [("Order", "buyer")] and store.scopes("Refund/support") == ["Customer:read", "Order:read"]
