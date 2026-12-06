"""The plugin ``ask-limits``: an ask waits in a listener of ``Asking``
until its role and the deployment each have a slot for it."""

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
    When it is not set, there is no such limit."""
    roles: dict[str, Annotated[int, Field(ge=1)]] = {}
    """How many actors work at the same time for one role, keyed by the
    role qualified with its protocol's name: ``Work/worker``.  A role that
    is not named does not have a limit of its own."""


class Slots:
    """A number of slots.  A caller that takes a slot when none is free
    waits, and the waiting callers get a slot in the order in which they
    came."""

    def __init__(self, number: int) -> None:
        if number < 1:
            raise ValueError(f"a limit is 1 or more: {number}")
        self.number: int | None = number
        """How many slots there are; ``None`` when the limit is lifted."""
        self.taken = 0
        self._waiting: deque[asyncio.Future[None]] = deque()

    def waiting(self) -> int:
        """How many callers are waiting for a slot."""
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
        """Give a slot back.  When callers are waiting, the one that waited
        longest gets the slot."""
        if len(self._waiting) > 0:
            self._waiting.popleft().set_result(None)
        else:
            self.taken -= 1

    def lift(self) -> None:
        """Remove the limit: every caller that waits gets a slot and goes
        on."""
        self.number = None
        while len(self._waiting) > 0:
            self.taken += 1
            self._waiting.popleft().set_result(None)


class Limits:
    """Holds an ask until its role has a slot, and then until the
    deployment has one.  ``held`` is the listener of ``Asking``.  An ask
    that waits for its role's slot does not hold any other slot, so a role
    at its limit does not hold up an ask of another role.

    *asks* is how many actors work at the same time for all roles
    together.  *roles* is how many work for one role, keyed by the role
    qualified with its protocol's name.  A role that is not named does not
    have a limit of its own.

    A subclass can override ``slots``, which returns the slots that an ask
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
        """Wrap an ask: take each slot, call ``next`` to go on to the
        actor, and give the slots back when the actor has answered or
        failed."""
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
        """Remove every limit, so that each ask that is held goes on."""
        for slots in (*self.roles.values(), self.all):
            if slots is not None:
                slots.lift()


class AskLimits(Plugin[LimitsConfig]):
    """Applies the limits in its settings to each ask of the runtime while
    the plugin is mounted.  When the plugin is unmounted, each ask that it
    holds goes on.

    A subclass can override ``limits``, which makes the object that holds
    the asks.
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
        """The ``Limits`` that hold the asks, made from the settings."""
        return Limits(self.config.asks, self.config.roles)
