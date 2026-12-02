"""Scopes (``docs/gate.md``, SCOPE-1 to SCOPE-3)."""

from __future__ import annotations

import pytest

from tinderbox.gate import NotAScope, Scope, Scopes


def test_scope_1_a_scope_is_a_noun_and_a_verb() -> None:
    assert Scope.parse("Order:read") == Scope("Order", "read") and str(Scope("Order", "write")) == "Order:write"
    assert str(Scope.parse("*:read")) == "*:read" and str(Scope.parse("Order:*")) == "Order:*"
    for text, said in (
        ("Order", "a scope is noun:verb"),
        ("Order:delete", "'delete' is not a verb of a scope"),
        ("Order:read:more", "'read:more' is not a verb"),
        (":read", "'' is not the noun"),
        (" Order:read", "is not the noun"),
        ("Order:", "'' is not a verb"),
    ):
        with pytest.raises(NotAScope, match=said):
            Scope.parse(text)
    with pytest.raises(NotAScope):
        Scopes(["Order:read", "Customer"])


def test_scope_2_what_no_scope_allows_is_not_allowed_and_to_write_is_not_to_read() -> None:
    assert not Scopes().allows("read", "Order")
    scopes = Scopes(["Order:read", "Ticket:write"])
    assert scopes.allows("read", "Order") and not scopes.allows("write", "Order")
    assert scopes.allows("write", "Ticket") and not scopes.allows("read", "Ticket")
    assert not scopes.allows("read", "Customer")
    # A noun is compared as it is written.
    assert not scopes.allows("read", "order")
    with pytest.raises(ValueError, match="'delete' is not a verb"):
        scopes.allows("delete", "Order")


def test_scope_3_a_star_is_every_noun_or_both_verbs() -> None:
    reader = Scopes(["*:read"])
    assert reader.allows("read", "Order") and reader.allows("read", "Anything") and not reader.allows("write", "Order")
    owner = Scopes(["Order:*"])
    assert owner.allows("read", "Order") and owner.allows("write", "Order") and not owner.allows("read", "Customer")
    assert Scopes(["*:*"]).allows("write", "Customer")


def test_scopes_are_a_set() -> None:
    scopes = Scopes(["Ticket:write", "Order:read", Scope("Order", "read")])
    assert [str(one) for one in scopes] == ["Order:read", "Ticket:write"] and len(scopes) == 2
    assert "Order:read" in scopes and Scope("Ticket", "write") in scopes and "Order:write" not in scopes
    assert scopes == Scopes(["Order:read", "Ticket:write"]) and scopes != Scopes(["Order:read"])
    assert repr(scopes) == "Scopes(['Order:read', 'Ticket:write'])"
