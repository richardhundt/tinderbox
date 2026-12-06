"""Tools for an agent: the knowledge service, read through the scopes of
the role whose turn it is.

    service = KnowledgeService.open("kb")
    support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])

This package is a surface, like the HTTP surface: a way into the
knowledge service for an agent in the same process.  It does not decide
anything.  The gate and the service decide what a role may read, and a
tool only asks them.

Each tool only reads.  An agent changes the world by the one message that its
turn sends, and by nothing else; so there is no tool here that writes.

As a plugin, ``knowledge-tools`` offers the tools to the roles that its
entry names, and the agent of such a role is made with them
(``tinderbox.runtime``).

The package imports the service, the actors' turn, and Pydantic AI, whose
toolset it subclasses.  Its plugin also imports the runtime and the
kernel.  No other package imports it.  ``docs/tools.md`` has the rules,
the choices and the limits.
"""

from tinderbox.tools.knowledge import DESCRIPTIONS, KnowledgeTools
from tinderbox.tools.plugin import KnowledgeToolsConfig, KnowledgeToolsFor

__all__ = ["DESCRIPTIONS", "KnowledgeTools", "KnowledgeToolsConfig", "KnowledgeToolsFor"]
