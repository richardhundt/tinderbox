"""The runtime (``docs/runtime.md``, RUNTIME-1 to RUNTIME-19 and OFFER-1).

Each test is over a log in a file and the protocol of the returns desk,
with the functions of ``examples/returns-desk/desk.py`` as actors.  No
test reaches a model.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from charter.ail import Charters
from charter.protocol import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from runtime_data import DESK, DOCUMENT, ACTORS, QUICK, Flaky, Support, done, assigned, sent, until

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, TurnContext
from tinderbox.host import DispatchResult, Parked, RetryPolicy, SqliteState, Turn
from tinderbox.log import SqliteLog
from firebox import Events, Next
from tinderbox.runtime import (
    BUDGET,
    IDLE,
    AlreadyRunningError,
    DispatchFinished,
    Dispatching,
    DuplicateActorError,
    DuplicateProtocolError,
    ModelRequesting,
    ProtocolNotFoundError,
    Runtime,
    RuntimeEventsCapability,
    ToolCalling,
    Toolsets,
    TurnParked,
    UnknownRoleError,
    UnsafeProtocolError,
    compile_protocol,
    load_protocol,
)
from tinderbox.runtime.__main__ import main

R1 = {"returnId": "R-1"}


@asynccontextmanager
async def running(runtime: Runtime) -> AsyncIterator[asyncio.Task[None]]:
    """*runtime*, running as a task until the block is left."""
    task = asyncio.create_task(runtime.run())
    try:
        yield task
    finally:
        runtime.stop()
        async with asyncio.timeout(5):
            await asyncio.wait({task})


class Kept(Runtime):
    """A runtime that keeps each ask."""

    def __init__(self, *given: Any, **more: Any) -> None:
        super().__init__(*given, **more)
        self.asks: list[DispatchResult] = []

    def on_dispatch(self, result: DispatchResult) -> None:
        self.asks.append(result)
        super().on_dispatch(result)


async def test_runtime_1_the_runtime_takes_every_role_of_each_protocol_by_the_name_of_its_protocol(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK)
    assert runtime.roles() == ["Refund/carrier", "Refund/customer", "Refund/finance", "Refund/payments", "Refund/support"]
    assert runtime.role("Refund/support") == (refund, "support") and runtime.name(refund.content_hash, "support") == "Refund/support"
    assert load_protocol(DOCUMENT).content_hash == refund.content_hash
    # The host is there from the start, with each role: an enactment is begun through it before anything runs.
    assert DESK.begin(runtime.host, refund, 1) == ["R-1"] and len(runtime.host.turns(refund.content_hash, "support")) == 1
    for name in ("support", "Refund/nobody", "Order/support", ""):
        with pytest.raises(UnknownRoleError, match="the roles are Refund/carrier, Refund/customer"):
            runtime.role(name)
    with pytest.raises(DuplicateProtocolError, match="two protocols are named 'Refund'"):
        Runtime(log, [refund, refund])
    # With no policy, the errors of the actors that a model drives are a failed turn, each of its kind.
    assert Runtime(log, [refund]).policy == RetryPolicy(transient=TRANSIENT, permanent=PERMANENT)


async def test_runtime_2_a_role_is_given_its_actor_and_a_role_with_none_is_not_asked(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK)
    with pytest.raises(UnknownRoleError):
        with runtime.assign("Refund/nobody", ACTORS["support"]):
            pass
    with pytest.raises(ValueError, match="the actor of 'Refund/support' is not a function"):
        with runtime.assign("Refund/support", "support"):  # type: ignore[arg-type]
            pass
    with runtime.assign("Refund/support", ACTORS["support"]):
        assert runtime.assigned() == ["Refund/support"]
        with pytest.raises(DuplicateActorError, match="'Refund/support' has an actor already"):
            with runtime.assign("Refund/support", ACTORS["support"]):
                pass
        # What was refused took nothing away.
        assert runtime.assigned() == ["Refund/support"]
    # The actor is the role's until the block is left.
    assert runtime.assigned() == []

    # The carrier has no actor: its turn waits, and nobody is asked for it.
    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, {"customer": ACTORS["customer"], "support": ACTORS["support"]}):
        async with running(runtime):
            await until(lambda: sent(log)[-1] == ("customer", "Ship", "R-1"))
            end = log.end()
            await asyncio.sleep(0.1)
            assert log.end() == end and len(runtime.host.turns(refund.content_hash, "carrier")) == 1


async def test_runtime_3_the_actors_are_asked_as_the_log_says_until_it_is_stopped(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK)
    DESK.begin(runtime.host, refund, 2)

    async def carrier(turn: Turn) -> Any:
        """An actor may be a coroutine function."""
        await asyncio.sleep(0)
        return ACTORS["carrier"](turn)

    with assigned(runtime, {**ACTORS, "carrier": carrier}):
        assert runtime.dispatcher is None
        async with running(runtime) as task:
            # What was there when it began.
            await until(lambda: done(refund, log) == ["R-1", "R-2"])
            assert runtime.dispatcher is not None and not task.done()
            # And what comes while it runs: it does not end at the end of the log.
            assert DESK.begin(runtime.host, refund, 3) == ["R-3"]
            await until(lambda: done(refund, log) == ["R-1", "R-2", "R-3"])
        assert task.done() and task.exception() is None and runtime.dispatcher is None
    # Each message was sent once.
    assert len(sent(log)) == len(set(sent(log)))
    assert [message for role, message, name in sent(log) if name == "R-1"] == ["RequestReturn", "Approve", "Ship", "Received", "Refund", "Refunded"]


async def test_runtime_4_it_keeps_nothing_and_goes_on_from_the_log(tmp_path: Path, refund: Protocol) -> None:
    path = tmp_path / "desk.sqlite"
    entered = asyncio.Event()

    async def never(turn: Turn) -> Any:
        entered.set()
        await asyncio.Event().wait()

    # The first runtime is stopped in the middle of the work.
    with SqliteLog.create(path) as log:
        first = Runtime(log, [refund], idle=QUICK)
        DESK.begin(first.host, refund, 2)
        with assigned(first, {**ACTORS, "carrier": never}):
            task = asyncio.create_task(first.run())
            await until(entered.is_set)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        # The second return is of a worn item: support rejected it, and it is done.  The first waits for the carrier.
        assert done(refund, log) == ["R-2"] and sent(log)[-1] == ("customer", "Ship", "R-1")
    # A second one, made on the same file with nothing of the first, goes on to the end.
    with SqliteLog.open(path) as log:
        second = Runtime(log, [refund], idle=QUICK)
        with assigned(second, ACTORS):
            async with running(second):
                await until(lambda: done(refund, log) == ["R-1", "R-2"])
        assert len(sent(log)) == len(set(sent(log)))

        # An ask that is cut off wrote nothing, and is made again.
        entered.clear()
        DESK.begin(second.host, refund, 3)
        with assigned(second, {**ACTORS, "support": never}):
            task = asyncio.create_task(second.run())
            await until(entered.is_set)
            end = log.end()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert log.end() == end and second.dispatcher is None
        with assigned(second, ACTORS):
            async with running(second):
                await until(lambda: done(refund, log) == ["R-1", "R-2", "R-3"])


async def test_runtime_5_a_stop_waits_for_the_ask_that_is_open_and_otherwise_ends_the_run_at_once(log: SqliteLog, refund: Protocol) -> None:
    entered, go = asyncio.Event(), asyncio.Event()

    async def support(turn: Turn) -> Any:
        entered.set()
        await go.wait()
        return ACTORS["support"](turn)

    # While an actor is asked: the run ends when the ask is done, and the message of the ask is in the log.
    runtime = Runtime(log, [refund])
    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, {**ACTORS, "support": support}):
        task = asyncio.create_task(runtime.run())
        await until(entered.is_set)
        runtime.stop()
        await asyncio.sleep(0.05)
        assert not task.done() and sent(log) == [("customer", "RequestReturn", "R-1")]
        go.set()
        async with asyncio.timeout(5):
            await task
        # Nobody was asked after it: the customer can ship now, and was not asked to.
        assert sent(log) == [("customer", "RequestReturn", "R-1"), ("support", "Approve", "R-1")]

        # While nothing is asked: at once, and not at the next look at the log.
        assert runtime.idle == IDLE == 0.5
        task = asyncio.create_task(runtime.run())
        await until(lambda: done(refund, log) == ["R-1"])
        await asyncio.sleep(0.05)
        began = time.monotonic()
        runtime.stop()
        async with asyncio.timeout(5):
            await task
        assert time.monotonic() - began < 0.2 and task.exception() is None

    # While a turn that failed waits to be asked again: at once, and the turn is not parked.
    calls: list[int] = []

    def flaky(turn: Turn) -> Any:
        calls.append(1)
        raise Flaky("the endpoint is down")

    waiting = Kept(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=3, delay=0.5))
    DESK.begin(waiting.host, refund, 2)
    with assigned(waiting, {**ACTORS, "support": flaky}):
        task = asyncio.create_task(waiting.run())
        await until(lambda: len(waiting.asks) > 0 and waiting.asks[-1]["failed"] is not None)
        await asyncio.sleep(0.05)
        began = time.monotonic()
        waiting.stop()
        async with asyncio.timeout(5):
            await task
        assert time.monotonic() - began < 0.2 and calls == [1] and waiting.parked() == []
        # A stop before the run has begun: it ends as soon as it begins.
        waiting.stop()
        async with asyncio.timeout(5):
            await waiting.run()
        assert calls == [1]


async def test_runtime_6_a_actor_comes_and_goes_while_the_runtime_runs_and_its_fault_does_not_end_the_run(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,)))
    faults: list[Exception] = []

    def broken(turn: Turn) -> Any:
        raise RuntimeError("a fault of the actor")

    with assigned(runtime, {"customer": ACTORS["customer"]}):
        async with running(runtime):
            await until(lambda: runtime.dispatcher is not None)
            with pytest.raises(AlreadyRunningError, match="the runtime runs already"):
                async with asyncio.timeout(2):
                    await runtime.run()
            # The second run that was refused did not end the first.
            assert runtime.dispatcher is not None and runtime.assigned() == ["Refund/customer"]

            # A return is begun while support has no actor: its turn is owed, and nobody is asked.
            DESK.begin(runtime.host, refund, 1)
            await asyncio.sleep(0.1)
            assert sent(log) == [("customer", "RequestReturn", "R-1")]

            # An actor that is given with a fault to call raises an error which the policy does not name.
            # The run does not end: the actor is withdrawn, whoever gave it is told, and the turn is owed.
            with runtime.assign("Refund/support", broken, fault=faults.append):
                await until(lambda: len(faults) == 1)
                assert str(faults[0]) == "a fault of the actor"
                await asyncio.sleep(0.1)
                assert runtime.dispatcher is not None and runtime.parked() == [] and sent(log) == [("customer", "RequestReturn", "R-1")] and len(faults) == 1
            assert runtime.assigned() == ["Refund/customer"]

            # An actor that comes while the runtime runs is asked the turn that its role is owed.
            with runtime.assign("Refund/support", ACTORS["support"]):
                assert runtime.assigned() == ["Refund/customer", "Refund/support"]
                with pytest.raises(DuplicateActorError, match="'Refund/support' has an actor already"):
                    with runtime.assign("Refund/support", ACTORS["support"]):
                        pass
                await until(lambda: sent(log)[-1] == ("customer", "Ship", "R-1"))
            # The actor has gone: support is not asked for the next return.
            DESK.begin(runtime.host, refund, 2)
            await asyncio.sleep(0.1)
            assert sent(log)[-1] == ("customer", "RequestReturn", "R-2") and runtime.assigned() == ["Refund/customer"]
        # When the run has ended, a role is given an actor, and the runtime runs again with what it has then.
        with runtime.assign("Refund/support", ACTORS["support"]):
            async with running(runtime):
                # The desk's support rejects the second return.
                await until(lambda: ("support", "Reject", "R-2") in sent(log))


async def test_runtime_7_a_turn_that_failed_is_parked_under_the_policy_and_the_operator_is_told(tmp_path: Path, refund: Protocol, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "desk.sqlite"
    policy = RetryPolicy(transient=(Flaky,), attempts=2, delay=0.01)
    calls: list[int] = []
    mended = False

    def support(turn: Turn) -> Any:
        if not mended:
            calls.append(1)
            raise Flaky("the endpoint is down")
        return ACTORS["support"](turn)

    told: list[Parked] = []
    with SqliteLog.create(path) as log, caplog.at_level(logging.ERROR, logger="tinderbox.runtime.runtime"):
        first = Runtime(log, [refund], idle=QUICK, policy=policy)
        DESK.begin(first.host, refund, 1)
        off = first.events.on(TurnParked, lambda event: told.append(event.parked))
        with assigned(first, {**ACTORS, "support": support}):
            async with running(first):
                await until(lambda: len(told) == 1)
        # Asked as often as the policy says, then parked: in the log, and told.
        assert len(calls) == 2 and first.parked() == told
        assert told[0]["role"] == "support" and told[0]["keys"] == R1 and told[0]["reason"] == "exhausted" and told[0]["attempts"] == 2 and told[0]["error"] == "Flaky"
        # The operator is told in the log of the program as well, with the role by its name.
        assert [record.getMessage().split(" {")[0] for record in caplog.records] == ["PARKED Refund/support"]
        # A listener is told until it is taken away.
        assert off() is True and first.events.listeners(TurnParked) == []

    # A runtime that begins on the log does not ask the turn, and tells the operator of it again; a listener may be a coroutine function.
    later: list[Parked] = []

    async def tell(event: TurnParked) -> None:
        later.append(event.parked)

    with SqliteLog.open(path) as log:
        second = Runtime(log, [refund], idle=QUICK, policy=policy)
        second.events.on(TurnParked, tell)
        with assigned(second, {**ACTORS, "support": support}):
            async with running(second):
                await until(lambda: len(later) == 1)
                await asyncio.sleep(0.05)
            assert len(calls) == 2 and later == told
            # Released while it does not run: the host writes it, and the turn is asked when it next runs.
            assert second.release("Refund/support", {"returnId": "R-9"}) is False
            assert second.release("Refund/support", R1) is True and second.parked() == [] and second.release("Refund/support", R1) is False
            with pytest.raises(UnknownRoleError):
                second.release("Refund/nobody", R1)
            async with running(second):
                await until(lambda: len(later) == 2)
                assert len(calls) == 4
                # Released while it runs, when what was wrong is mended: asked at once, as a turn that did not fail before.
                mended = True
                assert second.release("Refund/support", R1) is True
                await until(lambda: done(refund, log) == ["R-1"])
            assert second.parked() == [] and len(calls) == 4


async def test_runtime_8_an_error_that_the_policy_does_not_name_ends_the_run_and_is_raised(log: SqliteLog, refund: Protocol) -> None:
    def broken(turn: Turn) -> Any:
        raise RuntimeError("a fault of the program")

    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,)))
    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, {**ACTORS, "support": broken}):
        with pytest.raises(RuntimeError, match="a fault of the program"):
            async with asyncio.timeout(5):
                await runtime.run()
        # Nothing was written for it, nothing is parked, and the runtime can run again.
        assert runtime.dispatcher is None and runtime.parked() == [] and sent(log) == [("customer", "RequestReturn", "R-1")]
    with assigned(runtime, ACTORS):
        async with running(runtime):
            await until(lambda: done(refund, log) == ["R-1"])


async def test_runtime_9_each_ask_is_one_step_that_a_subclass_changes_and_a_line_by_default(log: SqliteLog, refund: Protocol, caplog: pytest.LogCaptureFixture) -> None:
    calls: list[int] = []

    def support(turn: Turn) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise Flaky("the endpoint is down")
        given: Any = ACTORS["support"](turn)
        if len(calls) == 2 and given is not None:
            # What the engine does not accept: a value that the message supplies is left out.
            return {**given, "out": {"decision": "approved"}}
        return given

    runtime = Kept(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=2, delay=0.01))
    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, {**ACTORS, "support": support}), caplog.at_level(logging.INFO, logger="tinderbox.runtime.runtime"):
        async with running(runtime):
            await until(lambda: len(runtime.asks) == 2)
    # The step has each ask, as the dispatcher gives it.
    assert [(asked["role"], asked["attempt"], asked["failed"] is not None, asked["submitted"] is not None) for asked in runtime.asks] == [
        ("support", 1, True, False),
        ("support", 2, False, True),
    ]
    said = [(record.levelname, record.getMessage()) for record in caplog.records]
    assert said[0] == ("WARNING", 'Refund/support {"returnId": "R-1"} failed on attempt 1 (Flaky: the endpoint is down): retrying in 0.01s')
    assert said[1][0] == "WARNING" and said[1][1].startswith('Refund/support {"returnId": "R-1"} returned a transaction rejected by the engine: ')

    # A message that is sent is a line, and a turn that is parked is said to be.
    caplog.clear()
    DESK.begin(runtime.host, refund, 2)

    def fails(turn: Turn) -> Any:
        raise Flaky("still down")

    with assigned(runtime, {"customer": ACTORS["customer"], "carrier": ACTORS["carrier"], "support": fails}), caplog.at_level(logging.INFO, logger="tinderbox.runtime.runtime"):
        async with running(runtime):
            await until(lambda: len(runtime.parked()) == 2)
    said = [(record.levelname, record.getMessage()) for record in caplog.records]
    assert ("WARNING", 'Refund/support {"returnId": "R-2"} failed on attempt 2 (Flaky: still down): parked') in said
    assert any(level == "ERROR" and line.startswith("PARKED Refund/support ") for level, line in said)


async def test_runtime_10_from_a_shell_the_parked_turns_of_a_deployment_that_does_not_run(tmp_path: Path, refund: Protocol, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "desk.sqlite"

    def fails(turn: Turn) -> Any:
        raise Flaky("the endpoint is down")

    with SqliteLog.create(path) as log:
        runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=1))
        DESK.begin(runtime.host, refund, 1)
        with assigned(runtime, {**ACTORS, "support": fails}):
            async with running(runtime):
                await until(lambda: len(runtime.parked()) == 1)
    arguments = [str(path), str(DOCUMENT)]
    assert main(["parked", *arguments]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1 and lines[0]["role"] == "Refund/support" and lines[0]["keys"] == R1 and lines[0]["why"] == "the endpoint is down"
    for more, said in (
        (["Refund/support", '{"returnId": "R-9"}'], "no turn of 'Refund/support' is parked for"),
        (["Refund/support", "[1]"], "ValueError: the keys are a JSON object"),
        (["Refund/nobody", '{"returnId": "R-1"}'], "UnknownRoleError"),
    ):
        assert main(["release", *arguments, *more]) == 1 and said in capsys.readouterr().err
    assert main(["release", *arguments, "Refund/support", '{"returnId": "R-1"}']) == 0 and capsys.readouterr().out == 'released Refund/support {"returnId": "R-1"}\n'
    assert main(["parked", *arguments]) == 0 and capsys.readouterr().out == ""
    assert main(["parked", str(tmp_path / "nowhere.sqlite"), str(DOCUMENT)]) == 1 and "FileNotFoundError" in capsys.readouterr().err
    # The turn that was released is asked when the deployment next starts.
    with SqliteLog.open(path) as log:
        runtime = Runtime(log, [refund], idle=QUICK)
        with assigned(runtime, ACTORS):
            async with running(runtime):
                await until(lambda: done(refund, log) == ["R-1"])

    # With the state file of the deployment: the parked turns are read from it, and a release is written to it.
    path, at = tmp_path / "other.sqlite", tmp_path / "other.state"
    with SqliteLog.create(path) as log, SqliteState.create(at) as state:
        runtime = Runtime(log, [refund], state=state, idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=1))
        DESK.begin(runtime.host, refund, 1)
        with assigned(runtime, {**ACTORS, "support": fails}):
            async with running(runtime):
                await until(lambda: len(runtime.parked()) == 1)
        end = log.end()
    with_state = [str(path), str(DOCUMENT), "--state", str(at)]
    assert main(["parked", *with_state]) == 0 and json.loads(capsys.readouterr().out)["role"] == "Refund/support"
    assert main(["release", *with_state, "Refund/support", '{"returnId": "R-1"}']) == 0 and "released" in capsys.readouterr().out
    with SqliteLog.open(path) as log, SqliteState.open(at) as state:
        mark = state.mark()
        assert log.end() == end + 1 and mark is not None and mark.offset == end + 1 and state.parked() == []
    # A state that is of another log is said: here, of a log that is shorter than the state is.
    with SqliteLog.create(tmp_path / "short.sqlite") as short:
        DESK.begin(Runtime(short, [refund]).host, refund, 1)
    assert main(["parked", str(tmp_path / "short.sqlite"), str(DOCUMENT), "--state", str(at)]) == 1 and "StateMismatchError" in capsys.readouterr().err
    assert main(["parked", *with_state[:2], "--state", str(tmp_path / "nowhere.state")]) == 1 and "FileNotFoundError" in capsys.readouterr().err


async def test_offer_1_tools_are_offered_to_roles_until_the_block_is_left(log: SqliteLog, refund: Protocol) -> None:
    toolsets = Toolsets(Runtime(log, [refund], idle=QUICK))
    reads: FunctionToolset[TurnContext] = FunctionToolset()
    more: FunctionToolset[TurnContext] = FunctionToolset()
    assert toolsets.of("Refund/support") == []
    with toolsets.offer(["Refund/support", "Refund/finance", "Refund/support"], reads):
        with toolsets.offer(["Refund/support"], more):
            # In the order of the offers; a role that is named twice is offered it once.
            assert toolsets.of("Refund/support") == [reads, more] and toolsets.of("Refund/finance") == [reads] and toolsets.of("Refund/carrier") == []
        assert toolsets.of("Refund/support") == [reads]
        # A role that the runtime does not have: refused, and then nothing is offered to the others that were named.
        with pytest.raises(UnknownRoleError):
            with toolsets.offer(["Refund/carrier", "Refund/nobody"], more):
                pass
        assert toolsets.of("Refund/carrier") == []
    assert toolsets.of("Refund/support") == [] and toolsets.of("Refund/finance") == []
    with pytest.raises(UnknownRoleError):
        toolsets.of("Refund/nobody")


TWO = """roleType User
protocol First {
  roles { asker: Agent; answerer: Agent; }
  bindings { id: String @key; answer: String; }
  messages { asker -> answerer.Ask { out id; } answerer -> asker.Answer { in id; out answer; } }
}
protocol Second {
  roles { asker: Agent; answerer: Agent; }
  bindings { id: String @key; answer: String; }
  messages { asker -> answerer.Ask { out id; } answerer -> asker.Answer { in id; out answer; } }
}
"""


def test_runtime_11_from_a_shell_the_protocol_document_of_a_charter_with_its_verdict(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    charter = tmp_path / "refund.charter"
    charter.write_text((DOCUMENT.parent / "refund.charter").read_text(encoding="utf-8"), encoding="utf-8")
    # The document is written beside the charter, by the charter's name: what the example has, to the byte.
    assert main(["compile", str(charter)]) == 0
    made = tmp_path / "refund.protocol.json"
    assert made.read_bytes() == DOCUMENT.read_bytes()
    captured = capsys.readouterr()
    assert captured.out == f"wrote {made}: Refund, {json.loads(made.read_text())['head']['hash']}\n" and captured.err == ""

    # A safe protocol whose completion verdict is not 'proved' still writes the document and warns on stderr.
    unclosed = tmp_path / "unclosed.charter"
    unclosed.write_text(
        "protocol Unclosed {\n"
        "  roles { a: Agent; b: Agent; }\n"
        "  bindings { id: String @key; r: String @key; done: String; note: String @private; }\n"
        "  messages {\n"
        "    a -> b.Start { out id; }\n"
        "    b -> a.Step { in id; out r; out note; nil done; }\n"
        "    b -> a.End { in id; out done; }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert main(["compile", str(unclosed)]) == 0
    warned = capsys.readouterr()
    assert warned.out.startswith(f"wrote {tmp_path / 'unclosed.protocol.json'}: Unclosed, ")
    assert "warning: completion verdict is 'refuted'" in warned.err
    # It is what a deployment loads: the verdict in it shows the protocol safe, with the budget that the search had.
    verdict, = json.loads(made.read_text())["head"]["verdicts"]
    assert load_protocol(made).name == "Refund" and verdict["safe"]["shown"] is True and verdict["budget"] == BUDGET == 3000
    # Somewhere else, and with the protocol named.
    assert main(["compile", str(charter), "--out", str(tmp_path / "other.json"), "--protocol", "Refund", "--budget", "4000"]) == 0
    assert json.loads((tmp_path / "other.json").read_text())["head"]["verdicts"][0]["budget"] == 4000 and (tmp_path / "other.json").read_text().endswith("}\n")

    # A charter with two protocols gives the one that is named, and none when none is.
    both = tmp_path / "two.charter"
    both.write_text(TWO, encoding="utf-8")
    capsys.readouterr()
    assert main(["compile", str(both)]) == 1 and capsys.readouterr().err == "ProtocolNotFoundError: the charter has 2 protocols (First, Second): name one\n"
    assert main(["compile", str(both), "--protocol", "Third"]) == 1 and capsys.readouterr().err == "ProtocolNotFoundError: the charter has no protocol 'Third': it has First, Second\n"
    assert main(["compile", str(both), "--protocol", "Second"]) == 0 and load_protocol(tmp_path / "two.protocol.json").name == "Second"
    assert compile_protocol(TWO, "First")["body"]["name"] == "First"
    with pytest.raises(ProtocolNotFoundError):
        compile_protocol(TWO)

    # A protocol that the verifier does not show safe within its budget is refused, with what it found, and nothing is written.
    capsys.readouterr()
    assert main(["compile", str(charter), "--out", str(tmp_path / "unsafe.json"), "--budget", "1"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("UnsafeProtocolError: the protocol 'Refund' is not shown safe with a budget of 1: Safety: ") and "budget of 1" in said and not (tmp_path / "unsafe.json").exists()
    with pytest.raises(UnsafeProtocolError):
        compile_protocol(charter.read_text(encoding="utf-8"), budget=1)
    # What is no charter is said in the compiler's words, with the rule; and a file that is not there.
    (tmp_path / "bad.charter").write_text("hello", encoding="utf-8")
    assert main(["compile", str(tmp_path / "bad.charter")]) == 1 and capsys.readouterr().err.startswith("CharterError: CHA-1 at line 1, column 1")
    assert main(["compile", str(tmp_path / "nowhere.charter")]) == 1 and "FileNotFoundError" in capsys.readouterr().err
    assert not (tmp_path / "bad.protocol.json").exists()


async def test_runtime_12_the_runtime_fires_its_events_and_a_listener_can_be_around_each_ask(tmp_path: Path, log: SqliteLog, refund: Protocol) -> None:
    # A listener of ``Dispatching`` is around each ask of each actor: it sees the role and the turn, and what the actor gives.
    runtime = Kept(log, [refund], idle=QUICK)
    around: list[tuple[str, str | None]] = []
    ended: list[DispatchResult] = []

    async def watches(asking: Dispatching, next: Next) -> Any:
        assert asking.turn["role"] == asking.role.split("/")[1]
        given = await next()
        around.append((asking.role, None if given is None else given["message"]))
        return given

    runtime.events.on(Dispatching, watches)
    runtime.events.on(DispatchFinished, lambda event: ended.append(event.result))
    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, ACTORS):
        async with running(runtime):
            await until(lambda: done(refund, log) == ["R-1"])
    assert ("Refund/support", "Approve") in around and len(around) == len(runtime.asks)
    # What came of each ask is an event too, the same that the runtime's own step is handed.
    assert ended == runtime.asks
    # The messages are the ones that the actors gave: a listener that goes on changes nothing.
    plain = [(role, message) for role, message, _ in sent(log)]

    with SqliteLog.create(tmp_path / "plain.sqlite") as other:
        without = Runtime(other, [refund], idle=QUICK)
        DESK.begin(without.host, refund, 1)
        with assigned(without, ACTORS):
            async with running(without):
                await until(lambda: done(refund, other) == ["R-1"])
        assert [(role, message) for role, message, _ in sent(other)] == plain

    # A listener that does not go on keeps the actor from being asked: nothing is sent for that role, and the return stops there.
    with SqliteLog.create(tmp_path / "kept.sqlite") as third:
        held = Kept(third, [refund], idle=QUICK)
        called: list[str] = []

        def carrier(turn: Turn) -> Any:
            called.append("carrier")
            return ACTORS["carrier"](turn)

        def keeps(asking: Dispatching, next: Next) -> Any:
            return None if asking.role == "Refund/carrier" else next()

        held.events.on(Dispatching, keeps)
        DESK.begin(held.host, refund, 1)
        with assigned(held, {**ACTORS, "carrier": carrier}):
            async with running(held):
                await until(lambda: any(asked["role"] == "carrier" for asked in held.asks))
                await asyncio.sleep(0.05)
        assert called == [] and not any(role == "carrier" for role, _, _ in sent(third)) and done(refund, third) == []
        assert [asked["submitted"] for asked in held.asks if asked["role"] == "carrier"] == [None]

    # A listener that hands another turn on: the actor is asked with that one.
    with SqliteLog.create(tmp_path / "marked.sqlite") as fifth:
        marking = Runtime(fifth, [refund], idle=QUICK)
        marked: list[bool] = []

        def support(turn: Turn) -> Any:
            marked.append(bool(turn.get("marked")))
            return ACTORS["support"](turn)

        async def marks(asking: Dispatching, next: Next) -> Any:
            changed: Any = {**asking.turn, "marked": True}
            return await next(replace(asking, turn=changed))

        marking.events.on(Dispatching, marks)
        DESK.begin(marking.host, refund, 1)
        with assigned(marking, {**ACTORS, "support": support}):
            async with running(marking):
                await until(lambda: done(refund, fifth) == ["R-1"])
        assert marked != [] and all(marked)

    # A listener that answers in the actor's place: the actor that the role was given is not asked, and the message is the listener's.
    with SqliteLog.create(tmp_path / "instead.sqlite") as fourth:
        swapped = Runtime(fourth, [refund], idle=QUICK)

        def never(turn: Turn) -> Any:
            raise AssertionError("the actor of support is not asked")

        swapped.events.on(Dispatching, lambda asking, next: ACTORS["support"](asking.turn) if asking.role == "Refund/support" else next())
        DESK.begin(swapped.host, refund, 1)
        with assigned(swapped, {**ACTORS, "support": never}):
            async with running(swapped):
                await until(lambda: done(refund, fourth) == ["R-1"])
        assert [(role, message) for role, message, _ in sent(fourth)] == plain


def shoes(shoe: str = "trail") -> str:
    """How many pairs of a shoe are in stock."""
    return f"7 pairs of {shoe}"


async def test_runtime_13_a_listener_can_be_around_a_request_of_an_agent_to_its_model_and_around_a_tool_that_it_calls(tmp_path: Path, refund: Protocol) -> None:
    async def run(name: str, listen: Any) -> tuple[Support, Runtime, list[tuple[str, str, str]]]:
        """The desk with an agent at support, whose capability fires on
        the runtime's events; *listen* puts the listeners of a case on."""
        with SqliteLog.create(tmp_path / f"{name}.sqlite") as log:
            runtime, model = Runtime(log, [refund], idle=QUICK), Support()
            listen(runtime.events)
            agent = AgentActor(refund, model.model, tools=[shoes], capabilities=[RuntimeEventsCapability(runtime.events)])
            DESK.begin(runtime.host, refund, 1)
            with assigned(runtime, {**ACTORS, "support": agent}):
                async with running(runtime):
                    await until(lambda: done(refund, log) == ["R-1"])
            return model, runtime, sent(log)

    # With nobody listening the agent works as it does with no capability at all.
    plain, _, messages = await run("plain", lambda events: None)
    assert ("shoes", "7 pairs of trail") in plain.returned and ("support", "Approve", "R-1") in messages

    # A listener that goes on sees each request and each tool, with the turn, and what came back.
    seen: list[Any] = []

    def watching(events: Events) -> None:
        async def request(requesting: ModelRequesting, next: Next) -> Any:
            response = await next()
            seen.append(("request", requesting.turn["role"], len(requesting.request.messages), type(response).__name__))
            return response

        async def tool(calling: ToolCalling, next: Next) -> Any:
            given = await next()
            seen.append(("tool", calling.turn["role"], calling.tool, calling.call, dict(calling.arguments), given))
            return given

        events.on(ModelRequesting, request)
        events.on(ToolCalling, tool)

    watched, _, same = await run("watched", watching)
    assert same == messages and watched.returned == plain.returned
    # The arguments are as the tool's schema took them: what the model left out is there as the tool has it.
    assert ("tool", "support", "shoes", "call-0", {"shoe": "trail"}, "7 pairs of trail") in seen
    requests = [one for one in seen if one[0] == "request"]
    assert len(requests) == len(watched.tools) and all(one[1] == "support" and one[3] == "ModelResponse" for one in requests)

    # A listener that hands other arguments on: the tool runs with those.
    def other_shoe(events: Events) -> None:
        events.on(ToolCalling, lambda calling, next: next(replace(calling, arguments={"shoe": "road"})))

    changed, _, _ = await run("changed", other_shoe)
    assert ("shoes", "7 pairs of road") in changed.returned and ("shoes", "7 pairs of trail") not in changed.returned

    # A listener that does not go on answers in the tool's place: the tool does not run, and the model is told what the listener said.
    def not_allowed(events: Events) -> None:
        events.on(ToolCalling, lambda calling, next: "this tool is not allowed here")

    kept, _, still = await run("kept", not_allowed)
    assert ("shoes", "this tool is not allowed here") in kept.returned and ("support", "Approve", "R-1") in still

    # A listener that hands another request on: the model is asked with that one.
    def says_more(events: Events) -> None:
        def request(requesting: ModelRequesting, next: Next) -> Any:
            more = copy.copy(requesting.request)
            more.messages = [*more.messages, ModelRequest(parts=[UserPromptPart("AND ONE THING MORE")])]
            return next(replace(requesting, request=more))

        events.on(ModelRequesting, request)

    told_more, _, _ = await run("more", says_more)
    assert "AND ONE THING MORE" in told_more.said and "AND ONE THING MORE" not in plain.said

    # A listener that answers in the model's place while the agent works: the model is asked for its decisions alone.
    def works_itself(events: Events) -> None:
        def request(requesting: ModelRequesting, next: Next) -> Any:
            if requesting.request.model_request_parameters.output_object is None:
                return ModelResponse(parts=[TextPart("I read nothing.")])
            return next()

        events.on(ModelRequesting, request)

    instead, _, done_too = await run("instead", works_itself)
    assert instead.returned == [] and ("support", "Approve", "R-1") in done_too and len(instead.tools) < len(plain.tools)


