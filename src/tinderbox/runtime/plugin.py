"""The runtime as plugins: the log, the state, the protocols, and a filler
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

``LogFile`` provides the log, and ``StateFile`` the state: where the host
keeps the record of each role in each enactment (``StateInMemory`` keeps
them in the process).  ``ProtocolRuntime`` makes the host on both,
provides ``Runtime`` and ``Toolsets``, and runs the dispatcher as its
task.  A filler is a plugin that gives one role its filler:
``FunctionRole``, ``AgentRole`` and ``DecisionRole``, each a
``RoleFiller``, which is the base for another kind.  ``TrajectoryFile``
keeps what the agents did in each turn, beside the log.

A filler is made when every plugin is mounted (``Context.ready``), so an
agent has the tools that each plugin offered to its role, whatever the
order of the entries.  The dispatcher begins after that, with the fillers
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

from tinderbox.fillers import PERMANENT, TRANSIENT, AgentFiller, DecisionFiller, Prompts
from tinderbox.host import Filler, MemoryState, RetryPolicy, SqliteState, StateStore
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
    """The SQLite file of the log.  It is made when it is not there.  A
    path that does not start at the root is taken from the directory of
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
    """The SQLite file of the state.  It is made when it is not there, and
    the host then makes its rows from the log.  A path that does not start
    at the root is taken from the directory of the deployment file."""


class StateFile(Plugin[StateFileConfig]):
    """Provides the state of the host: the record of each role in each
    enactment, in one SQLite file.  A host on it reads from its log what
    the log has got since the state was written.

    The file can be deleted while the deployment does not run: the next
    start makes it again from the log, which takes as long as the log is
    long.  A file that is not the state of this log and these protocols is
    refused when the runtime is mounted."""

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
    """Provides a state that is kept in the process: the host reads its
    log from the start each time, and holds every record in memory."""

    provides = (StateStore,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(StateStore, await ctx.enter(MemoryState()))


# -- the runtime -------------------------------------------------------------------


class RetryConfig(PluginConfig):
    """How a turn that failed is asked again: the numbers of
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
    """Provides the runtime of the protocols, and runs it.

    A subclass can change a step: ``runtime`` makes the runtime, which may
    be a subclass of ``Runtime``, and ``policy`` its retry policy.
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
        """Which errors of a filler are a failed turn, and how such a turn
        is asked again."""
        return RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, **self.config.retry.model_dump())


# -- a filler for a role -----------------------------------------------------------


class RoleConfig(PluginConfig):
    role: str
    """The role that is filled, by the name of its protocol:
    ``Refund/support``."""


class RoleFiller[C: RoleConfig = RoleConfig](Plugin[C]):
    """Gives one role its filler.  A kind of filler is a subclass with one
    step, ``filler``.

    The filler is given to the runtime when the plugin is mounted and
    taken away when it is unmounted, also while the runtime runs.  A role
    that the runtime does not have, and a second filler for a role, fail
    the mount.

    An error of the filler that the retry policy does not name is a fault
    of this plugin, and of no other: the runtime withdraws the filler and
    runs on, and the plugin's task ends with the error, so the kernel
    marks this plugin as failed.  The turn is asked when the role has a
    filler again.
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
            # Ends with the filler's error, which fails this plugin.
            await faulted

        await ctx.enter(runtime.fill(self.config.role, self.filler(ctx, protocol, role), fault=fault))
        ctx.spawn(watch)

    def filler(self, ctx: Context, protocol: Protocol, role: str) -> Filler:
        """The filler of *role* of *protocol*."""
        raise NotImplementedError(f"{type(self).__name__} makes no filler")


class FunctionConfig(RoleConfig):
    function: str
    """The function that fills the role, as ``module:name``: a turn in, a
    transaction or ``None`` out.  It may be a coroutine function."""


class FunctionRole(RoleFiller[FunctionConfig]):
    """A function of the deployment's own fills the role."""

    def filler(self, ctx: Context, protocol: Protocol, role: str) -> Filler:
        function = member(self.config.function)
        if not callable(function):
            raise BadEntry(f"'{self.config.function}', the filler of '{self.config.role}', is not a function")
        return function


