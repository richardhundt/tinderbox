"""The runtime as plugins (``docs/runtime.md``, ROLE-1 to ROLE-12): a
deployment of the returns desk under the kernel, over a log in a temporary
directory.  No test reaches a model: ``runtime_data`` has the agent and
the decision plugin with a model of the tests in place of an endpoint.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sqlite3
from pathlib import Path
import pytest
import runtime_data
from charter.engine import Engine
from charter.model.models import RuleBroken
from charter.model.protocol import Protocol
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.usage import UsageLimits
from runtime_data import DOCUMENT, ROOT, Support, done, sent, until

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, DecisionActor
from tinderbox.host import Actor, InvalidStateFileError, MemoryState, RetryPolicy, SqliteState, StateMismatchError, StateStore
from firebox import BadEntry, Context, Entry, Kernel, NotActive, NotProvided, plugins, resolve, State, Unmet
from tinderbox.log import InvalidLogError, Log, SqliteLog
from tinderbox.runtime import AgentConfig, AgentRole, DecisionConfig, DecisionRole, DispatchFinished, DuplicateActorError, RoleActor, RoleConfig, Runtime, Toolsets, UnknownRoleError

ROLES = ("customer", "support", "carrier", "payments", "finance")


def function(role: str, name: str | None = None) -> Entry:
    """The entry of a function of ``runtime_data`` that acts as *role*."""
    return Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"runtime_data:{name or role}"})


def desk(*more: Entry, roles: tuple[str, ...] = ROLES) -> list[Entry]:
    """A deployment of the returns desk: the log, the state, the runtime,
    a function for each of *roles*, and *more*."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "desk.state"}),
        Entry(id="runtime", name="runtime_data:QuickRuntime", config={"protocols": [str(DOCUMENT)]}),
        *(function(role) for role in roles),
        *more,
    ]


def begin(returns: int) -> Entry:
    return Entry(id="begin", name="runtime_data:Begin", config={"returns": returns})


async def test_role_1_the_log_plugin_provides_the_log_of_a_file_which_is_made_when_it_is_not_there(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    entries = [Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"})]
    with caplog.at_level(logging.INFO, logger="tinderbox.runtime.plugin"):
        async with Kernel(plugins(entries), root=tmp_path) as kernel:
            log = kernel.get(Log)
            assert log.append({"a": 1}) == 0
    # The file is taken from the root of the kernel, it was made, and that is said.
    assert (tmp_path / "desk.sqlite").is_file() and [record.getMessage() for record in caplog.records] == [f"made the log {tmp_path / 'desk.sqlite'}"]
    # The log is closed when the plugin is unmounted.
    with pytest.raises(sqlite3.ProgrammingError):
        log.end()
    # A file that is there is opened, with what it has, and nothing is said of making it.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="tinderbox.runtime.plugin"):
        async with Kernel(plugins(entries), root=tmp_path) as kernel:
            assert kernel.get(Log).read(0, 10)[0].value == {"a": 1}
    assert caplog.records == []
    # A file that is no log is not taken for one.
    (tmp_path / "notes.sqlite").write_text("not a log")
    with pytest.raises(NotActive):
        await Kernel(plugins([Entry(id="log", name="sqlite-log", config={"file": "notes.sqlite"})]), root=tmp_path).start(strict=True)


async def test_role_2_the_runtime_plugin_makes_the_runtime_of_its_protocols_and_runs_it(tmp_path: Path) -> None:
    shutil.copy(DOCUMENT, tmp_path / "refund.protocol.json")
    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        # A document is taken from the root of the kernel.
        Entry(id="runtime", name="runtime", config={"protocols": ["refund.protocol.json"], "retry": {"attempts": 2, "delay": 0.5}}),
    ]
    log_and_state, runtime_entry = entries[:2], entries[2]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        runtime = kernel.get(Runtime)
        assert runtime.roles()[0] == "Refund/carrier" and runtime.log is kernel.get(Log) and kernel.get(Toolsets).runtime is runtime
        # Its host keeps its records in the state of the deployment: the state has the host's mark from its start.
        assert kernel.get(StateStore).mark() is not None
        # The errors of the actors that a model drives, under the numbers of the entry; what the entry leaves out is ``RetryPolicy``'s.
        assert runtime.policy == RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=2, delay=0.5)
        # Its task is the run of the dispatcher, which begins when every plugin is mounted.
        assert runtime.dispatcher is None
        await until(lambda: runtime.dispatcher is not None)
    assert runtime.dispatcher is None

    # A document that no verdict shows safe is refused when the plugin is mounted, by charter's loader.
    unsafe = json.loads(DOCUMENT.read_text(encoding="utf-8"))
    unsafe["head"]["verdicts"] = []
    (tmp_path / "unsafe.json").write_text(json.dumps(unsafe))
    kernel = Kernel(plugins([*log_and_state, Entry(id="runtime", name="runtime", config={"protocols": ["unsafe.json"]})]), root=tmp_path)
    with pytest.raises(NotActive, match="is not shown safe"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Log)
    # It needs a log and a state, and a setting that it does not have is refused.
    with pytest.raises(Unmet, match="'runtime' needs Log"):
        Kernel(plugins([runtime_entry]), root=tmp_path).check()
    with pytest.raises(Unmet, match="'runtime' needs StateStore"):
        Kernel(plugins([entries[0], runtime_entry]), root=tmp_path).check()
    for config in ({"protocols": ["refund.protocol.json"], "retries": 3}, {"protocols": ["refund.protocol.json"], "retry": {"tries": 3}}, {}):
        with pytest.raises(BadEntry, match="the settings of 'runtime'"):
            plugins([Entry(id="runtime", name="runtime", config=config)])


