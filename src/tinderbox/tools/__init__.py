"""Tools for an agent: the knowledge service, read through the scopes of
the role whose turn it is.

    service = KnowledgeService.open("kb")
    support = AgentFiller(refund, model, toolsets=[KnowledgeTools(service)])

This is a surface, as the HTTP one is: a way in to the knowledge service,
for an agent in the same process.  It decides nothing.  What a role may
read is the gate's and the service's to say, and a tool only asks.

Each tool reads.  An agent changes the world by the one message that its
turn sends, and by nothing else; so there is no tool here that writes.

As a plugin, ``knowledge-tools`` offers them to the roles that its entry
names; the agent of such a role is made with them (``tinderbox.runtime``).

It imports the service, the fillers' turn, and Pydantic AI, whose toolset
it is; its plugin imports the runtime and the kernel.  Nothing imports it.  ``docs/tools.md`` has the rules, the choices
and the limits.
"""

from tinderbox.tools.knowledge import DESCRIPTIONS, KnowledgeTools
from tinderbox.tools.plugin import KnowledgeToolsConfig, KnowledgeToolsFor

__all__ = ["DESCRIPTIONS", "KnowledgeTools", "KnowledgeToolsConfig", "KnowledgeToolsFor"]
