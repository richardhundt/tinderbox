"""The runtime: the protocols of a deployment, running.

    runtime = Runtime(log, [refund])
    with runtime.fill("Refund/support", support):
        await runtime.run()                       # asks as the log says, until ``stop``

This is a service.  It puts three pieces together, the log, the host and
the fillers, and changes none of them: the host is made on the log, each
role is given its filler, and the dispatcher asks them.  It keeps no store
of its own and knows no HTTP.

As plugins (``tinderbox.yml``):

    sqlite-log     provides the log
    sqlite-state   provides the state: the record of each role in each enactment, in a file
    memory-state   the same, kept in the process
    runtime        the host and the dispatcher; provides ``Runtime`` and ``Toolsets``
    function       a function of the deployment's own fills a role
    agent          a language model fills a role, with the tools offered to it
    decision       a decision model fills a role
    trajectory     keeps what the agents did in each turn, beside the log; provides ``Recorder``

``Runtime.attach`` names a consumer of the log, such as the bridge, and an
operator then sees how far it has come (``Operating.consumers``).

``Feed`` gives the entries of the log as they come to many readers at once,
each from its own offset; ``Runtime.watching`` says which entries a reader
sees.

The runtime fires events (``tinderbox.kernel.Events``): ``TurnParked``,
``AgentEvent``, ``AskEnded``, and three waterfalls: ``Asking`` around each
ask of a filler, ``ModelRequesting`` around each request of an agent to
its model, and ``ToolCalling`` around each tool that an agent calls.  Under the kernel a plugin listens with ``ctx.on``.  The
``Recorder`` listens to what the agents do and keeps it by turn, as events
of AG-UI, and many readers follow it (``docs/trajectory.md``).

``Toolsets`` is where tools are offered to roles.  An agent is made with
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
    RoleFiller,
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
from tinderbox.runtime.runtime import BUDGET, IDLE, NoSuchProtocol, NotShownSafe, Running, Runtime, SameName, TwoFillers, UnknownRole, document_of, protocol_of
from tinderbox.runtime.toolsets import Toolsets

__all__ = [
    "Acting", "AgentConfig", "AgentRole", "Aside", "BUDGET", "CONSUMERS", "Consumer", "Consuming", "DecisionConfig", "DecisionRole", "Feed", "FunctionConfig", "FunctionRole", "IDLE", "LOG", "LogFile", "LogFileConfig", "MayNotAct",
    "ModelConfig", "NOUNS", "NoSuchProtocol", "NotShownSafe", "OWNER", "Operating", "PARKED", "ParkedTurn", "Place", "ProtocolRuntime", "Retried", "RetryConfig", "RoleConfig", "RoleFiller", "Running", "Runtime", "RuntimeConfig", "SameName", "SetAside", "StateFile", "StateFileConfig", "StateInMemory",
    "AgentEvent", "AskEnded", "Asking", "FiresEvents", "ModelRequesting", "Recorder", "ToolCalling", "TurnParked", "RetentionConfig", "TrajectoryConfig", "TrajectoryFile",
    "Toolsets", "TwoConsumers", "TwoFillers", "UnknownConsumer", "UnknownRole", "document_of", "protocol_of",
]