async def test_role_3_a_actor_plugin_gives_one_role_its_actor_and_what_is_wrong_starts_nothing(tmp_path: Path) -> None:
    # A role that the runtime does not have: refused when the plugin is mounted.
    kernel = Kernel(plugins(desk(Entry(id="nobody", name="function", config={"role": "Refund/nobody", "function": "runtime_data:carrier"}))), root=tmp_path)
    with pytest.raises(NotActive, match="there is no role 'Refund/nobody'"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Runtime)

    # Two actors for one role: the second plugin's mount is refused, and a strict start unmounts everything again.
    twice = desk(begin(1), Entry(id="support-too", name="function", config={"role": "Refund/support", "function": "runtime_data:support"}))
    kernel = Kernel(plugins(twice), root=tmp_path)
    with pytest.raises(NotActive, match="DuplicateActorError: 'Refund/support' has an actor already"):
        async with asyncio.timeout(5):
            await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Runtime)
    async with Kernel(plugins(desk(roles=())), root=tmp_path) as kernel:
        # Only what began the return is in the log.
        assert sent(kernel.get(Log)) == [("customer", "RequestReturn", "R-1")]
        # No role has an actor: nobody is asked.
        assert kernel.get(Runtime).assigned() == []

    # A kind of actor is a subclass with one step, and settings of its own.
    class EchoConfig(RoleConfig):
        note: str = "none"

    made: list[tuple[str, str, str]] = []

    class Echo(RoleActor[EchoConfig]):
        def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
            made.append((protocol.name, role, self.config.note))
            return runtime_data.carrier

    class Unwritten(RoleActor):
        pass

    assert Echo.Config is EchoConfig and Unwritten.Config is RoleConfig
    async with Kernel({**plugins(desk(roles=())), "echo": Echo(EchoConfig(role="Refund/carrier", note="mine"))}, root=tmp_path) as kernel:
        runtime = kernel.get(Runtime)
        assert made == [("Refund", "carrier", "mine")] and runtime.assigned() == ["Refund/carrier"]
    # The actor is the role's until its plugin is unmounted.
    assert runtime.assigned() == []
    with pytest.raises(NotActive, match="Unwritten makes no actor"):
        await Kernel({**plugins(desk(roles=())), "unwritten": Unwritten(RoleConfig(role="Refund/carrier"))}, root=tmp_path).start(strict=True)


async def test_role_4_a_function_of_the_deployments_own_acts_as_a_role_by_its_name(tmp_path: Path) -> None:
    for name, said in (
        ("runtime_data:NOT_A_FUNCTION", "'runtime_data:NOT_A_FUNCTION', the actor of 'Refund/carrier', is not a function"),
        ("runtime_data:nothing", "there is no 'runtime_data:nothing'"),
        ("no_such_module:carrier", "there is no 'no_such_module:carrier'"),
        ("carrier", "'carrier' is not of the form module:name"),
    ):
        kernel = Kernel(plugins(desk(Entry(id="carrier", name="function", config={"role": "Refund/carrier", "function": name}), roles=())), root=tmp_path)
        with pytest.raises(NotActive, match=said):
            await kernel.start(strict=True)
        with pytest.raises(NotProvided):
            kernel.get(Runtime)