# -- each ask is a task of its own -----------------------------------------------------

FAN = """
protocol Fan {
  roles { a: Agent; b: Agent; c: Agent; }
  bindings { id: String @key; q: String; r: String; x: String; y: String; }
  messages {
    a -> b.AskB { out id; out q; }
    a -> c.AskC { in id; out r; }
    b -> a.SayB { in id; in q; out x; }
    c -> a.SayC { in id; in r; out y; }
  }
}
"""
"""A protocol in which two roles of one enactment can each send at the same time."""

PING = """
protocol Ping {
  roles { a: Agent; b: Agent; }
  bindings { id: String @key; n: Integer @key; hello: String; note: String; }
  messages {
    a -> b.Open { out id; out hello; }
    a -> b.Ping { in id; out n; out note; }
  }
}
"""
"""A protocol in which a role can always send again."""


def compiled(charter: str, name: str) -> Protocol:
    return ProtocolDocument.from_json(Charters().documents(charter)[name]).protocol


def named(turn: Turn, message: str) -> Any:
    return next(template for template in turn["templates"] if template["message"] == message)


def of(turn: Turn) -> str:
    """The return that *turn* is of."""
    name: str = turn["templates"][0]["keys"]["returnId"]
    return name


def messages(log: SqliteLog) -> list[str]:
    """The name of each message that a role sent, in the order of the log."""
    return [kept.value["message"]["message"] for kept in log.read(0, 10_000) if kept.value["form"] == "host.entry/1" and kept.value["kind"] == "sent"]


