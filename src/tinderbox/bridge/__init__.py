"""The bridge: the facts of the messages of a log, written to a knowledge
base.

    bridge = Bridge(log, knowledge, [refund], Facts.of({"Refund": {"RequestReturn": [...]}}))
    await bridge.run()

It follows the host's log, and for each message that was sent it writes
the facts that the deployment says the message makes.  How far it has
come is a mark in the knowledge base, kept in the same step as the facts.
An entry that cannot be applied is set aside and tried again later.

As a plugin, ``bridge`` writes through the gate of the knowledge service,
as a role of its own.

This is a surface, as the tools are: it is where the runtime's log and
the knowledge service meet, and it decides nothing.  Which facts a
message makes is the deployment's to say, and whether they are written is
the knowledge service's.  It imports the two services, the kernel, and of
the pieces their data.  Nothing imports it.  ``docs/bridge.md`` has the
rules, the choices and the limits.
"""

from tinderbox.bridge.bridge import IDLE, MARK, NOT_APPLIED, Bridge, MarkDoesNotFit, Position, SetAside, digest
from tinderbox.bridge.facts import BadFacts, EntityFact, Fact, Facts, LinkFact
from tinderbox.bridge.plugin import BridgeConfig, BridgePlugin, GatedBridge

__all__ = [
    "BadFacts", "Bridge", "BridgeConfig", "BridgePlugin", "EntityFact", "Fact", "Facts", "GatedBridge", "IDLE", "LinkFact", "MARK", "MarkDoesNotFit", "NOT_APPLIED", "Position",
    "SetAside", "digest",
]