async def test_role_5_a_deployment_runs_the_desk_to_its_end_and_goes_on_from_the_log_when_it_is_started_again(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime_data.STUCK.clear()
    runtime_data.CLOSED.clear()
    watch = Entry(id="closes", name="runtime_data:Closes")
    roles = ("customer", "support", "payments", "finance")
    # The carrier never answers.  The kernel stops while it is asked: the ask has the grace, and is then cut off.
    stuck = desk(begin(3), function("carrier", "stuck_carrier"), watch, roles=roles)
    with caplog.at_level(logging.WARNING, logger="firebox.kernel"):
        async with Kernel(plugins(stuck), root=tmp_path, grace=0.2) as kernel:
            log = kernel.get(Log)
            # The carrier is asked for two returns, and both asks are open: one that is stuck holds no other enactment.
            await until(lambda: sorted(runtime_data.STUCK) == ["R-1", "R-3"])
            # The second return is of a worn item, which support rejects.
            await until(lambda: done(kernel.get(Runtime).role("Refund/carrier")[0], log) == ["R-2"])
            before = sent(log)
    assert [record.getMessage() for record in caplog.records] == ["the task of 'runtime' did not end within 0.2 seconds of being asked to: it is cancelled"]
    # The run had ended when the first plugin was unmounted: no actor is asked on what a plugin has taken away.
    assert runtime_data.CLOSED == ["ended"]

    # Started again on the same file, with a carrier that answers (a coroutine function): it goes on to the end.
    again = desk(begin(3), function("carrier", "slow_carrier"), roles=roles)
    async with Kernel(plugins(again), root=tmp_path) as kernel:
        log, protocol = kernel.get(Log), kernel.get(Runtime).role("Refund/carrier")[0]
        # The ask that was cut off wrote nothing.
        assert sent(log) == before
        await until(lambda: done(protocol, log) == ["R-1", "R-2", "R-3"])
        whole = sent(log)
        assert len(whole) == len(set(whole))
    # And a third time: there is nothing to ask, and nothing is sent.
    async with Kernel(plugins(again), root=tmp_path) as kernel:
        await until(lambda: kernel.get(Runtime).dispatcher is not None)
        await asyncio.sleep(0.1)
        assert sent(kernel.get(Log)) == whole


async def test_role_6_an_agent_has_the_tools_that_are_offered_to_its_role_when_a_turn_begins_whatever_the_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_data.SUPPORT = Support()
    runtime_data.MADE.clear()
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "work.jinja").write_text("WORK, as this deployment says it.")
    support = Entry(
        id="support",
        name="runtime_data:ScriptedSupport",
        config={
            "role": "Refund/support",
            "model": {"name": "scripted"},
            "brief": "You work at the returns desk.",
            "instructions": {"Approve": "Take the item back."},
            "prompts": "prompts",
            "limits": {"request_limit": 4, "tool_calls_limit": 9},
            "attempts": 2,
            "settings": {"temperature": 0.0},
        },
    )
    # The tools are offered by a plugin that is listed after the agent, and to the carrier as well.
    offers = Entry(id="stock", name="runtime_data:Offers", config={"roles": ["Refund/support", "Refund/carrier"]})
    roles = ("customer", "carrier", "payments", "finance")
    async with Kernel(plugins(desk(support, offers, begin(1), roles=roles)), root=tmp_path) as kernel:
        log, protocol = kernel.get(Log), kernel.get(Runtime).role("Refund/support")[0]
        await until(lambda: done(protocol, log) == ["R-1"])
        assert kernel.get(Toolsets).of("Refund/support") != [] and runtime_data.MADE[0].has_tools
    model = runtime_data.SUPPORT
    # The model had the tool in each request, called it while it worked, and was given what it reads.
    assert all(tools == ["stock"] for tools in model.tools) and ("stock", "7 pairs") in model.returned
    assert ("support", "Approve", "R-1") in sent_of(tmp_path) and ("support", "Refund", "R-1") in sent_of(tmp_path)
    # The actor is the agent harness, made with the settings of the entry; a folder of prompts is taken from the root.
    [actor] = runtime_data.MADE
    # The actor reads what is offered at each turn: the offer went with its plugin, so it has no tool now.
    assert type(actor) is AgentActor and actor.protocol is protocol and not actor.has_tools
    assert actor.brief == "You work at the returns desk." and actor.instructions == {"Approve": "Take the item back."}
    assert actor.limits == UsageLimits(request_limit=4, tool_calls_limit=9) and actor.attempts == 2 and actor.settings == {"temperature": 0.0}
    assert any("WORK, as this deployment says it." in text for text in model.said)

    # An agent whose role was offered nothing has no tools, and is told of none.
    runtime_data.SUPPORT = Support()
    runtime_data.MADE.clear()
    (tmp_path / "plain").mkdir()
    plain = Entry(id="support", name="runtime_data:ScriptedSupport", config={"role": "Refund/support", "model": {"name": "scripted"}})
    async with Kernel(plugins(desk(plain, begin(1), roles=roles)), root=tmp_path / "plain") as kernel:
        log = kernel.get(Log)
        await until(lambda: done(protocol, log) == ["R-1"])
        assert all(tools == [] for tools in runtime_data.SUPPORT.tools) and not runtime_data.MADE[0].has_tools
        # A plugin that offers a tool is added while the agent is mounted.  The agent is not made again,
        # and it has the tool in its next turn.
        asked = len(runtime_data.SUPPORT.tools)
        await kernel.add("stock", plugins([offers])["stock"])
        runtime_data.DESK.begin(kernel.get(Runtime).host, protocol, 2)
        await until(lambda: done(protocol, log) == ["R-1", "R-2"])
        assert len(runtime_data.MADE) == 1 and all(tools == ["stock"] for tools in runtime_data.SUPPORT.tools[asked:])
    # What the entry leaves out is the harness's own.
    assert runtime_data.MADE[0].limits == UsageLimits(request_limit=8) and runtime_data.MADE[0].attempts == 3 and runtime_data.MADE[0].settings is None

    # The model of the plugin itself: at an endpoint that speaks chat completions, with the key from the environment.
    monkeypatch.setenv("TINDERBOX_TEST_KEY", "a-key-of-a-test")
    at = AgentRole(AgentConfig.model_validate({"role": "Refund/support", "model": {"name": "the-model", "url": "http://127.0.0.1:9/v1", "key_env": "TINDERBOX_TEST_KEY"}})).model()
    assert isinstance(at, OpenAIChatModel) and at.model_name == "the-model" and str(at.client.base_url) == "http://127.0.0.1:9/v1/" and at.client.api_key == "a-key-of-a-test"
    # With no endpoint, the name is Pydantic AI's own for a model.
    assert AgentRole(AgentConfig.model_validate({"role": "Refund/support", "model": {"name": "openai:gpt-x"}})).model() == "openai:gpt-x"
    # A variable that is named and not set is refused when every plugin is mounted, by its name; nothing starts.
    monkeypatch.delenv("TINDERBOX_TEST_KEY")
    (tmp_path / "keyless").mkdir()
    keyless = Entry(id="support", name="agent", config={"role": "Refund/support", "model": {"name": "the-model", "url": "http://127.0.0.1:9/v1", "key_env": "TINDERBOX_TEST_KEY"}})
    kernel = Kernel(plugins(desk(keyless, roles=roles)), root=tmp_path / "keyless")
    with pytest.raises(NotActive, match="the variable TINDERBOX_TEST_KEY of the environment, which is to have the key of the model 'the-model', is not set"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Runtime)
    # A setting that the agent does not have, and a limit that Pydantic AI does not have, are refused.
    for config in ({"role": "Refund/support"}, {"role": "Refund/support", "model": {"name": "m"}, "tools": ["stock"]}, {"role": "Refund/support", "model": {"name": "m"}, "limits": {"requests": 4}}):
        with pytest.raises(BadEntry, match="the settings of 'support'"):
            plugins([Entry(id="support", name="agent", config=config)])


