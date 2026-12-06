"""``ask-limits`` plugin: gates actor invocations via an ``Asking`` listener until role and global slots are available."""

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
    """Maximum concurrent actor invocations across all roles, or ``None`` for no global cap."""
    roles: dict[str, Annotated[int, Field(ge=1)]] = {}
    """Per-role concurrency caps keyed by ``Protocol/role`` (e.g. ``Work/worker``). Unlisted roles have no per-role cap."""


class Slots:
    """FIFO async semaphore with a dynamic ``lift()`` operation.

    Callers waiting for a slot are served strictly in arrival order.
    """

    def __init__(self, number: int) -> None:
        if number < 1:
            raise ValueError(f"a limit is 1 or more: {number}")
        self.number: int | None = number
        """Maximum concurrent slots, or ``None`` once the limit has been lifted."""
        self.taken = 0
        self._waiting: deque[asyncio.Future[None]] = deque()

    def waiting(self) -> int:
        """Return the number of callers currently queued for a slot."""
        return len(self._waiting)

    async def take(self) -> None:
        """Acquire a slot, waiting in FIFO order if none are currently free."""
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
        """Release a slot, handing it directly to the longest-waiting caller if any."""
        if len(self._waiting) > 0:
            self._waiting.popleft().set_result(None)
        else:
            self.taken -= 1

    def lift(self) -> None:
        """Remove the concurrency cap and immediately wake all waiting callers."""
        self.number = None
        while len(self._waiting) > 0:
            self.taken += 1
            self._waiting.popleft().set_result(None)


class Limits:
    """``Asking`` listener enforcing per-role and global concurrency caps.

    Acquires the role's ``Slots`` first and the global deployment ``Slots``
    second. Because an invocation waiting on its role cap does not hold a
    global slot, a saturated role cannot block other roles.

    Args:
        asks: Global concurrency limit across all roles, or ``None`` for unlimited.
        roles: Optional mapping of qualified role names (``Protocol/role``) to
            per-role concurrency limits. Unlisted roles have no per-role cap.

    Subclass hooks:
        Override ``slots()`` to customize which ``Slots`` instances an
        invocation acquires and in what order.
    """

    def __init__(self, asks: int | None = None, roles: Mapping[str, int] | None = None) -> None:
        self.all = None if asks is None else Slots(asks)
        self.roles = {role: Slots(number) for role, number in (roles or {}).items()}

    def slots(self, asking: Asking) -> list[Slots]:
        """Return the ``Slots`` to acquire for *asking*, in order (role cap first, then global cap)."""
        return [slots for slots in (self.roles.get(asking.role), self.all) if slots is not None]

    async def held(self, asking: Asking, next: Next[Asking]) -> Any:
        """Acquire all required slots around ``next()`` and release them on return or failure."""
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
        """Lift all configured caps so every waiting invocation proceeds immediately."""
        for slots in (*self.roles.values(), self.all):
            if slots is not None:
                slots.lift()


class AskLimits(Plugin[LimitsConfig]):
    """Firebox plugin that enforces ``LimitsConfig`` on runtime ``Asking`` events while mounted.

    When the plugin is unmounted, ``lift()`` releases all currently held
    invocations.

    Subclass hooks:
        Override ``limits()`` to construct a custom ``Limits`` instance.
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
        """Build the ``Limits`` listener from ``self.config``."""
        return Limits(self.config.asks, self.config.roles)
