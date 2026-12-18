"""Firebox plugins for the runtime layer: log, state, protocols, actors, and trajectories.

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

`LogFile` provides the durable log, `StateFile` persists per-role enactment
records on disk, and `StateInMemory` holds them in memory. `ProtocolRuntime`
mounts the host on the log and state store, provides `Runtime` and `Toolsets`,
and spawns the dispatcher task. Actor plugins (`FunctionRole`, `AgentRole`,
`DecisionRole`) subclass `RoleActor` to bind a single role to an actor; custom
actor plugins can subclass `RoleActor` as well. `TrajectoryFile` records
per-turn agent activity alongside the log.

Actors are initialized once all plugins are mounted (`Context.ready`), ensuring
each agent receives every toolset offered to its role regardless of config entry
order, after which the dispatcher starts with the registered actors.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

import yaml
from charter.model.protocol import Protocol
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import Model
from pydantic_ai.models.decision import DecisionModel, DecisionModelSettings
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.system_one import SystemOneProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from tinderbox.actors import (
    PERMANENT,
    TRANSIENT,
    AgentActor,
    Compactor,
    DecisionActor,
    MemoryMode,
    MemoryStore,
    PeerDirectoryCapability,
    Prompts,
    RoleCard,
    RoleDirectory,
    TurnContext,
)
from tinderbox.host import Actor, MemoryState, RetryPolicy, SqliteState, StateStore
from firebox import BadEntry, Context, Plugin, PluginConfig, member
from tinderbox.log import Log, SqliteLog
from tinderbox.runtime.runtime import Runtime, load_protocol
from tinderbox.runtime.signals import AgentEvent, DispatchFinished, RuntimeEventsCapability
from tinderbox.runtime.toolsets import Toolsets
from tinderbox.runtime.trajectory import Recorder
from tinderbox.trajectory import SqliteTrajectories, Trajectories

logger = logging.getLogger(__name__)


# -- log ---------------------------------------------------------------------------


class LogFileConfig(PluginConfig):
    file: Path
    """Path to the SQLite log file (created if absent; relative paths resolve against the deployment file's directory)."""


class LogFile(Plugin[LogFileConfig]):
    """Provides the deployment's `Log` backed by a SQLite file."""

    provides = (Log,)

    async def mount(self, ctx: Context) -> None:
        path = ctx.root / self.config.file
        if path.exists():
            log = SqliteLog.open(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            log = SqliteLog.create(path)
            logger.info("made the log %s", path)
        ctx.provide(Log, await ctx.enter(log))


# -- state -------------------------------------------------------------------------


class StateFileConfig(PluginConfig):
    file: Path
    """Path to the SQLite state file (created if absent, then populated by the host from the log; relative paths resolve against the deployment file's directory)."""


class StateFile(Plugin[StateFileConfig]):
    """Provides a SQLite-backed `StateStore` persisting per-role enactment records.

    On startup, the host replays only log entries received since the state was
    last written. The file may be deleted while the deployment is stopped; the
    next start rebuilds it by replaying the full log (taking longer as the log
    grows). Mounting the runtime raises `StateMismatchError` if the file does not
    match the configured log and protocols.
    """

    provides = (StateStore,)

    async def mount(self, ctx: Context) -> None:
        path = ctx.root / self.config.file
        if path.exists():
            state = SqliteState.open(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            state = SqliteState.create(path)
            logger.info("made the state %s: its rows are made from the log", path)
        ctx.provide(StateStore, await ctx.enter(state))


class StateInMemory(Plugin):
    """Provides an in-memory `StateStore`.

    The host replays the log from offset 0 on every startup and holds all
    enactment records in memory.
    """

    provides = (StateStore,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(StateStore, await ctx.enter(MemoryState()))


# -- runtime -----------------------------------------------------------------------


class RetryConfig(PluginConfig):
    """Numeric retry settings forwarded to `RetryPolicy` for failed turns."""

    attempts: int = 5
    delay: float = 1.0
    factor: float = 2.0
    max_delay: float = 60.0


class RuntimeConfig(PluginConfig):
    protocols: list[Path]
    """Paths to protocol JSON documents, each containing a verifier verdict proving the protocol safe."""
    retry: RetryConfig = RetryConfig()
    sessions_dir: Path | None = None
    """Optional directory for persistent ``MemoryStore`` JSON histories (relative to deployment root); defaults to in-memory when unset."""


class ProtocolRuntime(Plugin[RuntimeConfig]):
    """Provides `Runtime`, `Toolsets`, `RoleDirectory`, and `MemoryStore`, and runs `Runtime.run` as a background task.

    Subclass hooks:
        - `runtime()`: construct the `Runtime` (or a subclass).
        - `policy()`: build the `RetryPolicy`.
    """

    needs = (Log, StateStore)
    provides = (Runtime, Toolsets, RoleDirectory, MemoryStore)

    async def mount(self, ctx: Context) -> None:
        runtime = self.runtime(ctx.get(Log), ctx.get(StateStore), [load_protocol(ctx.root / path) for path in self.config.protocols])
        # Share the kernel event bus so other plugins can subscribe to runtime signals.
        runtime.events = ctx.events
        ctx.provide(Runtime, runtime)
        ctx.provide(Toolsets, Toolsets(runtime))
        ctx.provide(RoleDirectory, RoleDirectory())
        sessions_path = (ctx.root / self.config.sessions_dir) if self.config.sessions_dir is not None else None
        ctx.provide(MemoryStore, MemoryStore(sessions_path))
        ctx.spawn(runtime.run, stop=runtime.stop)

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        """Construct the `Runtime` for `protocols` on `log` backed by `state`."""
        return Runtime(log, protocols, state=state, policy=self.policy())

    def policy(self) -> RetryPolicy:
        """Build the `RetryPolicy` classifying actor errors and retry backoff."""
        return RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, **self.config.retry.model_dump())


# -- role actors -------------------------------------------------------------------


class RoleConfig(PluginConfig):
    role: str
    """Protocol-qualified role name for this actor (e.g., `Refund/support`)."""
    versions: Literal["all", "active"] = "all"
    """Which hosted versions of `role`'s protocol this actor serves: `all` (active plus draining versions, default) or `active` only."""
    protocol_hash: str | None = None
    """Optional protocol content hash pinning this actor to a single version (overrides `versions`)."""
    role_card: RoleCard | str | None = None
    """Optional peer-facing description shown to protocol peers that can message this role."""


class RoleActor[C: RoleConfig = RoleConfig](Plugin[C]):
    """Base plugin that binds a protocol role to an actor.

    By default (`versions: all`), binds an actor to every hosted version of the
    role's protocol (active plus any draining versions recovered from the log)
    so in-flight enactments continue seamlessly across upgrades. Set
    `versions: active` to serve only the currently configured version, or
    `protocol_hash` to pin an actor to one specific version.

    Assigns the actor on mount and withdraws it on unmount, including while the
    runtime is running. Mounting fails if the role is unknown or already has an
    actor for a targeted version.

    Actor errors not covered by the retry policy fault only this plugin: the
    runtime withdraws the actor and keeps running, while this plugin's watch
    task fails so the kernel marks it failed. Pending turns are dispatched once
    the role has an actor again.

    Subclass hooks:
        - `actor()`: construct and return the `Actor` for the role.
    """

    needs = (Runtime,)

    def __init_subclass__(cls, **more: Any) -> None:
        super().__init_subclass__(**more)
        merged: list[type] = []
        for base in reversed(cls.__mro__):
            for service in base.__dict__.get("needs", ()):
                if service not in merged:
                    merged.append(service)
        cls.needs = tuple(merged)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        targets = runtime.role_versions(self.config.role)
        if self.config.protocol_hash is not None:
            targets = [pair for pair in targets if pair[0].content_hash == self.config.protocol_hash]
            if not targets:
                raise BadEntry(f"there is no role '{self.config.role}' on protocol {self.config.protocol_hash}")
        elif self.config.versions == "active":
            draining = runtime.draining()
            targets = [pair for pair in targets if pair[0].content_hash not in draining]
            if not targets:
                raise BadEntry(f"role '{self.config.role}' exists only on a draining protocol version, not the active version")

        faulted: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        def fault(error: Exception) -> None:
            if not faulted.done():
                faulted.set_exception(error)

        async def watch() -> None:
            # Propagates any unhandled actor fault so the kernel marks this plugin failed.
            await faulted

        if self.config.role_card is not None:
            try:
                ctx.get(RoleDirectory).register(self.config.role, self.config.role_card)
            except LookupError:
                pass
        for protocol, role in targets:
            await ctx.enter(runtime.assign(self.config.role, self.actor(ctx, protocol, role), fault=fault, protocol=protocol.content_hash))
        ctx.spawn(watch)

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        """Construct and return the `Actor` for `role` of `protocol`."""
        raise NotImplementedError(f"{type(self).__name__} makes no actor")


class FunctionConfig(RoleConfig):
    function: str
    """Callable import path (`module:name`) acting as the role; accepts a turn, returns a transaction or `None`, and may be async."""


class FunctionRole(RoleActor[FunctionConfig]):
    """Binds a deployment-provided Python callable to act as the role."""

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        function = member(self.config.function)
        if not callable(function):
            raise BadEntry(f"'{self.config.function}', the actor of '{self.config.role}', is not a function")
        return function


class ModelConfig(PluginConfig):
    """Model endpoint configuration."""

    name: str
    """Model identifier at the endpoint."""
    url: str | None = None
    """Endpoint base URL (without `/chat/completions` or `/systemone`). If `None`, uses the provider's default endpoint from the environment."""
    key_env: str | None = None
    """Name of the environment variable holding the endpoint API key (the key itself is never stored in config files)."""
    thinking_parts: Literal["auto", "tags", "field", False] | None = None
    """How OpenAI-compatible `OpenAIChatModel` sends prior thinking parts back (`auto`, `tags`, `field`, or `false`). Omit to keep Pydantic AI's default."""
    thinking_field: str | None = None
    """JSON field name used for thinking parts on OpenAI-compatible endpoints (defaults to `reasoning_content` when `thinking_parts` is `field`)."""

    def key(self) -> str | None:
        """Return the API key from `os.environ[key_env]`, or `None` if `key_env` is unset.

        The key value is never printed or logged.

        Raises:
            BadEntry: If `key_env` is configured but not set in the environment.
        """
        if self.key_env is None:
            return None
        if self.key_env not in os.environ:
            raise BadEntry(f"the variable {self.key_env} of the environment, which is to have the key of the model '{self.name}', is not set")
        return os.environ[self.key_env]


class ModelRoleConfig(RoleConfig):
    """Shared configuration for model-driven role actors."""

    model: ModelConfig
    brief: str = ""
    """Deployment-specific description of the role shown to the model."""
    instructions: dict[str, str] = {}
    """Per-message and per-field instructions keyed by message name, `Message.value`, or value name."""
    prompts: Path | None = None
    """Directory of custom prompt templates overriding Tinderbox's defaults."""
    settings: dict[str, Any] = {}
    """Per-request Pydantic AI model settings (e.g., `temperature`, `timeout`)."""


class AgentLimits(PluginConfig):
    """Per-turn and per-request limits for an agent role.

    - ``request_limit`` / ``tool_calls_limit`` / ``input_tokens_limit`` / ``total_tokens_limit``
      bound the work stage via Pydantic AI ``UsageLimits``.
    - ``context_window`` caps prompt tokens per single request
      (mapped to ``UsageLimits.per_request_input_tokens_limit``).
    - ``max_tokens`` caps output tokens per single model request
      (forwarded as ``ModelSettings["max_tokens"]``).
    """

    request_limit: int | None = 8
    tool_calls_limit: int | None = None
    context_window: int | None = None
    max_tokens: int | None = None
    input_tokens_limit: int | None = None
    total_tokens_limit: int | None = None

    def usage_limits(self) -> UsageLimits:
        """Build the Pydantic AI ``UsageLimits`` for the work stage."""
        return UsageLimits(
            request_limit=self.request_limit,
            tool_calls_limit=self.tool_calls_limit,
            per_request_input_tokens_limit=self.context_window,
            input_tokens_limit=self.input_tokens_limit,
            total_tokens_limit=self.total_tokens_limit,
        )


class AgentConfig(ModelRoleConfig):
    limits: AgentLimits = AgentLimits()
    """Per-turn and per-request limits (`request_limit`, `tool_calls_limit`, `context_window`, `max_tokens`)."""
    attempts: int = 3
    """Maximum decision-validation attempts allowed to the model per turn."""
    capabilities: list[str] = []
    """Optional dotted import paths (`module:name`) to Pydantic AI `AbstractCapability` instances or zero-arg factories wrapping model requests and tool calls."""
    memory: MemoryMode = "goldfish"
    """Per-role memory continuity mode: `goldfish` (fresh per turn), `enactment` (restored on replies within one enactment), or `elephant` (persisted across enactments)."""
    session_field: str | None = None
    """Optional enactment binding name used to partition `elephant` memory sessions (defaults to `"default"`)."""
    max_history_messages: int | None = None
    """Optional turn-aligned sliding window cap on persisted `message_history` entries."""
    compactor: str | None = None
    """Optional dotted import path (`module:name`) to a `Compactor` callable or zero-arg factory compressing saved history."""
    message_tools: list[str] = []
    """Explicit list of Charter message names (or `"*"`) exposed as mid-work yielding tools (`send_<Message>`) during `work`."""


class AgentRole(RoleActor[AgentConfig]):
    """Binds an LLM agent harness to act as the role.

    On each turn, the agent receives the toolsets currently offered to its role
    and emits an AG-UI ``CUSTOM`` ``harness`` event stamped with a canonical
    ``harness_hash`` covering its prompts, brief, instructions, limits,
    settings, configured capabilities, memory policy, peer role cards, and
    offered toolset fingerprints.

    Subclass hooks:
        - `model()`: configure the backing LLM.
        - `prompts()`: load prompt templates.
        - `capabilities()`: resolve configured Pydantic AI capabilities.
        - `compactor()`: resolve optional history compactor callback.
        - `harness_metadata()`: build per-turn harness provenance metadata.
        - `kind`: class attribute selecting the `AgentActor` subclass.
    """

    needs = (Runtime, Toolsets, RoleDirectory, MemoryStore)
    kind: ClassVar[type[AgentActor]] = AgentActor

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        config = self.config
        toolsets = ctx.get(Toolsets)
        directory = ctx.get(RoleDirectory)
        memory_store = ctx.get(MemoryStore)
        prompts = self.prompts(ctx.root)
        effective_settings = dict(config.settings)
        if config.limits.max_tokens is not None and "max_tokens" not in effective_settings:
            effective_settings["max_tokens"] = config.limits.max_tokens
        return self.kind(
            protocol,
            self.model(),
            brief=config.brief,
            instructions=config.instructions,
            prompts=prompts,
            toolsets=lambda: toolsets.of(config.role),
            limits=config.limits.usage_limits(),
            attempts=config.attempts,
            settings=cast(ModelSettings, effective_settings) if effective_settings else None,
            observe=ctx.get(Runtime).emit_agent_event,
            capabilities=self.capabilities(ctx),
            harness=lambda: self.harness_metadata(toolsets, prompts, protocol=protocol, directory=directory),
            memory=config.memory,
            memory_store=memory_store,
            session_field=config.session_field,
            max_history_messages=config.max_history_messages,
            compactor=self.compactor(),
            message_tools=config.message_tools,
        )

    def compactor(self) -> Compactor | None:
        """Resolve `AgentConfig.compactor` import path, if configured."""
        if self.config.compactor is None:
            return None
        target = member(self.config.compactor)
        if not callable(target):
            raise BadEntry(f"'{self.config.compactor}', the compactor of '{self.config.role}', is not callable")
        return cast(Compactor, target)

    def capabilities(self, ctx: Context) -> list[AbstractCapability[TurnContext]]:
        """Return runtime capabilities plus peer directory injection and configured `AgentConfig.capabilities`."""
        resolved: list[AbstractCapability[TurnContext]] = [RuntimeEventsCapability(ctx.events)]
        try:
            directory = ctx.get(RoleDirectory)
        except LookupError:
            directory = None
        if directory is not None:
            resolved.append(PeerDirectoryCapability(directory))
        for path in self.config.capabilities:
            target = member(path)
            instance = target() if callable(target) and not isinstance(target, AbstractCapability) else target
            if not isinstance(instance, AbstractCapability):
                raise BadEntry(f"'{path}', a capability of '{self.config.role}', is not an AbstractCapability")
            resolved.append(instance)
        return resolved

    def harness_metadata(
        self,
        toolsets: Toolsets,
        prompts: Prompts,
        *,
        protocol: Protocol | None = None,
        directory: RoleDirectory | None = None,
    ) -> dict[str, Any]:
        """Compute canonical per-turn harness identity metadata including `harness_hash`."""
        config = self.config
        toolset_fps = toolsets.fingerprints(config.role)
        role_cards_fp = directory.fingerprint_for(protocol, config.role) if (protocol is not None and directory is not None) else None
        spec: dict[str, Any] = {
            "actor": f"{self.kind.__module__}:{self.kind.__qualname__}",
            "role": config.role,
            "model": config.model.name,
            "brief": config.brief,
            "instructions": dict(config.instructions),
            "prompts": prompts.fingerprint(),
            "limits": {
                "request_limit": config.limits.request_limit,
                "tool_calls_limit": config.limits.tool_calls_limit,
                "context_window": config.limits.context_window,
                "max_tokens": config.limits.max_tokens,
                "input_tokens_limit": config.limits.input_tokens_limit,
                "total_tokens_limit": config.limits.total_tokens_limit,
            },
            "attempts": config.attempts,
            "settings": dict(config.settings),
            "capabilities": list(config.capabilities),
            "toolsets": toolset_fps,
            "memory": config.memory,
            "session_field": config.session_field,
            "max_history_messages": config.max_history_messages,
            "compactor": config.compactor,
            "role_cards": role_cards_fp,
            **({"message_tools": list(config.message_tools)} if config.message_tools else {}),
        }
        canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        meta: dict[str, Any] = {
            "harness_hash": f"sha256:{hashlib.sha256(canonical).hexdigest()}",
            "role": config.role,
            "model": config.model.name,
            "prompts": spec["prompts"],
            "capabilities": spec["capabilities"],
            "toolsets": toolset_fps,
            "memory": config.memory,
        }
        if role_cards_fp is not None:
            meta["role_cards_hash"] = role_cards_fp
        return meta

    def model(self) -> Model | str:
        """Return an OpenAI-compatible `OpenAIChatModel` for `url`, or a Pydantic AI `provider:model` string if `url` is unset."""
        config = self.config.model
        if config.url is None:
            return config.name
        profile: OpenAIModelProfile | None = None
        if config.thinking_parts is not None or config.thinking_field is not None:
            profile_kwargs: dict[str, Any] = {}
            if config.thinking_parts is not None:
                profile_kwargs["openai_chat_send_back_thinking_parts"] = config.thinking_parts
            if config.thinking_field is not None:
                profile_kwargs["openai_chat_thinking_field"] = config.thinking_field
            elif config.thinking_parts == "field":
                profile_kwargs["openai_chat_thinking_field"] = "reasoning_content"
            profile = OpenAIModelProfile(**profile_kwargs)
        return OpenAIChatModel(
            config.name,
            provider=OpenAIProvider(base_url=config.url, api_key=config.key()),
            profile=profile,
        )

    def prompts(self, root: Path) -> Prompts:
        """Load prompt templates from `prompts` (relative to `root`) or return defaults."""
        return Prompts(directory=root / self.config.prompts if self.config.prompts is not None else None)


def _read_ontology(file: Path) -> Any:
    """Load an ontology mapping from a JSON or YAML file."""
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in (".yml", ".yaml"):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise ValueError(f"invalid YAML in {file}: {error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"expected a YAML mapping in {file}")
        return data
    return json.loads(text)


class DecisionConfig(ModelRoleConfig):
    ontology: Path | None = None
    """Path to a JSON or YAML file whose `enumerations` define the discrete values the model selects among."""
    threshold: float | None = None
    """Minimum probability in `[0, 1]` required for a selected choice."""
    confidence: str | None = None
    """Optional `OUT` parameter name populated with the minimum calibrated probability across selected answers."""


class DecisionRole(RoleActor[DecisionConfig]):
    """Binds a decision model to act as the role, selecting messages and enumerated values.

    Subclass hooks:
        - `model()`: configure the backing `DecisionModel`.
        - `prompts()`: load prompt templates.
        - `kind`: class attribute selecting the `DecisionActor` subclass.
    """

    kind: ClassVar[type[DecisionActor]] = DecisionActor

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        config = self.config
        ontology = _read_ontology(ctx.root / config.ontology) if config.ontology is not None else None
        return self.kind(
            protocol,
            self.model(),
            role,
            brief=config.brief,
            instructions=config.instructions,
            prompts=self.prompts(ctx.root),
            ontology=ontology,
            threshold=config.threshold,
            confidence=config.confidence,
            settings=cast(DecisionModelSettings, dict(config.settings)) if config.settings else None,
        )

    def model(self) -> DecisionModel:
        """Return a `SystemOneModel` targeting the `/v1/systemone` endpoint."""
        config = self.config.model
        return SystemOneModel(config.name, provider=SystemOneProvider(base_url=config.url, api_key=config.key()))

    def prompts(self, root: Path) -> Prompts:
        """Load prompt templates from `prompts` (relative to `root`) or return defaults."""
        return Prompts(directory=root / self.config.prompts if self.config.prompts is not None else None)


# -- trajectories ------------------------------------------------------------------


class RetentionConfig(PluginConfig):
    """Retention policy for completed trajectory runs."""

    days: float | None = None
    """Days to retain completed runs; if `None`, runs are retained indefinitely and never pruned."""


class TrajectoryConfig(PluginConfig):
    file: Path
    """Path to the SQLite trajectories file (created if absent; relative paths resolve against the deployment file's directory)."""
    roles: list[str] | None = None
    """Protocol-qualified role names to record (e.g., `Refund/support`); if `None`, records all agent-backed roles."""
    max_result_chars: int | None = None
    """Maximum characters retained per tool result; if `None`, stores full results."""
    retention: RetentionConfig = RetentionConfig()


class TrajectoryFile(Plugin[TrajectoryConfig]):
    """Records agent trajectories per turn in a SQLite file alongside the log and provides `Recorder`.

    The log does not depend on this file and cannot rebuild it (decision 0002).
    On mount, marks any runs left open by a previous stopped process as cut off
    and prunes expired runs. The file may be deleted while the deployment is
    stopped.

    Subclass hooks:
        - `store()`: open or create the backing `Trajectories` store.
        - `recorder()`: construct the `Recorder`.
    """

    needs = (Runtime,)

    def __init_subclass__(cls, **more: Any) -> None:
        super().__init_subclass__(**more)
        merged: list[type] = []
        for base in reversed(cls.__mro__):
            for service in base.__dict__.get("needs", ()):
                if service not in merged:
                    merged.append(service)
        cls.needs = tuple(merged)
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
        ctx.on(AgentEvent, recorder.on_agent_event)
        ctx.on(DispatchFinished, recorder.on_dispatch_finished)

    def store(self, path: Path) -> Trajectories:
        """Open the SQLite trajectory store at `path`, creating it if it does not exist."""
        if path.exists():
            return SqliteTrajectories.open(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("made the trajectories %s", path)
        return SqliteTrajectories.create(path)

    def recorder(self, runtime: Runtime, store: Trajectories) -> Recorder:
        """Construct the `Recorder` that persists and streams events for this deployment's agents."""
        days = self.config.retention.days
        return Recorder(
            runtime,
            store,
            roles=self.config.roles,
            max_result_chars=self.config.max_result_chars,
            retention=None if days is None else timedelta(days=days),
        )