def sent_of(directory: Path) -> list[tuple[str, str, str]]:
    """What was sent, as the log of a deployment that has stopped has it."""
    with SqliteLog.open(directory / "desk.sqlite") as log:
        return sent(log)


async def test_role_7_a_decision_model_acts_as_a_role(tmp_path: Path) -> None:
    runtime_data.MADE.clear()
    (tmp_path / "triage.json").write_text(json.dumps(runtime_data.triage_document()))
    shutil.copy(ROOT / "examples" / "triage" / "ontology.json", tmp_path / "ontology.json")
    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "triage.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "triage.state"}),
        Entry(id="runtime", name="runtime_data:QuickRuntime", config={"protocols": ["triage.json"]}),
        Entry(
            id="triage",
            name="runtime_data:ScriptedTriage",
            config={"role": "Triage/triage", "model": {"name": "picks"}, "brief": "You sort tickets.", "ontology": "ontology.json", "threshold": 0.5, "settings": {"timeout": 5}},
        ),
    ]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        runtime, log = kernel.get(Runtime), kernel.get(Log)
        protocol, _ = runtime.role("Triage/triage")
        opening = runtime.host.opening(protocol.content_hash, "intake")
        assert opening is not None
        runtime.host.submit("intake", Engine.fill(opening["templates"][0], {"ticket": "T-1", "text": "I was charged twice."}))
        await until(lambda: any(kept.value.get("role") == "triage" and kept.value["kind"] == "sent" for kept in log.read(0, 100)))
    [actor] = runtime_data.MADE
    assert type(actor) is DecisionActor and actor.role == "triage" and actor.brief == "You sort tickets." and actor.threshold == 0.5 and actor.settings == {"timeout": 5}
    # The descriptions of the values are the ontology's, from a file that is taken from the root.
    assert actor.descriptions != DecisionActor(protocol, runtime_data.Picks(), "triage").descriptions
    # The model of the plugin itself: at an endpoint that speaks ``/v1/systemone``.
    at = DecisionRole(DecisionConfig.model_validate({"role": "Triage/triage", "model": {"name": "d3", "url": "http://127.0.0.1:9/v1"}})).model()
    assert isinstance(at, SystemOneModel) and at.model_name == "d3" and at.base_url == "http://127.0.0.1:9/v1"