async def test_runtime_14_each_ask_is_a_task_of_its_own_and_the_runtime_has_no_limit(tmp_path: Path, log: SqliteLog, refund: Protocol) -> None:
    entered: list[str] = []
    go = asyncio.Event()

    async def support(turn: Turn) -> Any:
        entered.append(of(turn))
        await go.wait()
        return ACTORS["support"](turn)

    # Twelve enactments of one role.  Support is asked for each, in the order in which the turns became due, and
    # every ask is open while none has answered: the runtime has no limit of its own.
    runtime = Runtime(log, [refund], idle=QUICK)
    DESK.begin(runtime.host, refund, 12)
    with assigned(runtime, {**ACTORS, "support": support}):
        async with running(runtime):
            await until(lambda: len(entered) == 12)
            assert entered == [f"R-{number}" for number in range(1, 13)]
            assert len(runtime.active_dispatches()) == 12 and all(ask["begun"] for ask in runtime.active_dispatches())
            assert messages(log) == ["RequestReturn"] * 12
            go.set()
            await until(lambda: len(done(refund, log)) == 12)

    # Two roles of one enactment: ``b`` and ``c`` can each answer ``a``, and both are asked while neither has answered.
    fan = compiled(FAN, "Fan")
    working: list[str] = []
    release = asyncio.Event()

    def waits(role: str, binding: str) -> Any:
        async def actor(turn: Turn) -> Any:
            working.append(role)
            await release.wait()
            return Engine.fill(turn["templates"][0], {binding: "said"})

        return actor

    with SqliteLog.create(tmp_path / "fan.sqlite") as other:
        both = Runtime(other, [fan], idle=QUICK)
        with both.assign("Fan/b", waits("b", "x")), both.assign("Fan/c", waits("c", "y")):
            async with running(both):
                opening = both.host.opening(fan.content_hash, "a")
                assert opening is not None
                both.host.submit("a", Engine.fill(opening["templates"][0], {"id": "f-1", "q": "?"}))
                (turn,) = both.host.turns(fan.content_hash, "a")
                both.host.submit("a", Engine.fill(named(turn, "AskC"), {"r": "!"}))
                await until(lambda: len(working) == 2)
                assert working == ["b", "c"] and [(ask["role"], ask["keys"], ask["begun"]) for ask in both.active_dispatches()] == [("Fan/b", {"id": "f-1"}, True), ("Fan/c", {"id": "f-1"}, True)]
                release.set()
                await until(lambda: sorted(messages(other)) == ["AskB", "AskC", "SayB", "SayC"])


