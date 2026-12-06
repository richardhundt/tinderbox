"""``concurrency-limits`` plugin: gates actor invocations via a ``Dispatching`` listener until role and global slots are available."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

from firebox import Context, Next, Plugin, PluginConfig
from tinderbox.runtime import Dispatching, Runtime


class LimitsConfig(PluginConfig):
    max_concurrent: int | None = Field(default=None, ge=1)
    """Maximum concurrent actor invocations across all roles, or ``None`` for no global cap."""
    roles: dict[str, Annotated[int, Field(ge=1)]] = {}
    """Per-role concurrency caps keyed by ``Protocol/role`` (e.g. ``Work/worker``). Unlisted roles have no per-role cap."""


class Slots:
    """FIFO async semaphore with a dynamic ``close()`` operation.

    Callers waiting for a slot are served strictly in arrival order.
    """

    def __init__(self, limit: int) -> None:
        if limit < 1:
            raise ValueError(f"a limit is 1 or more: {limit}")
        self.limit: int | None = limit
        """Maximum concurrent slots, or ``None`` once the limit has been closed."""
        self.in_use = 0
        self._waiting: deque[asyncio.Future[None]] = deque()

    def waiting(self) -> int:
        """Return the number of callers currently queued for a slot."""
        return len(self._waiting)

    async def acquire(self) -> None:
        """Acquire a slot, waiting in FIFO order if none are currently free."""
        if self.limit is None or (self.in_use < self.limit and len(self._waiting) == 0):
            self.in_use += 1
            return
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                # Hand the granted slot to the next waiter if cancellation raced with release.
                self.release()
            else:
                self._waiting.remove(waiter)
            raise

    def release(self) -> None:
        """Release a slot, handing it directly to the longest-waiting caller if any."""
        if len(self._waiting) > 0:
            self._waiting.popleft().set_result(None)
        else:
            self.in_use -= 1

    def close(self) -> None:
        """Remove the concurrency cap and immediately wake all waiting callers."""
        self.limit = None
        while len(self._waiting) > 0:
            self.in_use += 1
            self._waiting.popleft().set_result(None)


class Limits:
    """``Dispatching`` listener enforcing per-role and global concurrency caps.

    Acquires the role's ``Slots`` first and the global deployment ``Slots``
    second. Because an invocation waiting on its role cap does not hold a
    global slot, a saturated role cannot block other roles.

    Args:
        max_concurrent: Global concurrency limit across all roles, or ``None`` for unlimited.
        roles: Optional mapping of qualified role names (``Protocol/role``) to
            per-role concurrency limits. Unlisted roles have no per-role cap.

    Subclass hooks:
        Override ``slots()`` to customize which ``Slots`` instances an
        invocation acquires and in what order.
    """

    def __init__(self, max_concurrent: int | None = None, roles: Mapping[str, int] | None = None) -> None:
        self.global_slots = None if max_concurrent is None else Slots(max_concurrent)
        self.roles = {role: Slots(limit) for role, limit in (roles or {}).items()}

    def slots(self, dispatching: Dispatching) -> list[Slots]:
        """Return the ``Slots`` to acquire for *dispatching*, in order (role cap first, then global cap)."""
        return [slots for slots in (self.roles.get(dispatching.role), self.global_slots) if slots is not None]

    async def wrap(self, dispatching: Dispatching, next: Next[Dispatching]) -> Any:
        """Acquire all required slots around ``next()`` and release them on return or failure."""
        acquired: list[Slots] = []
        try:
            for slots in self.slots(dispatching):
                await slots.acquire()
                acquired.append(slots)
            return await next()
        finally:
            for slots in reversed(acquired):
                slots.release()

    def close(self) -> None:
        """Close all configured caps so every waiting invocation proceeds immediately."""
        for slots in (*self.roles.values(), self.global_slots):
            if slots is not None:
                slots.close()


class ConcurrencyLimits(Plugin[LimitsConfig]):
    """Firebox plugin that enforces ``LimitsConfig`` on runtime ``Dispatching`` events while mounted.

    When the plugin is unmounted, ``close()`` releases all currently held
    invocations.

    Subclass hooks:
        Override ``limits()`` to construct a custom ``Limits`` instance.
    """

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        for role in self.config.roles:
            runtime.role(role)  # Validate that each configured role exists in the runtime.
        limits = self.limits()
        ctx.on(Dispatching, limits.wrap)
        ctx.defer(limits.close)

    def limits(self) -> Limits:
        """Build the ``Limits`` listener from ``self.config``."""
        return Limits(self.config.max_concurrent, self.config.roles)