async def test_role_7_decision_model_accepts_yaml_ontology(tmp_path: Path) -> None:
    """``DecisionRole`` loads ``.yml`` / ``.yaml`` ontology files identically to JSON."""
    import yaml

    runtime_data.MADE.clear()
    (tmp_path / "triage.json").write_text(json.dumps(runtime_data.triage_document()))
    raw = json.loads((ROOT / "examples" / "triage" / "ontology.json").read_text(encoding="utf-8"))
    (tmp_path / "ontology.yml").write_text("# Triage ontology\n" + yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "triage.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "triage.state"}),
        Entry(id="runtime", name="runtime_data:QuickRuntime", config={"protocols": ["triage.json"]}),
        Entry(
            id="triage",
            name="runtime_data:ScriptedTriage",
            config={"role": "Triage/triage", "model": {"name": "picks"}, "brief": "You sort tickets.", "ontology": "ontology.yml"},
        ),
    ]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        runtime = kernel.get(Runtime)
        protocol, _ = runtime.role("Triage/triage")
    [actor] = runtime_data.MADE
    assert actor.descriptions != DecisionActor(protocol, runtime_data.Picks(), "triage").descriptions


def test_role_8_the_plugins_are_named_by_entry_points_and_the_plan_says_what_each_needs() -> None:
    made = plugins(
        [
            Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
            Entry(id="state", name="sqlite-state", config={"file": "desk.state"}),
            Entry(id="memory", name="memory-state", disabled=True),
            Entry(id="runtime", name="runtime", config={"protocols": ["refund.protocol.json"]}),
            Entry(id="carrier", name="function", config={"role": "Refund/carrier", "function": "desk:carrier"}),
            Entry(id="support", name="agent", config={"role": "Refund/support", "model": {"name": "m"}}),
            Entry(id="triage", name="decision", config={"role": "Triage/triage", "model": {"name": "m"}}),
        ]
    )
    assert [type(plugin).__name__ for plugin in made.values()] == ["LogFile", "StateFile", "ProtocolRuntime", "FunctionRole", "AgentRole", "DecisionRole"]
    assert resolve("memory-state").__name__ == "StateInMemory"
    # Listed with the actors first: the order is found from what each needs.
    kernel = Kernel({id: made[id] for id in ("support", "carrier", "triage", "runtime", "state", "log")})
    assert kernel.order() == ["state", "log", "runtime", "support", "carrier", "triage"]
    assert [one.__name__ for one in made["support"].needs] == ["Runtime", "Toolsets", "RoleDirectory", "MemoryStore"] and [one.__name__ for one in made["runtime"].provides] == ["Runtime", "Toolsets", "RoleDirectory", "MemoryStore"]
    assert [one.__name__ for one in made["runtime"].needs] == ["Log", "StateStore"] and [one.__name__ for one in made["state"].provides] == ["StateStore"]


