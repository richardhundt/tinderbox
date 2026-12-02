"""Fillers that are functions, asked in turn: ``hop`` and ``run``.

A **filler** fills one role of one protocol.  It is a function from the
message templates of one enactment to a transaction, or to ``None`` for no
move.  It is flint-lang's mapper: it is handed templates, which have what
its role has seen, and never a record.

A filler is asked about the enactments that its role has a record of.  It
does not begin one: who begins an enactment hands the opening transaction
to ``Host.submit``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Any

from flint.engine.types import ACCEPTED, Template
from flint.model.protocol import Protocol

from tinderbox.host.host import Host, Submitted

Filler = Callable[[list[Template]], Any]
"""The message templates of one enactment, in; a transaction, or ``None``,
out.  What it returns is the engine's to judge."""

Registration = tuple[Protocol, str, Filler]
"""A filler as it is given: the protocol, the role, the function."""


def hop(host: Host, fillers: Sequence[Registration]) -> Submitted | None:
    """One step: the fillers are asked in order, each for each enactment of
    its role in which it can send, and the first transaction that one
    returns is submitted.  What ``submit`` gave, or ``None`` when no filler
    moves."""
    for protocol, role, filler in fillers:
        for templates in host.enabled(protocol.content_hash, role):
            transaction = filler(templates)
            if transaction is not None:
                return host.submit(role, transaction)
    return None


def run(host: Host, fillers: Sequence[Registration], *, limit: int) -> Iterator[Submitted]:
    """``hop`` after ``hop``: what each gave.  It ends when no filler moves,
    and after the first outcome that is not ``accepted`` (the same filler
    would be asked the same again).  Still moving after *limit* steps is a
    ``RuntimeError``."""
    for _ in range(limit):
        result = hop(host, fillers)
        if result is None:
            return
        yield result
        if result["outcome"]["outcome"] != ACCEPTED:
            return
    if any(_moves(host, protocol, role, filler) for protocol, role, filler in fillers):
        raise RuntimeError(f"the fillers have not stopped after {limit} steps")


def _moves(host: Host, protocol: Protocol, role: str, filler: Filler) -> bool:
    """Whether *filler* returns a transaction for one of its enactments."""
    return any(filler(templates) is not None for templates in host.enabled(protocol.content_hash, role))
