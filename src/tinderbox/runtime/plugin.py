"""The runtime as plugins: the log, the state, the protocols, and an actor
for a role.

    - id: log
      name: sqlite-log
      config: {file: desk.sqlite}
    - id: state
      name: sqlite-state
      config: {file: desk.state}
    - id: runtime
      name: runtime
      config:
        protocols: [refund.protocol.json]
    - id: carrier
      name: function
      config: {role: Refund/carrier, function: desk:carrier}
    - id: support
      name: agent
      config:
        role: Refund/support
        model: {url: http://127.0.0.1:9000/v1, name: the-model}

``LogFile`` provides the log, and ``StateFile`` provides the state, where
the host keeps the record of each role in each enactment.
``StateInMemory`` keeps those records in the process instead.
``ProtocolRuntime`` makes the host on the log and the state, provides
``Runtime`` and ``Toolsets``, and runs the dispatcher as its task.  An
actor plugin assigns one role its actor: ``FunctionRole``, ``AgentRole``
and ``DecisionRole`` are actor plugins, each a subclass of ``RoleActor``,
which is also the base class for another kind of actor.
``TrajectoryFile`` keeps what the agents did in each turn, beside the
log.

An actor is made when every plugin is mounted (``Context.ready``), so an
agent has the tools that each plugin offered to its role, whatever the
order of the entries.  The dispatcher begins after that, with the actors
that are there.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar, cast

from flint.model.protocol import Protocol
from pydantic_ai.models import Model
from pydantic_ai.models.decision import DecisionModel, DecisionModelSettings
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.system_one import SystemOneProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, DecisionActor, Prompts
from tinderbox.host import Actor, MemoryState, RetryPolicy, SqliteState, StateStore
from firebox import BadEntry, Context, Plugin, PluginConfig, member
from tinderbox.log import Log, SqliteLog
from tinderbox.runtime.runtime import Runtime, protocol_of
from tinderbox.runtime.signals import AgentEvent, AskEnded, FiresEvents
from tinderbox.runtime.toolsets import Toolsets
from tinderbox.runtime.trajectory import Recorder
from tinderbox.trajectory import SqliteTrajectories, Trajectories

logger = logging.getLogger(__name__)


# -- the log -----------------------------------------------------------------------


class LogFileConfig(PluginConfig):
    file: Path
    """The SQLite file of the log.  The plugin creates the file when it
    does not exist.  A relative path is resolved against the directory of
    the deployment file."""


class LogFile(Plugin[LogFileConfig]):
    """Provides the log of the deployment: one SQLite file."""

    provides = (Log,)

    async def mount(self, ctx: Context) -> None:
        path = ctx.root / self.config.file
        if path.exists():
            log = SqliteLog.open(path)
        else:
            log = SqliteLog.create(path)
            logger.info("made the log %s", path)
        ctx.provide(Log, await ctx.enter(log))


# -- the state ---------------------------------------------------------------------


class StateFileConfig(PluginConfig):
    file: Path
    """The SQLite file of the state.  The plugin creates the file when it
    does not exist, and the host then builds the file's rows from the
    log.  A relative path is resolved against the directory of the
    deployment file."""


class StateFile(Plugin[StateFileConfig]):
    """Provides the host's state, the record of each role in each
    enactment, in one SQLite file.  A host on this state reads from its log
    only the entries that the log has got since the state was written.

    The file can be deleted while the deployment does not run.  The next
    start then rebuilds it from the log, which takes longer the longer the
    log is.  When the runtime is mounted, the host raises
    ``StateDoesNotFit`` for a file that is not the state of this log and
    these protocols."""

    provides = (StateStore,)

    async def mount(self, ctx: Context) -> None:
        path = ctx.root / self.config.file
        if path.exists():
            state = SqliteState.open(path)
        else:
            state = SqliteState.create(path)
            logger.info("made the state %s: its rows are made from the log", path)
        ctx.provide(StateStore, await ctx.enter(state))


class StateInMemory(Plugin):
    """Provides a state that is kept in the process.  The host reads its
    log from the start each time it starts, and holds every record in
    memory."""

    provides = (StateStore,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(StateStore, await ctx.enter(MemoryState()))


# -- the runtime -------------------------------------------------------------------


class RetryConfig(PluginConfig):
    """How a failed turn is asked again: the numeric settings of
    ``RetryPolicy``."""

    attempts: int = 5
    delay: float = 1.0
    factor: float = 2.0
    longest: float = 60.0


class RuntimeConfig(PluginConfig):
    protocols: list[Path]
    """The protocol documents, each a JSON file with a verdict that shows
    the protocol safe."""
    retry: RetryConfig = RetryConfig()


class ProtocolRuntime(Plugin[RuntimeConfig]):
    """Provides the runtime of the protocols, and runs it as the plugin's
    task.

    A subclass can override two steps: ``runtime`` makes the runtime,
    which may be a subclass of ``Runtime``, and ``policy`` makes its retry
    policy.
    """

    needs = (Log, StateStore)
    provides = (Runtime, Toolsets)

    async def mount(self, ctx: Context) -> None:
        runtime = self.runtime(ctx.get(Log), ctx.get(StateStore), [protocol_of(ctx.root / path) for path in self.config.protocols])
        # The runtime fires its events among the kernel's, so that a plugin listens to them.
        runtime.events = ctx.events
        ctx.provide(Runtime, runtime)
        ctx.provide(Toolsets, Toolsets(runtime))
        ctx.spawn(runtime.run, stop=runtime.stop)

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        """The runtime of *protocols* on *log*, with its records in *state*."""
        return Runtime(log, protocols, state=state, policy=self.policy())

    def policy(self) -> RetryPolicy:
        """The retry policy: which errors of an actor make a failed turn,
        and how such a turn is asked again."""
        return RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, **self.config.retry.model_dump())


# -- an actor for a role -----------------------------------------------------------


class RoleConfig(PluginConfig):
    role: str
    """The role that the actor acts as, named with its protocol:
    ``Refund/support``."""


class RoleActor[C: RoleConfig = RoleConfig](Plugin[C]):
    """Assigns one role its actor.  A kind of actor is a subclass that
    overrides one step, ``actor``.

    The plugin assigns the actor to its role when the plugin is mounted,
    and withdraws the actor when the plugin is unmounted, also while the
    runtime runs.  A role that the runtime does not have, and a second
    actor for a role, fail the mount.

    An error of the actor that the retry policy does not name is a fault
    of this plugin and of no other plugin.  The runtime withdraws the
    actor and keeps running, and the plugin's task ends with the error, so
    the kernel marks this plugin as failed.  The turn is asked when the
    role has an actor again.
    """

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        protocol, role = runtime.role(self.config.role)
        faulted: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        def fault(error: Exception) -> None:
            if not faulted.done():
                faulted.set_exception(error)

        async def watch() -> None:
            # Ends with the actor's error, which fails this plugin.
            await faulted

        await ctx.enter(runtime.assign(self.config.role, self.actor(ctx, protocol, role), fault=fault))
        ctx.spawn(watch)

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        """Make the actor of *role* of *protocol*."""
        raise NotImplementedError(f"{type(self).__name__} makes no actor")


class FunctionConfig(RoleConfig):
    function: str
    """The function that acts as the role, as ``module:name``.  It takes a
    turn and returns a transaction or ``None``, and it may be a coroutine
    function."""


class FunctionRole(RoleActor[FunctionConfig]):
    """The deployment's own function acts as the role."""

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        function = member(self.config.function)
        if not callable(function):
            raise BadEntry(f"'{self.config.function}', the actor of '{self.config.role}', is not a function")
        return function