async def test_runtime_15_blocking_listener_holds_one_dispatch(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK)
    gate = asyncio.Event()
    held: list[str] = []

    async def holds(asking: Dispatching, next: Next) -> Any:
        if asking.role == "Refund/support" and of(asking.turn) == "R-1" and not gate.is_set():
            held.append("R-1")
            await gate.wait()
        return await next()

    runtime.events.on(Dispatching, holds)
    DESK.begin(runtime.host, refund, 4)
    with assigned(runtime, ACTORS):
        async with running(runtime):
            # The first return's ask of support waits in the listener.  The three other returns run to their ends meanwhile.
            await until(lambda: done(refund, log) == ["R-2", "R-3", "R-4"] and len(runtime.active_dispatches()) == 1)
            assert held == ["R-1"] and [message for _, message, name in sent(log) if name == "R-1"] == ["RequestReturn"]
            (waiting,) = runtime.active_dispatches()
            assert (waiting["role"], waiting["keys"], waiting["attempt"], waiting["begun"]) == ("Refund/support", R1, 1, False)
            gate.set()
            await until(lambda: done(refund, log) == ["R-1", "R-2", "R-3", "R-4"])


async def test_runtime_16_a_stop_cancels_each_ask_whose_actor_has_not_begun_and_waits_for_each_whose_actor_works(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    entered, go = asyncio.Event(), asyncio.Event()
    holding = True
    cut: list[str] = []

    async def holds(asking: Dispatching, next: Next) -> Any:
        if holding and asking.role == "Refund/support" and of(asking.turn) == "R-2":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cut.append("R-2")
                raise
        return await next()

    async def support(turn: Turn) -> Any:
        entered.set()
        await go.wait()
        return ACTORS["support"](turn)

    runtime.events.on(Dispatching, holds)
    # A listener that goes on from a task that it made: the actor has begun all the same.
    runtime.events.on(Dispatching, lambda asking, next: asyncio.ensure_future(next()))
    DESK.begin(runtime.host, refund, 2)
    with assigned(runtime, {**ACTORS, "support": support}):
        task = asyncio.create_task(runtime.run())
        await until(lambda: entered.is_set() and len(runtime.active_dispatches()) == 2)
        assert [(ask["keys"]["returnId"], ask["begun"]) for ask in runtime.active_dispatches()] == [("R-1", True), ("R-2", False)]
        runtime.stop()
        await asyncio.sleep(0.05)
        # The ask that waited in the listener is cancelled at once.  The run waits for the ask whose actor works.
        assert cut == ["R-2"] and not task.done() and [ask["keys"] for ask in runtime.active_dispatches()] == [R1]
        go.set()
        async with asyncio.timeout(5):
            await task
        # The message of the ask that worked is in the log.  Nothing is written for the one that was cancelled, and
        # nobody was asked after the stop: the customer can ship now, and was not asked to.
        assert task.exception() is None and runtime.active_dispatches() == []
        assert sent(log) == [("customer", "RequestReturn", "R-1"), ("customer", "RequestReturn", "R-2"), ("support", "Approve", "R-1")]

    # The turn of the cancelled ask is owed: the next run asks it.
    holding = False
    with assigned(runtime, ACTORS):
        async with running(runtime):
            await until(lambda: done(refund, log) == ["R-1", "R-2"])


async def test_runtime_17_a_fault_that_nobody_takes_ends_the_run_and_the_other_open_asks_are_cancelled(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,)))
    holding = True
    working = asyncio.Event()
    cut: list[str] = []

    async def holds(asking: Dispatching, next: Next) -> Any:
        if holding and asking.role == "Refund/support" and of(asking.turn) == "R-3":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cut.append("R-3, held")
                raise
        return await next()

    async def support(turn: Turn) -> Any:
        if of(turn) == "R-1":
            # The fault comes when the two other asks are open: one whose actor works, and one that a listener holds.
            await until(lambda: working.is_set() and len(runtime.active_dispatches()) == 3)
            raise RuntimeError("a fault of the program")
        working.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cut.append(f"{of(turn)}, at work")
            raise

    runtime.events.on(Dispatching, holds)
    DESK.begin(runtime.host, refund, 3)
    with assigned(runtime, {**ACTORS, "support": support}):
        with pytest.raises(RuntimeError, match="a fault of the program"):
            async with asyncio.timeout(5):
                await runtime.run()
        # Both other asks were cancelled.  Nothing was written for any of the three, and nothing is parked.
        assert sorted(cut) == ["R-2, at work", "R-3, held"]
        assert runtime.dispatcher is None and runtime.active_dispatches() == [] and runtime.parked() == []
        assert messages(log) == ["RequestReturn"] * 3

    # Each of the three turns is owed, and the runtime can run again.
    holding = False
    with assigned(runtime, ACTORS):
        async with running(runtime):
            await until(lambda: done(refund, log) == ["R-1", "R-2", "R-3"])

    # An error of the runtime's own step for an ask ends the run in the same way: the message of that ask is in the log.
    class Strict(Runtime):
        def on_dispatch(self, result: DispatchResult) -> None:
            if result["role"] == "payments":
                raise LookupError("no ledger for the refund")

    strict = Strict(log, [refund], idle=QUICK)
    DESK.begin(strict.host, refund, 4)
    with assigned(strict, ACTORS):
        with pytest.raises(LookupError, match="no ledger for the refund"):
            async with asyncio.timeout(5):
                await strict.run()
    assert ("payments", "Refunded", "R-4") in sent(log) and strict.active_dispatches() == []


