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
)
from tinderbox.runtime.acting import Acting, MayNotAct, NotAnOperator, Operating, ParkedTurn
from tinderbox.runtime.runtime import IDLE, Running, Runtime, SameName, TwoFillers, UnknownRole, protocol_of
from tinderbox.runtime.toolsets import Toolsets

__all__ = [
    "Acting", "AgentConfig", "AgentRole", "DecisionConfig", "DecisionRole", "FunctionConfig", "FunctionRole", "IDLE", "LogFile", "LogFileConfig", "MayNotAct",
    "ModelConfig", "NotAnOperator", "Operating", "ParkedTurn", "ProtocolRuntime", "RetryConfig", "RoleConfig", "RoleFiller", "Running", "Runtime", "RuntimeConfig", "SameName", "StateFile", "StateFileConfig", "StateInMemory",
    "Toolsets", "TwoFillers", "UnknownRole", "protocol_of",
]
