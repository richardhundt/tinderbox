"""What the agents of a runtime did, kept by turn (``docs/trajectory.md``,
TRAJ-7 to TRAJ-11).  No test reaches a model: the agent of a deployment
has the model of ``runtime_data``, and an actor of a test tells the
runtime of what it does as an agent's would.  The recorder listens to
the runtime's events."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Iterator, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import runtime_data
from charter.model.protocol import Protocol
from runtime_data import DESK, ACTORS, QUICK, Flaky, Support, done, assigned, until

from tinderbox.host import DispatchResult, RetryPolicy, Turn
from firebox import Entry, Kernel, NotActive, plugins
from tinderbox.log import Log, SqliteLog
from tinderbox.runtime import AgentEvent, DispatchFinished, Recorder, Runtime, UnknownRoleError
from tinderbox.trajectory import SqliteTrajectories, TurnName

R1 = {"returnId": "R-1"}
ROLES = ("customer", "carrier", "payments", "finance")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteTrajectories]:
    with SqliteTrajectories.create(tmp_path / "trajectories.sqlite") as made:
        yield made


def kinds(events: list[Any]) -> list[str]:
    return [kept.event["type"] for kept in events]


def custom(name: str, value: Any = None) -> dict[str, Any]:
    return {"type": "CUSTOM", "name": name, "value": value}


def telling(runtime: Runtime, actor: Any, *events: Mapping[str, Any]) -> Any:
    """*actor*, which tells the runtime of *events* first, as the actor
    of an agent does."""

    async def told(turn: Turn) -> Any:
        for event in events:
            await runtime.emit_agent_event(turn, event)
        return actor(turn)

    return told


def deployment(*more: Entry, trajectory: dict[str, Any] | None = None) -> list[Entry]:
    """The returns desk with an agent at support, a tool for it, and the
    trajectories in a file."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "desk.state"}),
        Entry(id="runtime", name="runtime_data:QuickRuntime", config={"protocols": [str(runtime_data.DOCUMENT)]}),
        *(Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"runtime_data:{role}"}) for role in ROLES),
        Entry(id="support", name="runtime_data:ScriptedSupport", config={"role": "Refund/support", "model": {"name": "scripted"}}),
        Entry(id="stock", name="runtime_data:Offers", config={"roles": ["Refund/support"]}),
        Entry(id="trajectory", name="trajectory", config={"file": "desk.trajectories", **(trajectory or {})}),
        *more,
    ]


async def test_traj_7_what_an_agent_did_is_kept_under_its_turn_and_joined_to_the_log(tmp_path: Path) -> None:
    runtime_data.SUPPORT = Support()
    begin = Entry(id="begin", name="runtime_data:Begin", config={"returns": 1})
    async with Kernel(plugins(deployment(begin)), root=tmp_path) as kernel:
        log, runtime, recorder = kernel.get(Log), kernel.get(Runtime), kernel.get(Recorder)
        protocol = runtime.role("Refund/support")[0]
        await until(lambda: done(protocol, log) == ["R-1"])
        # Support was asked twice in the return: it approved, and later it refunded.  Each ask is a run of the one turn.
        approve, refund = recorder.runs("Refund/support", R1)
        assert approve.turn == TurnName(protocol.content_hash, "support", R1) and approve.ended is not None
        assert [kept.event["stepName"] for kept in approve.events if kept.event["type"] == "STEP_STARTED"] == ["work", "decide"]
        assert kinds(approve.events)[0] == "RUN_STARTED" and kinds(approve.events)[-1] == "RUN_FINISHED"
        # What the tool gave is there, as the agent read it.
        [result] = [kept.event for kept in approve.events if kept.event["type"] == "TOOL_CALL_RESULT"]
        assert result["content"] == "7 pairs"
        # The run ends with what the log has of the ask: the entry that caused it, which ask it was, and where its message is.
        entries = {kept.offset: kept.value for kept in log.read(0, 1000)}
        for run, message in ((approve, "Approve"), (refund, "Refund")):
            outcome = run.outcome
            assert outcome is not None and outcome["attempt"] == 1 and outcome["message"] == message
            sent = entries[outcome["offset"]]
            assert (sent["kind"], sent["role"], sent["message"]["message"]) == ("sent", "support", message)
            # The envelope of the message names the same cause; a turn that was there when the deployment began has none.
            assert sent["envelope"] == ({} if outcome["cause"] is None else {"cause": outcome["cause"]})
            assert run.events[-1].event == {"type": "RUN_FINISHED", "threadId": run.turn.thread, "runId": str(run.run), "result": outcome}
        assert refund.outcome is not None and entries[refund.outcome["cause"]]["kind"] == "received"
        # A function at a role tells of nothing, and has no run; a role that the runtime does not have is refused.
        assert recorder.runs("Refund/carrier", R1) == [] and recorder.runs("Refund/support", {"returnId": "R-9"}) == []
        with pytest.raises(UnknownRoleError):
            recorder.runs("Refund/nobody", R1)
    # The plugin closed its file when it was unmounted.
    with pytest.raises(sqlite3.ProgrammingError):
        recorder.store.end()
    # The file stays when the deployment has stopped, with nothing left open.
    with SqliteTrajectories.open(tmp_path / "desk.trajectories") as kept:
        assert [run.ended is not None for run in kept.runs(TurnName(protocol.content_hash, "support", R1))] == [True, True] and kept.cut() == 0


