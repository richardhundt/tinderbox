"""Protocol runtime service for executing a deployment's protocols.

    runtime = Runtime(log, [refund])
    with runtime.assign("Refund/support", support):
        await runtime.run()  # dispatches due turns from the log until stop()

This package sits at the service layer. It composes three underlying components—the
log, the host, and the actors—without modifying any of them. It mounts the host
on the log, binds roles to actors, and drives actor dispatch. It owns no
private store and has no HTTP dependency.

Plugins (configured in `tinderbox.yml`):
    - `sqlite-log`: provides the durable log.
    - `sqlite-state`: persists per-role enactment records in a SQLite file.
    - `memory-state`: holds per-role enactment records in memory.
    - `runtime`: constructs the host and dispatcher; provides `Runtime` and `Toolsets`.
    - `function`: binds a Python callable to act as a role.
    - `agent`: binds an LLM agent (with tools offered to the role) to act as a role.
    - `decision`: binds a decision model to act as a role.
    - `trajectory`: records per-turn agent activity alongside the log; provides `Recorder`.

`Runtime.run` runs each actor dispatch in its own task, allowing concurrent
invocations across enactments and roles. `Runtime` imposes no concurrency cap;
`Runtime.active_dispatches` lists active dispatches, and the `concurrency-limits` plugin
(`tinderbox.limits`) throttles dispatches until a slot is free.

`Runtime.attach` registers named log consumers (such as the bridge) so operators
can inspect consumer progress via `OperatorClient.consumers`.

`Feed` fans out appended log entries to multiple concurrent readers, each from
its own offset. `Runtime.watching` determines which entries a reader may see.

The runtime emits `firebox.Events`: notifications (`TurnParked`, `AgentEvent`,
`DispatchFinished`) and three waterfalls (`Dispatching` around each actor dispatch,
`ModelRequesting` around each LLM request, and `ToolCalling` around each agent
tool execution). Under the kernel, plugins subscribe via `ctx.on`. `Recorder`
persists agent activity per turn as AG-UI events and supports multiple
concurrent followers (`docs/trajectory.md`).

Plugins offer tools to roles through `Toolsets`. Each agent is constructed with
the toolsets offered to its role; `tinderbox.tools` registers knowledge tools
this way.

CLI commands for stopped deployments:

    python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
    python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state

See `docs/runtime.md` for runtime rules, design choices, and limits.
"""

from tinderbox.runtime.plugin import (
    AgentConfig,
    AgentLimits,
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
from tinderbox.runtime.acting import CONSUMERS, LOG, NOUNS, OWNER, PARKED, MultiRoleWatcher, OperatorClient, ParkedTurn, RoleClient, UnauthorizedRoleError
from tinderbox.runtime.consuming import (
    Consumer,
    ConsumerPosition,
    ConsumerStatus,
    DuplicateConsumerError,
    RetryResult,
    SetAsideEntry,
    SetAsideRecord,
    UnknownConsumerError,
)
from tinderbox.runtime.feed import Feed
from tinderbox.runtime.signals import (
    AgentEvent,
    DispatchFinished,
    Dispatching,
    ModelRequesting,
    RuntimeEventsCapability,
    ToolCalling,
    TurnParked,
)
from tinderbox.runtime.trajectory import Recorder
from tinderbox.runtime.runtime import (
    BUDGET,
    IDLE,
    ActiveDispatch,
    AlreadyRunningError,
    DuplicateActorError,
    DuplicateProtocolError,
    ProtocolNotFoundError,
    Runtime,
    UnknownRoleError,
    UnsafeProtocolError,
    compile_protocol,
    load_protocol,
)
from tinderbox.actors import (
    Compactor,
    MemoryMode,
    MemoryStore,
    PeerDirectoryCapability,
    RoleCard,
    RoleDirectory,
)
from tinderbox.runtime.toolsets import Toolsets

__all__ = [
    "ActiveDispatch", "AgentConfig", "AgentEvent", "AgentLimits", "AgentRole", "AlreadyRunningError", "BUDGET", "CONSUMERS",
    "Compactor", "Consumer", "ConsumerPosition", "ConsumerStatus", "DecisionConfig", "DecisionRole", "DispatchFinished",
    "Dispatching", "DuplicateActorError", "DuplicateConsumerError", "DuplicateProtocolError", "Feed",
    "FunctionConfig", "FunctionRole", "IDLE", "LOG", "LogFile", "LogFileConfig", "MemoryMode", "MemoryStore",
    "ModelConfig", "ModelRequesting", "MultiRoleWatcher", "NOUNS", "OWNER", "OperatorClient", "PARKED", "ParkedTurn",
    "PeerDirectoryCapability", "ProtocolNotFoundError", "ProtocolRuntime", "Recorder", "RetentionConfig", "RetryConfig",
    "RetryResult", "RoleActor", "RoleCard", "RoleClient", "RoleConfig", "RoleDirectory", "Runtime", "RuntimeConfig",
    "RuntimeEventsCapability", "SetAsideEntry", "SetAsideRecord", "StateFile", "StateFileConfig", "StateInMemory",
    "ToolCalling", "Toolsets", "TrajectoryConfig", "TrajectoryFile", "TurnParked", "UnauthorizedRoleError",
    "UnknownConsumerError", "UnknownRoleError", "UnsafeProtocolError", "compile_protocol", "load_protocol",
]
