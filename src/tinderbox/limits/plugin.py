"""The plugin ``ask-limits``: an ask waits in a listener of ``Asking``
until its role, and the deployment, has a slot for it."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

from firebox import Context, Next, Plugin, PluginConfig
from tinderbox.runtime import Asking, Runtime


class LimitsConfig(PluginConfig):
    asks: int | None = Field(default=None, ge=1)
    """How many actors work at the same time, for all roles together.
    With none, there is no such limit."""
    roles: dict[str, Annotated[int, Field(ge=1)]] = {}
    """How many actors work at the same time for one role, by the name of
    its protocol: ``Work/worker``.  A role that is not named has no limit
    of its own."""


class Slots:
    """A number of slots.  Whoever takes one when none is free waits, and
    those who wait get a slot in the order in which they came."""

    def __init__(self, number: int) -> None:
        if number < 1:
            raise ValueError(f"a limit is 1 or more: {number}")
        self.number: int | None = number
        """How many slots there are; ``None`` when the limit is lifted."""
        self.taken = 0
        self._waiting: deque[asyncio.Future[None]] = deque()

    def waiting(self) -> int:
        """How many wait for a slot."""
        return len(self._waiting)

    async def take(self) -> None:
        """Take a slot, and wait for one when none is free."""
        if self.number is None or (self.taken < self.number and len(self._waiting) == 0):
            self.taken += 1
            return
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                # The slot was handed over just as the wait was cancelled: it goes to the next.
                self.give()
            else:
                self._waiting.remove(waiter)
            raise

    def give(self) -> None:
        """Give a slot back: the one who waited longest has it now."""
        if len(self._waiting) > 0:
            self._waiting.popleft().set_result(None)
        else:
            self.taken -= 1

    def lift(self) -> None:
        """Have no limit any more: everyone who waits goes on."""
        self.number = None
        while len(self._waiting) > 0:
            self.taken += 1
            self._waiting.popleft().set_result(None)


class Limits:
    """Holds an ask until its role has a slot, and then until the
    deployment has one: a listener of ``Asking`` (``held``).  An ask that
    waits for its role's slot holds no other, so a role at its limit does
    not hold an ask of another role.

    *asks* is how many actors work at the same time for all roles
    together, and *roles* how many for one role by the name of its
    protocol; a role that is not named has no limit of its own.

    A subclass can change a step: ``slots`` says which slots an ask
    takes, in order.
    """

    def __init__(self, asks: int | None = None, roles: Mapping[str, int] | None = None) -> None:
        self.all = None if asks is None else Slots(asks)
        self.roles = {role: Slots(number) for role, number in (roles or {}).items()}

    def slots(self, asking: Asking) -> list[Slots]:
        """The slots that the ask of *asking* takes, in this order: its
        role's, and then the deployment's."""
        return [slots for slots in (self.roles.get(asking.role), self.all) if slots is not None]

    async def held(self, asking: Asking, next: Next[Asking]) -> Any:
        """Around an ask: take each slot, go on to the actor, and give the
        slots back when the actor has answered or failed."""
        taken: list[Slots] = []
        try:
            for slots in self.slots(asking):
                await slots.take()
                taken.append(slots)
            return await next()
        finally:
            for slots in reversed(taken):
                slots.give()

    def lift(self) -> None:
        """Have no limit any more: each ask that is held goes on."""
        for slots in (*self.roles.values(), self.all):
            if slots is not None:
                slots.lift()


class AskLimits(Plugin[LimitsConfig]):
    """Puts the limits of its settings around each ask of the runtime,
    for as long as it is mounted.  When it is unmounted, an ask that it
    holds goes on.

    A subclass can change a step: ``limits`` makes what holds the asks.
    """

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        for role in self.config.roles:
            runtime.role(role)  # a role that the runtime does not have is refused
        limits = self.limits()
        ctx.on(Asking, limits.held)
        ctx.defer(limits.lift)

    def limits(self) -> Limits:
        """What holds the asks, by the settings."""
        return Limits(self.config.asks, self.config.roles)