async def test_traj_8_an_ask_that_failed_ends_its_run_as_an_error_and_the_next_ask_is_a_new_run(tmp_path: Path, refund: Protocol, store: SqliteTrajectories) -> None:
    mended = False

    def support(turn: Turn) -> Any:
        if not mended:
            raise Flaky("the endpoint is down")
        return ACTORS["support"](turn)

    with SqliteLog.create(tmp_path / "desk.sqlite") as log:
        runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=2, delay=0.01))
        recorder = Recorder(runtime, store)
        DESK.begin(runtime.host, refund, 1)
        with assigned(runtime, {**ACTORS, "support": telling(runtime, support, custom("tried"))}), recorder.listening(runtime.events):
            task = asyncio.create_task(runtime.run())
            await until(lambda: len(runtime.parked()) == 1 and len(recorder.runs("Refund/support", R1)) >= 2 and recorder.runs("Refund/support", R1)[1].ended is not None)
            # Two asks, two runs: the first is asked again, and the second is parked.
            first, second = recorder.runs("Refund/support", R1)
            assert first.outcome is not None and first.outcome == {"cause": first.outcome["cause"], "attempt": 1, "error": "Flaky", "why": "the endpoint is down", "retry_after": 0.01}
            assert second.outcome is not None and (second.outcome["attempt"], second.outcome["retry_after"]) == (2, None)
            assert kinds(first.events) == ["RUN_STARTED", "CUSTOM", "RUN_ERROR"]
            assert second.events[-1].event == {"type": "RUN_ERROR", "message": "the endpoint is down", "code": "Flaky", "metadata": {"cause": second.outcome["cause"], "attempt": 2, "retry_after": None}}
            assert first.outcome["cause"] == runtime.parked()[0]["cause"]
            # The operator releases the turn, and the ask goes well: a third run, which ends with the message.
            mended = True
            assert runtime.release("Refund/support", R1)
            await until(lambda: len(recorder.runs("Refund/support", R1)) >= 3 and recorder.runs("Refund/support", R1)[2].ended is not None)
            third = recorder.runs("Refund/support", R1)[2]
            assert third.outcome is not None and third.outcome["message"] == "Approve" and third.outcome["attempt"] == 1 and third.outcome["cause"] is None
            runtime.stop()
            async with asyncio.timeout(5):
                await task


async def test_traj_9_a_listener_that_fails_fails_no_turn(tmp_path: Path, refund: Protocol, caplog: pytest.LogCaptureFixture) -> None:
    asks: list[DispatchResult] = []
    heard: list[Mapping[str, Any]] = []

    def broken(did: AgentEvent) -> None:
        raise OSError("the disk is full")

    def broken_end(ended: DispatchFinished) -> None:
        asks.append(ended.result)
        raise OSError("the disk is full")

    with SqliteLog.create(tmp_path / "desk.sqlite") as log, caplog.at_level(logging.ERROR, logger="tinderbox.runtime.runtime"):
        runtime = Runtime(log, [refund], idle=QUICK)
        offs = [runtime.events.on(AgentEvent, broken), runtime.events.on(DispatchFinished, broken_end), runtime.events.on(AgentEvent, lambda did: heard.append(did.event))]
        DESK.begin(runtime.host, refund, 1)
        with assigned(runtime, {**ACTORS, "support": telling(runtime, ACTORS["support"], custom("tried"))}):
            task = asyncio.create_task(runtime.run())
            await until(lambda: done(refund, log) == ["R-1"])
            runtime.stop()
            async with asyncio.timeout(5):
                await task
        # The return ran to its end, the other listener was told, and the program's log has what went wrong.
        assert runtime.parked() == [] and len(asks) > 0 and heard == [custom("tried"), custom("tried")]
        assert "a listener of AgentEvent failed for Refund/support; the turn goes on" in caplog.text and "the disk is full" in caplog.text
        assert "a listener of DispatchFinished failed for Refund/" in caplog.text
        # A listener that was taken away is told no more.
        assert all(off() for off in offs)
        await runtime.emit_agent_event({"protocol": refund.content_hash, "role": "support", "templates": [], "record": {}}, custom("late"))  # type: ignore[typeddict-item]
        assert len(heard) == 2


