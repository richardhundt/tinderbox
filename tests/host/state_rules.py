"""The rules of ``docs/host.md`` that every state store keeps, as tests.

A test class for one kind of store inherits ``StateRules`` and gives two
fixtures: ``state``, a new store, and ``again``, a function that gives the
store as a host that starts again finds it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tinderbox.host import Mark, Row, StateStore

P, Q = "sha256:p", "sha256:q"


def row(role: str, name: str, *, protocol: str = P, open: bool = False, parked_at: int | None = None, **cells: Any) -> Row:  # noqa: A002  # the row's own word
    """A row of *role* in the enactment *name*.  A store does not read a
    record: any JSON object does."""
    record: Any = {"seed": {}, "entry": {"id": name}, "cells": cells}
    parked: Any = None if parked_at is None else {"protocol": protocol, "role": role, "keys": {"id": name}, "cause": None, "error": "E", "why": "w", "reason": "permanent", "attempts": 1}
    return Row(protocol, role, name.encode(), record, open, parked, parked_at)


def mark(offset: int, delivered: int | None = None) -> Mark:
    return Mark(offset, None if offset == 0 else f"digest-{offset}", '[["sha256:p","a"]]', offset if delivered is None else delivered)


class StateRules:
    def test_state_1_a_row_is_what_was_last_written_for_its_key(self, state: StateStore) -> None:
        assert state.get(P, "a", b"one") is None
        first = row("a", "one", x=1, text="Größe 44", nothing=None, deep=[{"n": 1.5}])
        state.write([first, row("a", "two"), row("b", "one", y=2)], mark(3))
        assert state.get(P, "a", b"one") == first and state.get(P, "a", b"one") is not first
        # The key is the protocol, the role and the enactment: each of the three tells rows apart.
        assert state.get(P, "b", b"one") == row("b", "one", y=2) and state.get(Q, "a", b"one") is None and state.get(P, "a", b"three") is None
        # A row that is written again takes the place of the one before, whole.
        later = row("a", "one", open=True, parked_at=7, x=1, z=3)
        state.write([later], mark(8))
        assert state.get(P, "a", b"one") == later and state.get(P, "a", b"two") == row("a", "two")
        state.write([row("a", "one", z=3)], mark(9))
        found = state.get(P, "a", b"one")
        assert found is not None and found.parked is None and found.parked_at is None and not found.open

    def test_state_2_the_rows_of_a_role_are_in_the_order_in_which_they_began_and_the_open_and_the_parked_are_read_alone(self, state: StateStore) -> None:
        state.write([row("a", "c", open=True), row("b", "c", open=True), row("a", "a"), row("a", "b", open=True, parked_at=9)], mark(4))
        state.write([row("a", "d", open=True, parked_at=5), row("a", "c", protocol=Q, open=True)], mark(6))
        # In the order in which the enactments began here, which is not the order of their names.
        assert [one.enactment for one in state.rows(P, "a")] == [b"c", b"a", b"b", b"d"]
        assert [one.enactment for one in state.open_rows(P, "a")] == [b"c", b"b", b"d"]
        assert [one.enactment for one in state.rows(P, "b")] == [b"c"] and [one.protocol for one in state.rows(Q, "a")] == [Q]
        assert state.rows(P, "nobody") == [] and state.open_rows(Q, "b") == []
        # A row that is written again keeps its place, and is among the open ones as it then is.
        state.write([row("a", "c"), row("a", "a", open=True)], mark(8))
        assert [one.enactment for one in state.rows(P, "a")] == [b"c", b"a", b"b", b"d"]
        assert [one.enactment for one in state.open_rows(P, "a")] == [b"a", b"b", b"d"]
        # The parked turns of every role, in the order in which they were parked.
        assert [(one.enactment, one.parked_at) for one in state.parked()] == [(b"d", 5), (b"b", 9)]
        state.write([row("a", "d", open=True), row("b", "c", open=True, parked_at=7)], mark(9))
        assert [(one.role, one.enactment) for one in state.parked()] == [("b", b"c"), ("a", b"b")]
        assert all(one.parked is not None and one.parked["role"] == one.role for one in state.parked())

    def test_state_3_a_write_puts_its_rows_and_its_mark_together(self, state: StateStore) -> None:
        state.write([row("a", "one", x=1)], mark(2))
        assert state.mark() == mark(2)
        # A mark alone: the rows stay.  Each member of the mark is kept.
        state.write([], Mark(5, "another digest", '[["sha256:q","b"]]', 3))
        assert state.mark() == Mark(5, "another digest", '[["sha256:q","b"]]', 3) and state.get(P, "a", b"one") == row("a", "one", x=1)
        # Many rows in one write.
        many = [row("a", f"n{number}", open=number % 2 == 0, count=number) for number in range(300)]
        state.write(many, mark(400))
        assert len(state.rows(P, "a")) == 301 and len(state.open_rows(P, "a")) == 150 and state.mark() == mark(400)

    def test_state_4_a_new_store_has_no_mark_and_a_store_is_found_again_as_it_was_written(self, state: StateStore, again: Callable[[], StateStore]) -> None:
        assert state.mark() is None and state.rows(P, "a") == [] and state.parked() == []
        state.write([row("a", "one", open=True, parked_at=1, x=1), row("a", "two")], mark(2, delivered=1))
        found = again()
        assert found.mark() == mark(2, delivered=1)
        assert found.rows(P, "a") == [row("a", "one", open=True, parked_at=1, x=1), row("a", "two")]
        assert [one.enactment for one in found.open_rows(P, "a")] == [b"one"] and [one.enactment for one in found.parked()] == [b"one"]

    def test_state_5_protocols_and_has_rows_are_persisted_with_writes(self, state: StateStore, again: Callable[[], StateStore]) -> None:
        assert state.protocols() == {} and not state.has_rows(P) and not state.has_rows(Q)
        body = {"name": "Work", "roles": [{"name": "a", "type": "Agent"}]}
        state.write([row("a", "one", open=True)], mark(1), protocols=[(P, body)])
        assert state.protocols() == {P: body} and state.has_rows(P) and not state.has_rows(Q)
        # Returned dict is a copy; mutating it does not affect stored state.
        state.protocols()[P]["name"] = "Mutated"
        assert state.protocols() == {P: body}
        found = again()
        assert found.protocols() == {P: body} and found.has_rows(P) and not found.has_rows(Q)