async def test_runtime_18_open_names_each_open_ask_with_its_lane_its_attempt_since_when_and_whether_its_actor_has_begun(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=3, delay=0.01))
    assert runtime.active_dispatches() == []
    go = asyncio.Event()
    failed: list[str] = []

    async def holds(asking: Dispatching, next: Next) -> Any:
        if asking.role == "Refund/support" and of(asking.turn) == "R-2":
            await go.wait()
        return await next()

    async def support(turn: Turn) -> Any:
        if of(turn) == "R-3" and len(failed) == 0:
            failed.append("R-3")
            raise Flaky("once")
        await go.wait()
        return ACTORS["support"](turn)

    runtime.events.on(Dispatching, holds)
    DESK.begin(runtime.host, refund, 3)
    began = time.time()
    with assigned(runtime, {**ACTORS, "support": support}):
        async with running(runtime):
            # One ask whose actor works, one that a listener holds, and the second ask of a turn that failed once.
            def lanes() -> list[tuple[str, str, int, bool]]:
                return [(ask["role"], ask["keys"]["returnId"], ask["attempt"], ask["begun"]) for ask in runtime.active_dispatches()]

            await until(lambda: lanes() == [("Refund/support", "R-1", 1, True), ("Refund/support", "R-2", 1, False), ("Refund/support", "R-3", 2, True)])
            assert all(began <= ask["since"] <= time.time() and sorted(ask) == ["attempt", "begun", "keys", "role", "since"] for ask in runtime.active_dispatches())
            go.set()
            await until(lambda: done(refund, log) == ["R-1", "R-2", "R-3"] and runtime.active_dispatches() == [])
    assert runtime.active_dispatches() == []


