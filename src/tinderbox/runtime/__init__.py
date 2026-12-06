"""The runtime, which runs the protocols of a deployment.

    runtime = Runtime(log, [refund])
    with runtime.assign("Refund/support", support):
        await runtime.run()                       # asks as the log says, until ``stop``

This package is a service.  It combines three pieces, the log, the host
and the actors, and does not change any of them.  The runtime makes the
host on the log, assigns each role its actor, and the dispatcher asks the
actors.  The runtime does not keep a store of its own and does not know
HTTP.

As plugins (``tinderbox.yml``):

    sqlite-log     provides the log
    sqlite-state   provides the state: the record of each role in each enactment, in a file
    memory-state   provides the state, kept in the process
    runtime        the host and the dispatcher; provides ``Runtime`` and ``Toolsets``
    function       the deployment's own function acts as a role
    agent          a language model acts as a role, with the tools that are offered to the role
    decision       a decision model acts as a role
    trajectory     keeps what the agents did in each turn, beside the log; provides ``Recorder``

``Runtime.run`` runs each ask in a task of its own, so the asks of two
enactments are open at the same time.  The runtime does not limit how
many asks are open.  ``Runtime.open`` lists the open asks, and the plugin
``ask-limits`` (``tinderbox.limits``) holds an ask until a slot is free.

``Runtime.attach`` registers a consumer of the log, such as the bridge,
under a name.  An operator then sees how far that consumer has come
(``Operating.consumers``).

``Feed`` passes the entries of the log, as they are added, to many
readers at once, each reader from its own offset.  ``Runtime.watching``
decides which entries a reader sees.

The runtime fires events (``firebox.Events``): ``TurnParked``,
``AgentEvent``, ``AskEnded``, and three waterfalls: ``Asking`` around each
ask of an actor, ``ModelRequesting`` around each request of an agent to
its model, and ``ToolCalling`` around each tool that an agent calls.
Under the kernel a plugin listens with ``ctx.on``.  The ``Recorder``
listens to what the agents do and keeps it by turn, as AG-UI events, and
many readers can follow the ``Recorder`` (``docs/trajectory.md``).

Plugins offer tools to roles through ``Toolsets``.  An agent is made with
what was offered to its role; ``tinderbox.tools`` offers the knowledge
tools that way.

From a shell, for a deployment that does not run:

    python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
    python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state

``docs/runtime.md`` has the rules, the choices and the limits.
"""

from tinderbox.runtime.plugin import (
    AgentConfig,
    AgentRole,
    DecisionConfig,
    DecisionRole,
    FunctionConfig,
    FunctionRole,
    LogFile,
    LogFileConfig,
    ModelConfig,
    ProtocolRuntime,
    RetryConfig,
    RoleConfig,
    RoleActor,
    RuntimeConfig,
    StateFile,
    StateFileConfig,
    StateInMemory,
    RetentionConfig,
    TrajectoryConfig,
    TrajectoryFile,
)
from tinderbox.runtime.acting import CONSUMERS, LOG, NOUNS, OWNER, PARKED, Acting, MayNotAct, Operating, ParkedTurn
from tinderbox.runtime.consuming import Aside, Consumer, Consuming, Place, Retried, SetAside, TwoConsumers, UnknownConsumer
from tinderbox.runtime.feed import Feed
from tinderbox.runtime.signals import AgentEvent, AskEnded, Asking, FiresEvents, ModelRequesting, ToolCalling, TurnParked
from tinderbox.runtime.trajectory import Recorder
from tinderbox.runtime.runtime import BUDGET, IDLE, NoSuchProtocol, NotShownSafe, Open, Running, Runtime, SameName, TwoActors, UnknownRole, document_of, protocol_of
from tinderbox.runtime.toolsets import Toolsets

__all__ = [
    "Acting", "AgentConfig", "AgentRole", "Aside", "BUDGET", "CONSUMERS", "Consumer", "Consuming", "DecisionConfig", "DecisionRole", "Feed", "FunctionConfig", "FunctionRole", "IDLE", "LOG", "LogFile", "LogFileConfig", "MayNotAct",
    "ModelConfig", "NOUNS", "NoSuchProtocol", "NotShownSafe", "OWNER", "Open", "Operating", "PARKED", "ParkedTurn", "Place", "ProtocolRuntime", "Retried", "RetryConfig", "RoleConfig", "RoleActor", "Running", "Runtime", "RuntimeConfig", "SameName", "SetAside", "StateFile", "StateFileConfig", "StateInMemory",
    "AgentEvent", "AskEnded", "Asking", "FiresEvents", "ModelRequesting", "Recorder", "ToolCalling", "TurnParked", "RetentionConfig", "TrajectoryConfig", "TrajectoryFile",
    "Toolsets", "TwoConsumers", "TwoActors", "UnknownConsumer", "UnknownRole", "document_of", "protocol_of",
]