async def test_traj_10_which_roles_are_kept_how_much_of_a_result_and_for_how_long(tmp_path: Path, refund: Protocol, store: SqliteTrajectories) -> None:
    now = [1000.0]
    result = {"type": "TOOL_CALL_RESULT", "messageId": "m1", "toolCallId": "c1", "content": "0123456789" * 3, "role": "tool"}
    with SqliteLog.create(tmp_path / "desk.sqlite") as log:
        runtime = Runtime(log, [refund], idle=QUICK)
        recorder = Recorder(runtime, store, roles=["Refund/support"], max_result_chars=10, retention=timedelta(days=1), clock=lambda: now[0])
        actors = {**ACTORS, "support": telling(runtime, ACTORS["support"], result), "carrier": telling(runtime, ACTORS["carrier"], custom("carried"))}
        DESK.begin(runtime.host, refund, 1)
        with assigned(runtime, actors), recorder.listening(runtime.events):
            task = asyncio.create_task(runtime.run())
            await until(lambda: done(refund, log) == ["R-1"])
            runtime.stop()
            async with asyncio.timeout(5):
                await task
        # The recorder listened for as long as its block lasted.
        assert runtime.events.listeners(AgentEvent) == [] and runtime.events.listeners(DispatchFinished) == []
        # Only the turns of support are kept, and of what a tool gave only so much, with what was left out.
        assert recorder.runs("Refund/carrier", R1) == [] and len(recorder.runs("Refund/support", R1)) == 2
        [kept, _] = [one.event for run in recorder.runs("Refund/support", R1) for one in run.events if one.event["type"] == "TOOL_CALL_RESULT"]
        assert kept == {**result, "content": "0123456789… (20 more characters are not kept)"}
        # A run is kept for a day after it ended: at the next end of a run, what is older is removed.
        assert recorder.prune() == 0
        now[0] += 86_401.0
        assert recorder.prune() == 2 and recorder.runs("Refund/support", R1) == []
        # A reader that waits is woken by an event, and not only by the end of a run.
        waiting = asyncio.ensure_future(anext(recorder.follow(recorder.start("latest"))))
        await asyncio.sleep(0.01)
        assert not waiting.done()
        turn: Any = {"protocol": refund.content_hash, "role": "support", "templates": [], "record": {"seed": {}, "entry": {"returnId": "R-7"}}}
        recorder.on_agent_event(AgentEvent(turn, custom("working")))
        async with asyncio.timeout(5):
            first = await waiting
        assert first.event["type"] == "RUN_STARTED" and first.turn == TurnName(refund.content_hash, "support", {"returnId": "R-7"})
        # With no time given, everything is kept.
        assert Recorder(runtime, store).prune() == 0
        # What cannot be: a role that the runtime does not have, nothing of a result, and no time at all.
        with pytest.raises(UnknownRoleError, match="there is no role 'Refund/nobody'"):
            Recorder(runtime, store, roles=["Refund/nobody"])
        with pytest.raises(ValueError, match="1 character or more"):
            Recorder(runtime, store, max_result_chars=0)
        with pytest.raises(ValueError, match="for some time, or for ever"):
            Recorder(runtime, store, retention=timedelta(0))


async def test_traj_11_the_plugin_keeps_a_file_beside_the_log_and_ends_what_a_stopped_deployment_left_open(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # A deployment stopped while an agent worked: its file has a run that nobody ended.
    turn = TurnName("sha256:another", "support", R1)
    with SqliteTrajectories.create(tmp_path / "desk.trajectories") as left:
        left.add(turn, custom("working"), at=1.0)
    runtime_data.SUPPORT = Support()
    with caplog.at_level(logging.WARNING, logger="tinderbox.runtime.plugin"):
        async with Kernel(plugins(deployment(trajectory={"roles": ["Refund/support"], "max_result_chars": 3, "retention": {"days": 30}})), root=tmp_path) as kernel:
            recorder = kernel.get(Recorder)
            assert (recorder.roles, recorder.max_result_chars, recorder.retention) == ({"Refund/support"}, 3, timedelta(days=30))
            (cut,) = recorder.store.runs(turn)
            assert cut.outcome is not None and cut.outcome["error"] == "Cut" and "1 runs were open when the deployment last stopped" in caplog.text
    # With nothing but the file, everything is kept and every role.
    (tmp_path / "plain").mkdir()
    async with Kernel(plugins(deployment()), root=tmp_path / "plain") as kernel:
        recorder = kernel.get(Recorder)
        assert (recorder.roles, recorder.max_result_chars, recorder.retention) == (None, None, None) and (tmp_path / "plain" / "desk.trajectories").is_file()
    # A role that the runtime does not have starts nothing.
    (tmp_path / "wrong").mkdir()
    with pytest.raises(NotActive, match="there is no role 'Refund/nobody'"):
        await Kernel(plugins(deployment(trajectory={"roles": ["Refund/nobody"]})), root=tmp_path / "wrong").start(strict=True)
