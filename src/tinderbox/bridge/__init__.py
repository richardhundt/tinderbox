"""The bridge: it writes the facts of the messages in a log to a
knowledge base.

    bridge = Bridge(log, knowledge, [refund], Facts.of({"Refund": {"RequestReturn": [...]}}))
    await bridge.run()

The bridge follows the host's log.  For each message that was sent, it
writes the facts that the deployment names for that message.  The
bridge's position in the log is a mark in the knowledge base, which the
bridge writes in the same step as the facts.  The bridge sets aside an
entry that it cannot apply, and tries that entry again later.

The plugin ``bridge`` writes through the gate of the knowledge service, as
a role of its own.

This package is a surface, as the tools are.  It connects the runtime's
log to the knowledge service, and it does not decide anything itself.  The
deployment says which facts a message makes, and the knowledge service
decides whether they are written.  The package imports the two services,
the kernel, and the data forms of the pieces.  No other package imports
it.  ``docs/bridge.md`` has the
rules, the choices and the limits.
"""

from tinderbox.bridge.bridge import IDLE, MARK, NOT_APPLIED, Bridge, MarkDoesNotFit, Position, SetAside, digest
from tinderbox.bridge.facts import BadFacts, EntityFact, Fact, Facts, LinkFact
from tinderbox.bridge.plugin import BridgeConfig, BridgePlugin, GatedBridge

__all__ = [
    "BadFacts", "Bridge", "BridgeConfig", "BridgePlugin", "EntityFact", "Fact", "Facts", "GatedBridge", "IDLE", "LinkFact", "MARK", "MarkDoesNotFit", "NOT_APPLIED", "Position",
    "SetAside", "digest",
]
