"""Registry of Pydantic AI toolsets offered to agent-backed roles.

    with toolsets.offer(["Refund/support"], KnowledgeTools(service)):
        toolsets.of("Refund/support")  # [KnowledgeTools(...)]

Tool providers register toolsets against protocol-qualified role names, and each
agent retrieves the toolsets offered to its role—decoupling agents from tool
providers.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from pydantic_ai.toolsets import AbstractToolset

from tinderbox.actors import TurnContext
from tinderbox.runtime.runtime import Runtime


class Toolsets:
    """Registry mapping runtime roles to offered Pydantic AI toolsets."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self._offered: dict[str, list[AbstractToolset[TurnContext]]] = {}

    @contextmanager
    def offer(self, roles: Iterable[str], toolset: AbstractToolset[TurnContext]) -> Iterator[None]:
        """Offer `toolset` to each role in `roles` for the duration of the context manager.

        Validates every role before mutating state.

        Raises:
            UnknownRoleError: If any role in `roles` is unknown to the runtime (no
                role receives `toolset`).
        """
        names = list(dict.fromkeys(roles))
        for name in names:
            self.runtime.role(name)
        for name in names:
            self._offered.setdefault(name, []).append(toolset)
        try:
            yield
        finally:
            for name in names:
                self._offered[name].remove(toolset)

    def of(self, role: str) -> list[AbstractToolset[TurnContext]]:
        """Return the toolsets currently offered to `role`, in offer order.

        Raises:
            UnknownRoleError: If `role` is unknown to the runtime.
        """
        self.runtime.role(role)
        return list(self._offered.get(role, []))