class ModelConfig(PluginConfig):
    """A model at an endpoint."""

    name: str
    """The name of the model at the endpoint."""
    url: str | None = None
    """The endpoint's base URL, without ``/chat/completions`` or
    ``/systemone``.  When it is not set, the provider's own endpoint is
    used, from the environment."""
    key_env: str | None = None
    """The environment variable that holds a key for the endpoint.  The
    key itself is not in any file."""

    def key(self) -> str | None:
        """The key, when ``key_env`` names a variable.  A variable that is
        named and not set raises ``BadEntry``.  The key is not printed
        anywhere."""
        if self.key_env is None:
            return None
        if self.key_env not in os.environ:
            raise BadEntry(f"the variable {self.key_env} of the environment, which is to have the key of the model '{self.name}', is not set")
        return os.environ[self.key_env]


class ModelRoleConfig(RoleConfig):
    """The settings that every actor driven by a model has."""

    model: ModelConfig
    brief: str = ""
    """The deployment's own words to the model about its role."""
    instructions: dict[str, str] = {}
    """Instructions by name: a message's instruction under the message's
    name, and a value's instruction under ``Message.value`` or under the
    value's name."""
    prompts: Path | None = None
    """A folder of prompt templates that replace Tinderbox's own."""
    settings: dict[str, Any] = {}
    """The settings sent with each request, as Pydantic AI's model
    settings: ``temperature``, ``timeout``."""


class AgentConfig(ModelRoleConfig):
    limits: UsageLimits = UsageLimits(request_limit=8)
    """The limits on the work of one turn, as Pydantic AI's
    ``UsageLimits``: ``request_limit``, ``tool_calls_limit``."""
    attempts: int = 3
    """How many answers the model can give to the decision."""