class ModelConfig(PluginConfig):
    """A model at an endpoint."""

    name: str
    """The name of the model at the endpoint."""
    url: str | None = None
    """The endpoint, up to and without ``/chat/completions`` or
    ``/systemone``.  With none, it is the provider's own, from the
    environment."""
    key_env: str | None = None
    """The variable of the environment that has a key for the endpoint.
    The key itself is in no file."""

    def key(self) -> str | None:
        """The key, when a variable is named.  One that is named and not
        set is an error; the key is printed nowhere."""
        if self.key_env is None:
            return None
        if self.key_env not in os.environ:
            raise BadEntry(f"the variable {self.key_env} of the environment, which is to have the key of the model '{self.name}', is not set")
        return os.environ[self.key_env]


class ModelRoleConfig(RoleConfig):
    """What the fillers that a model drives share."""

    model: ModelConfig
    brief: str = ""
    """The deployment's own words to the model about its role."""
    instructions: dict[str, str] = {}
    """The instruction of a message under its name, and of a value under
    ``Message.value`` or its name."""
    prompts: Path | None = None
    """A folder of templates that replace Tinderbox's."""
    settings: dict[str, Any] = {}
    """What goes with each request, as the settings of Pydantic AI's model
    take it: ``temperature``, ``timeout``."""


class AgentConfig(ModelRoleConfig):
    limits: UsageLimits = UsageLimits(request_limit=8)
    """What bounds the work of one turn, as Pydantic AI's ``UsageLimits``:
    ``request_limit``, ``tool_calls_limit``."""
    attempts: int = 3
    """How often the model can answer the decision."""


class AgentRole(RoleFiller[AgentConfig]):
    """A language model fills the role: the agent harness.  Its tools are
    the ones that are offered to its role when a turn begins.

    A subclass can change a step: ``model`` and ``prompts``, and ``kind``
    is the class of the filler.
    """

    needs = (Runtime, Toolsets)
    kind: ClassVar[type[AgentFiller]] = AgentFiller

    def filler(self, ctx: Context, protocol: Protocol, role: str) -> Filler:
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
        completions; or, with no endpoint, the one that Pydantic AI knows
        by the name ``provider:model``."""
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
    """The probability that a pick must have, from 0 to 1."""


class DecisionRole(RoleFiller[DecisionConfig]):
    """A decision model fills the role: it chooses the message and each
    value among enumerations.

    A subclass can change a step: ``model`` and ``prompts``, and ``kind``
    is the class of the filler.
    """

    kind: ClassVar[type[DecisionFiller]] = DecisionFiller

    def filler(self, ctx: Context, protocol: Protocol, role: str) -> Filler:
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
    """With none, for ever: nothing is removed."""


class TrajectoryConfig(PluginConfig):
    file: Path
    """The SQLite file of the trajectories.  It is made when it is not
    there.  A path that does not start at the root is taken from the
    directory of the deployment file."""
    roles: list[str] | None = None
    """The roles whose turns are kept, each by the name of its protocol:
    ``Refund/support``.  With none, every role that an agent fills."""
    longest: int | None = None
    """The most characters that are kept of what a tool gave.  With none,
    all of it."""
    retention: RetentionConfig = RetentionConfig()


class TrajectoryFile(Plugin[TrajectoryConfig]):
    """Keeps what the agents of the runtime did in each turn: one SQLite
    file beside the log, which the log does not need and cannot make
    again (decision 0002).  It provides the ``Recorder``.

    A run that a process left open when it stopped is ended as cut off
    when the plugin is mounted.  The file can be deleted while the
    deployment does not run.

    A subclass can change a step: ``store`` opens the file, and
    ``recorder`` makes what keeps and reads.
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
        """The trajectories in the file at *path*, which is made when it
        is not there."""
        if path.exists():
            return SqliteTrajectories.open(path)
        logger.info("made the trajectories %s", path)
        return SqliteTrajectories.create(path)

    def recorder(self, runtime: Runtime, store: Trajectories) -> Recorder:
        """What keeps the events of this deployment's agents, and reads
        them."""
        days = self.config.retention.days
        return Recorder(runtime, store, roles=self.config.roles, longest=self.config.longest, keep=None if days is None else timedelta(days=days))
