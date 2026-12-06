"""The tools that are offered to the roles that agents act as.

    with toolsets.offer(["Refund/support"], KnowledgeTools(service)):
        toolsets.of("Refund/support")          # [the knowledge tools]

Any component that has tools offers them to roles, and the agent of a
role is made with what was offered to it.  So an agent does not name any
tools, and a component that brings tools does not know any agent.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from pydantic_ai.toolsets import AbstractToolset

from tinderbox.actors import TurnContext
from tinderbox.runtime.runtime import Runtime


class Toolsets:
    """Pydantic AI toolsets, each offered to some roles of a runtime."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self._offered: dict[str, list[AbstractToolset[TurnContext]]] = {}

    @contextmanager
    def offer(self, roles: Iterable[str], toolset: AbstractToolset[TurnContext]) -> Iterator[None]:
        """Offer *toolset* to each of *roles*, until the block is left.  A
        role that the runtime does not have raises ``UnknownRole``, and
        then the toolset is not offered to any role."""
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
        """The toolsets that are offered to *role* now, in the order of
        the offers."""
        self.runtime.role(role)
        return list(self._offered.get(role, []))