async def test_runtime_19_a_message_that_an_ask_gives_after_its_record_changed_is_checked_by_the_engine_as_any_other(tmp_path: Path) -> None:
    ping = compiled(PING, "Ping")
    entered, go = asyncio.Event(), asyncio.Event()
    seen: list[int] = []

    async def a(turn: Turn) -> Any:
        """Sends the ping after those that its record has, up to the second."""
        rounds = sum(1 for cell in turn["record"]["cells"] if "n" in cell["keys"])
        seen.append(rounds)
        if len(seen) == 1:
            entered.set()
            await go.wait()
        return None if rounds >= 2 else Engine.fill(named(turn, "Ping"), {"n": rounds + 1, "note": f"ping {rounds + 1}"})

    with SqliteLog.create(tmp_path / "ping.sqlite") as log:
        runtime = Kept(log, [ping], idle=QUICK)
        opening = runtime.host.opening(ping.content_hash, "a")
        assert opening is not None
        runtime.host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
        with runtime.assign("Ping/a", a):
            async with running(runtime):
                await entered.wait()
                # While the ask is open, somebody else sends the first ping for the role: its record changes.
                (turn,) = runtime.host.turns(ping.content_hash, "a")
                assert runtime.host.submit("a", Engine.fill(named(turn, "Ping"), {"n": 1, "note": "by hand"}))["outcome"]["outcome"] == "accepted"
                go.set()
                await until(lambda: len(runtime.asks) == 3)
        first, second, third = runtime.asks
        # The ask gave the first ping, from the record as it was.  The engine does not accept it a second time.
        assert first["submitted"] is not None and first["submitted"]["outcome"]["outcome"] == "refused" and first["submitted"]["offset"] is None
        # The role is asked once more, for the record as it is now, and what it gives then is accepted.
        assert seen == [0, 1, 2] and second["submitted"] is not None and second["submitted"]["outcome"]["outcome"] == "accepted" and third["submitted"] is None
        notes = [kept.value["message"]["out"]["note"] for kept in log.read(0, 100) if kept.value["kind"] == "sent" and kept.value["message"]["message"] == "Ping"]
        assert notes == ["by hand", "ping 2"]