class AgentRole(RoleActor[AgentConfig]):
    """A language model acts as the role, in the agent harness.  The
    agent's tools are the ones that are offered to its role when a turn
    begins.

    A subclass can override two steps, ``model`` and ``prompts``, and can
    set ``kind``, the class of the actor.
    """

    needs = (Runtime, Toolsets)
    kind: ClassVar[type[AgentActor]] = AgentActor

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        config = self.config
        toolsets = ctx.get(Toolsets)
        return self.kind(
            protocol,
            self.model(),
            brief=config.brief,
            instructions=config.instructions,
            prompts=self.prompts(ctx.root),
            toolsets=lambda: toolsets.of(config.role),
            limits=config.limits,
            attempts=config.attempts,
            settings=cast(ModelSettings, dict(config.settings)) if config.settings else None,
            observe=ctx.get(Runtime).observed,
            capabilities=[FiresEvents(ctx.events)],
        )

    def model(self) -> Model | str:
        """The model: at an endpoint that speaks OpenAI's chat
        completions API, or, when no endpoint is set, the model that
        Pydantic AI knows by the name ``provider:model``."""
        config = self.config.model
        if config.url is None:
            return config.name
        return OpenAIChatModel(config.name, provider=OpenAIProvider(base_url=config.url, api_key=config.key()))

    def prompts(self, root: Path) -> Prompts:
        """The texts that the model is shown."""
        return Prompts(directory=root / self.config.prompts if self.config.prompts is not None else None)


class DecisionConfig(ModelRoleConfig):
    ontology: Path | None = None
    """A JSON file whose ``enumerations`` describe the values that the
    model chooses among."""
    threshold: float | None = None
    """The probability, from 0 to 1, that a pick must have."""


class DecisionRole(RoleActor[DecisionConfig]):
    """A decision model acts as the role: it chooses the message, and it
    chooses each value from an enumeration.

    A subclass can override two steps, ``model`` and ``prompts``, and can
    set ``kind``, the class of the actor.
    """

    kind: ClassVar[type[DecisionActor]] = DecisionActor

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        config = self.config
        ontology = json.loads((ctx.root / config.ontology).read_text(encoding="utf-8")) if config.ontology is not None else None
        return self.kind(
            protocol,
            self.model(),
            role,
            brief=config.brief,
            instructions=config.instructions,
            prompts=self.prompts(ctx.root),
            ontology=ontology,
            threshold=config.threshold,
            settings=cast(DecisionModelSettings, dict(config.settings)) if config.settings else None,
        )

    def model(self) -> DecisionModel:
        """The model: at an endpoint that speaks ``/v1/systemone``."""
        config = self.config.model
        return SystemOneModel(config.name, provider=SystemOneProvider(base_url=config.url, api_key=config.key()))

    def prompts(self, root: Path) -> Prompts:
        """The texts that the model is shown."""
        return Prompts(directory=root / self.config.prompts if self.config.prompts is not None else None)


# -- what the agents did -----------------------------------------------------------


class RetentionConfig(PluginConfig):
    """How long a run is kept after it ended."""

    days: float | None = None
    """The number of days.  When it is not set, a run is kept for ever
    and nothing is removed."""


class TrajectoryConfig(PluginConfig):
    file: Path
    """The SQLite file of the trajectories.  The plugin creates the file
    when it does not exist.  A relative path is resolved against the
    directory of the deployment file."""
    roles: list[str] | None = None
    """The roles whose turns are kept, each named with its protocol:
    ``Refund/support``.  When it is not set, the turns of every role that
    an agent acts as are kept."""
    longest: int | None = None
    """The largest number of characters of a tool's result that is kept.
    When it is not set, the whole result is kept."""
    retention: RetentionConfig = RetentionConfig()


class TrajectoryFile(Plugin[TrajectoryConfig]):
    """Keeps what the agents of the runtime did in each turn, in one
    SQLite file beside the log.  The log does not need this file and
    cannot rebuild it (decision 0002).  The plugin provides the
    ``Recorder``.

    When the plugin is mounted, it ends as cut off each run that a
    process left open when it stopped.  The file can be deleted while the
    deployment does not run.

    A subclass can override two steps: ``store`` opens the file, and
    ``recorder`` makes the object that keeps the events and reads them.
    """

    needs = (Runtime,)
    provides = (Recorder,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        store = self.store(ctx.root / self.config.file)
        ctx.defer(store.close)
        recorder = self.recorder(runtime, store)
        left = store.cut()
        if left > 0:
            logger.warning("%s runs were open when the deployment last stopped: each is ended as cut off", left)
        recorder.prune()
        ctx.provide(Recorder, recorder)
        ctx.on(AgentEvent, recorder.heard)
        ctx.on(AskEnded, recorder.ended)

    def store(self, path: Path) -> Trajectories:
        """Open the trajectories in the file at *path*, and create the
        file when it does not exist."""
        if path.exists():
            return SqliteTrajectories.open(path)
        logger.info("made the trajectories %s", path)
        return SqliteTrajectories.create(path)

    def recorder(self, runtime: Runtime, store: Trajectories) -> Recorder:
        """Make the ``Recorder`` that keeps the events of this
        deployment's agents, and reads them."""
        days = self.config.retention.days
        return Recorder(runtime, store, roles=self.config.roles, longest=self.config.longest, keep=None if days is None else timedelta(days=days))
