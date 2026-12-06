"""Host-log-to-knowledge-base bridge.

Projects facts from sent protocol messages in a host log into a knowledge base:

    bridge = Bridge(log, knowledge, [refund], Facts.from_mapping({"Refund": {"RequestReturn": [...]}}))
    await bridge.run()

The bridge tails the host log and writes the deployment-declared facts for each
sent message. It persists its log position as a mark in the knowledge base within
the same transaction as the facts, keeping cursor and data consistent. Entries
that fail to apply are set aside and retried later.

The ``bridge`` plugin writes through the knowledge service gate under its own
configured role.

Architecture:
    Surface package (alongside tools). Connects the runtime log to the knowledge
    service without making policy decisions itself: the deployment declares which
    facts a message produces, and the knowledge service enforces schema and access
    control. Imports the two services, the kernel, and component data models; no other
    package imports it.

See ``docs/bridge.md`` for rules, design decisions, and limits.
"""

from tinderbox.bridge.bridge import IDLE, MARK, NOT_APPLIED, Bridge, MarkMismatchError, Position, SetAside, digest
from tinderbox.bridge.facts import EntityFact, Fact, Facts, InvalidFactsError, LinkFact
from tinderbox.bridge.plugin import BridgeConfig, BridgePlugin, GatedBridge

__all__ = [
    "Bridge", "BridgeConfig", "BridgePlugin", "EntityFact", "Fact", "Facts", "GatedBridge", "IDLE", "InvalidFactsError", "LinkFact", "MARK", "MarkMismatchError", "NOT_APPLIED", "Position",
    "SetAside", "digest",
]
