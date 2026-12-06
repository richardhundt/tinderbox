"""Read-only knowledge base tools for LLM-backed agents.

Provides a Pydantic AI toolset that queries ``KnowledgeService`` through the
current turn's role scopes::

    service = KnowledgeService.open("kb")
    support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])

Each tool is strictly read-only: agents mutate state solely by sending
protocol messages. Authorization is delegated entirely to the gate and
``KnowledgeService``.

When mounted as the ``knowledge-tools`` plugin, the toolset is automatically
attached to the configured roles in ``tinderbox.runtime``.

Layer boundary:
    Surface package (analogous to the HTTP surface) for in-process agents.
    Imports ``tinderbox.service``, ``tinderbox.actors`` (``TurnContext``),
    and Pydantic AI; its plugin also imports ``tinderbox.runtime`` and the
    Firebox kernel. No other package imports it.

See ``docs/tools.md`` for rules, design choices, and limits.
"""

from tinderbox.tools.knowledge import DESCRIPTIONS, KnowledgeTools
from tinderbox.tools.plugin import KnowledgeToolsConfig, KnowledgeToolsPlugin

__all__ = ["DESCRIPTIONS", "KnowledgeTools", "KnowledgeToolsConfig", "KnowledgeToolsPlugin"]