async def test_role_9_the_state_plugin_provides_the_state_of_a_file_and_a_deployment_starts_from_it(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def rows(state: StateStore, protocol: Protocol) -> list[str]:
        return [json.dumps([row.role, row.record, row.open], sort_keys=True) for role in ROLES for row in state.rows(protocol.content_hash, role)]

    # The file is made when it is not there, under the root, and that is said.
    with caplog.at_level(logging.INFO, logger="tinderbox.runtime.plugin"):
        async with Kernel(plugins(desk(begin(2))), root=tmp_path) as kernel:
            state, log, protocol = kernel.get(StateStore), kernel.get(Log), kernel.get(Runtime).role("Refund/support")[0]
            assert isinstance(state, SqliteState) and state.path == tmp_path / "desk.state"
            await until(lambda: done(protocol, log) == ["R-1", "R-2"])
            end, before = log.end(), rows(state, protocol)
            mark = state.mark()
            assert mark is not None and mark.offset == end
    assert f"made the state {tmp_path / 'desk.state'}: its rows are made from the log" in [record.getMessage() for record in caplog.records]
    # It is closed when the plugin is unmounted.
    with pytest.raises(sqlite3.ProgrammingError):
        state.mark()

    # A deployment that starts again finds the state as of the end of the log, and has the same rows.
    async with Kernel(plugins(desk()), root=tmp_path) as kernel:
        state = kernel.get(StateStore)
        mark = state.mark()
        assert mark is not None and mark.offset == end and rows(state, protocol) == before
    # The file is deleted while the deployment does not run: the next start makes it again from the log.
    (tmp_path / "desk.state").unlink()
    async with Kernel(plugins(desk()), root=tmp_path) as kernel:
        state = kernel.get(StateStore)
        mark = state.mark()
        assert mark is not None and mark.offset == end and rows(state, protocol) == before

    # A state that is not of this log is refused when the runtime is mounted, and nothing starts: here the log is gone, and a new one is made.
    (tmp_path / "desk.sqlite").unlink()
    kernel = Kernel(plugins(desk()), root=tmp_path)
    with pytest.raises(NotActive, match="the log has lost entries"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(StateStore)
    # A file that is no state is not taken for one.
    (tmp_path / "notes.state").write_text("not a state, and longer than the header of a database" * 10)
    with pytest.raises(NotActive):
        await Kernel(plugins([Entry(id="state", name="sqlite-state", config={"file": "notes.state"})]), root=tmp_path).start(strict=True)

    # ``memory-state`` keeps the rows in the process: a deployment on it reads its log from the start each time.
    (tmp_path / "memory").mkdir()
    in_memory = [Entry(id="state", name="memory-state") if entry.id == "state" else entry for entry in desk(begin(1))]
    for _ in range(2):
        async with Kernel(plugins(in_memory), root=tmp_path / "memory") as kernel:
            state, log = kernel.get(StateStore), kernel.get(Log)
            assert isinstance(state, MemoryState)
            await until(lambda: done(protocol, log) == ["R-1"])
            assert len(state.rows(protocol.content_hash, "support")) == 1


async def test_role_10_the_runtime_fires_among_the_events_of_the_kernel_and_a_plugin_listens(tmp_path: Path) -> None:
    runtime_data.HEARD.clear()
    # The listener is named before the runtime: to listen is not to need.
    entries = [Entry(id="hears", name="runtime_data:Hears"), *desk(begin(1))]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        runtime, log = kernel.get(Runtime), kernel.get(Log)
        assert runtime.events is kernel.events and len(kernel.events.listeners(DispatchFinished)) == 1
        await until(lambda: done(runtime.role("Refund/support")[0], log) == ["R-1"])
        assert "support" in runtime_data.HEARD and "carrier" in runtime_data.HEARD
    # Unmounted, the plugin listens no more.
    assert kernel.events.listeners(DispatchFinished) == []


async def test_role_11_a_plugin_is_around_a_tool_of_the_agent_of_a_deployment(tmp_path: Path) -> None:
    runtime_data.SUPPORT = Support()
    support = Entry(id="support", name="runtime_data:ScriptedSupport", config={"role": "Refund/support", "model": {"name": "scripted"}})
    offers = Entry(id="stock", name="runtime_data:Offers", config={"roles": ["Refund/support"]})
    around = Entry(id="around", name="runtime_data:OutOfStock")
    roles = ("customer", "carrier", "payments", "finance")
    async with Kernel(plugins(desk(around, support, offers, begin(1), roles=roles)), root=tmp_path) as kernel:
        log, protocol = kernel.get(Log), kernel.get(Runtime).role("Refund/support")[0]
        await until(lambda: done(protocol, log) == ["R-1"])
    # The agent's plugin gave the actor what fires on the kernel's events: the listener answered, and the tool did not run.
    assert ("stock", "none left") in runtime_data.SUPPORT.returned and ("stock", "7 pairs") not in runtime_data.SUPPORT.returned


async def test_role_12_two_groups_each_run_the_desk_on_a_log_of_their_own(tmp_path: Path) -> None:
    runtime_data.HEARD.clear()
    for name in ("acme", "globex"):
        (tmp_path / name).mkdir()

    def tenant(name: str, returns: int) -> Entry:
        """A group with a log, a state, a runtime and its actors, in a directory of its own."""
        inner = [entry.model_dump() for entry in desk(begin(returns))]
        # Each group has a log, a state and a runtime of its own: the group gives what its plugins provide a realm of its own.
        return Entry(id=name, name="group", isolate=True, config={"root": name, "entries": inner})

    entries = [Entry(id="hears", name="runtime_data:Hears"), tenant("acme", 1), tenant("globex", 2)]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        acme, globex = kernel.groups()
        # Each group has a log and a runtime of its own; the top has none.
        assert acme.get(Log) is not globex.get(Log) and acme.get(Runtime) is not globex.get(Runtime)
        with pytest.raises(NotProvided):
            kernel.get(Runtime)
        protocol = acme.get(Runtime).role("Refund/support")[0]
        await until(lambda: done(protocol, acme.get(Log)) == ["R-1"] and done(protocol, globex.get(Log)) == ["R-1", "R-2"])
        # Each runtime fires in its own group, and a listener at the top hears both.
        assert acme.get(Runtime).events is acme.events and globex.get(Runtime).events is globex.events
        heard: list[str] = []
        acme.events.on(DispatchFinished, lambda ended: heard.append("acme"))
        asks = len(runtime_data.HEARD)
        assert asks > 0
    # Each kept its own files, in its own directory.
    assert sorted(path.name for path in (tmp_path / "acme").iterdir() if path.suffix in (".sqlite", ".state")) == ["desk.sqlite", "desk.state"]
    with SqliteLog.open(tmp_path / "acme" / "desk.sqlite") as one, SqliteLog.open(tmp_path / "globex" / "desk.sqlite") as two:
        assert done(protocol, one) == ["R-1"] and done(protocol, two) == ["R-1", "R-2"] and two.end() > one.end()


async def test_role_13_a_actor_plugin_comes_and_goes_while_the_runtime_runs_and_its_fault_is_its_own(tmp_path: Path) -> None:
    others = ("customer", "carrier", "payments", "finance")
    async with Kernel(plugins(desk(begin(1), roles=others)), root=tmp_path) as kernel:
        log, runtime = kernel.get(Log), kernel.get(Runtime)
        protocol = runtime.role("Refund/support")[0]
        await until(lambda: sent(log) == [("customer", "RequestReturn", "R-1")])

        # An actor plugin is added while the runtime runs, and its function raises an error that the policy does not name.
        # That is a fault of this plugin: the kernel marks it as failed, and the runtime and every other plugin stay as they are.
        await kernel.add("support", plugins([function("support", "broken_support")])["support"])
        await until(lambda: kernel.states()["support"].state is State.failed)
        states = kernel.states()
        assert isinstance(states["support"].error, RuntimeError) and str(states["support"].error) == "the support desk is broken"
        assert all(standing.state is State.active for id, standing in states.items() if id != "support")
        assert runtime.dispatcher is not None and runtime.parked() == [] and "Refund/support" not in runtime.assigned()
        assert sent(log) == [("customer", "RequestReturn", "R-1")]

        # The plugin is replaced by one that works.  It is asked the turn that waited, and the return goes to its end.
        await kernel.replace("support", plugins([function("support")])["support"])
        await until(lambda: done(protocol, log) == ["R-1"])
        assert kernel.states()["support"].state is State.active and kernel.get(Runtime) is runtime

        # Removed, its role is not asked.
        await kernel.remove("support")
        assert "Refund/support" not in runtime.assigned()
        runtime_data.DESK.begin(runtime.host, protocol, 2)
        await asyncio.sleep(0.2)
        assert sent(log)[-1] == ("customer", "RequestReturn", "R-2")


async def test_dispatching_listener_transient_error_is_retried_and_parked_under_stock_runtime(tmp_path: Path) -> None:
    from firebox import Next
    from tinderbox.host import TransientError
    from tinderbox.runtime import Dispatching

    class ContainerNotStarted(TransientError):
        pass

    attempts = 0
    broken = True

    async def around(event: Dispatching, next: Next[Dispatching]) -> Any:
        nonlocal attempts
        if event.role == "Refund/support":
            attempts += 1
            if broken:
                raise ContainerNotStarted("docker daemon down")
        return await next()

    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        Entry(
            id="runtime",
            name="runtime",
            config={"protocols": [str(DOCUMENT)], "retry": {"attempts": 2, "delay": 0.01, "factor": 1.0, "max_delay": 0.01}},
        ),
        *(function(role) for role in ROLES),
    ]
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        kernel.events.on(Dispatching, around)
        log, runtime = kernel.get(Log), kernel.get(Runtime)
        protocol = runtime.role("Refund/support")[0]
        runtime_data.DESK.begin(runtime.host, protocol, 1)
        await until(lambda: len(runtime.parked()) == 1)
        assert attempts == 2
        assert runtime.parked()[0]["error"] == "ContainerNotStarted"
        # Plugin stayed active; releasing after fixing completes the enactment.
        assert all(standing.state is State.active for standing in kernel.states().values())
        broken = False
        assert runtime.release("Refund/support", {"returnId": "R-1"})
        await until(lambda: done(protocol, log) == ["R-1"])


def test_role_actor_inherits_needs_across_subclasses() -> None:
    """Subclasses of ``RoleActor`` declaring extra ``needs`` automatically retain
    ``Runtime`` and any parent subclass ``needs`` without duplicates."""

    class ServiceA:
        pass

    class ServiceB:
        pass

    class ParentActor(RoleActor[RoleConfig]):
        needs = (ServiceA,)

    class ChildActor(ParentActor):
        needs = (ServiceB,)

    class ExplicitActor(RoleActor[RoleConfig]):
        needs = (Runtime, ServiceA)

    assert ParentActor.needs == (Runtime, ServiceA)
    assert ChildActor.needs == (Runtime, ServiceA, ServiceB)
    assert ExplicitActor.needs == (Runtime, ServiceA)


async def test_agent_limits_context_window_and_max_tokens(tmp_path: Path) -> None:
    """``limits.context_window`` maps to ``UsageLimits.per_request_input_tokens_limit``
    and ``limits.max_tokens`` forwards into per-request ``settings["max_tokens"]``."""
    runtime_data.SUPPORT = Support()
    runtime_data.MADE.clear()
    support = Entry(
        id="support",
        name="runtime_data:ScriptedSupport",
        config={
            "role": "Refund/support",
            "model": {"name": "scripted"},
            "limits": {"request_limit": 12, "context_window": 131072, "max_tokens": 8192},
            "settings": {"temperature": 1.0, "thinking": "high"},
        },
    )
    roles = ("customer", "carrier", "payments", "finance")
    async with Kernel(plugins(desk(support, begin(1), roles=roles)), root=tmp_path) as kernel:
        log, protocol = kernel.get(Log), kernel.get(Runtime).role("Refund/support")[0]
        await until(lambda: done(protocol, log) == ["R-1"])
        toolsets = kernel.get(Toolsets)

    [actor] = runtime_data.MADE
    assert actor.limits == UsageLimits(request_limit=12, per_request_input_tokens_limit=131072)
    assert actor.settings == {"temperature": 1.0, "thinking": "high", "max_tokens": 8192}
    # Harness hash reflects context_window and max_tokens changes.
    base = AgentRole(AgentConfig.model_validate({"role": "Refund/support", "model": {"name": "m"}}))
    bounded = AgentRole(
        AgentConfig.model_validate(
            {
                "role": "Refund/support",
                "model": {"name": "m"},
                "limits": {"request_limit": 8, "context_window": 131072, "max_tokens": 8192},
            }
        )
    )
    from tinderbox.actors import Prompts

    prompts = Prompts()
    assert base.harness_metadata(toolsets, prompts)["harness_hash"] != bounded.harness_metadata(toolsets, prompts)["harness_hash"]


async def test_sqlite_plugins_create_missing_parent_directories_on_mount(tmp_path: Path) -> None:
    """``sqlite-log``, ``sqlite-state``, and ``trajectory`` create absent parent directories when creating new files."""
    entries = [
        Entry(id="log", name="sqlite-log", config={"file": ".data/nested/desk.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": ".data/nested/desk.state"}),
        Entry(id="runtime", name="runtime", config={"protocols": [str(DOCUMENT)]}),
        Entry(id="trajectory", name="trajectory", config={"file": ".data/nested/desk.trajectories"}),
    ]
    async with Kernel(plugins(entries), root=tmp_path):
        pass
    assert (tmp_path / ".data" / "nested" / "desk.sqlite").is_file()
    assert (tmp_path / ".data" / "nested" / "desk.state").is_file()
    assert (tmp_path / ".data" / "nested" / "desk.trajectories").is_file()
