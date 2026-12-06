"""What the agents did, over HTTP (``docs/trajectory.md``, TRAJ-12 and
TRAJ-13): the returns desk of the turn routes, with the trajectories in a
file and their routes.  Support is a person there, so a test keeps the
events itself, through the recorder of the deployment, as the actor of
an agent and the runtime would."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_events import Headers, Stream, free_port
from test_turns import R1, desk, keys  # noqa: F401  (``keys`` is a fixture)

from tinderbox.gate import Gate, UnknownNounError
from firebox import Entry, Kernel, Unmet, plugins
from tinderbox.rest import RestApp, TrajectoryRoutes, WebServer
from tinderbox.runtime import Recorder

SCOPE = "trajectory.events:read"
CALL = {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"}
TEXT = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "Unworn."}
SENT = {"cause": 1, "attempt": 1, "offset": 2, "message": "Approve"}
KEYS = json.dumps(R1)

TRAJECTORY = (Entry(id="trajectory", name="trajectory", config={"file": "desk.trajectories"}), Entry(id="trajectories", name="trajectory-routes"))


async def granted(tmp_path: Path) -> None:
    """The operator of the tests may read what the agents did, as its
    operator granted it from a shell before the deployment began."""
    with Gate.open(tmp_path / "scopes") as gate:
        await gate.grant("operator", SCOPE)


@asynccontextmanager
async def serving(tmp_path: Path, keys: dict[str, str], *, port: int | None = None) -> AsyncIterator[tuple[Kernel, httpx.AsyncClient, Headers]]:  # noqa: F811
    """The deployment with its trajectories, and a client of it; on a port
    of this machine when one is given, for a stream that does not end."""
    await granted(tmp_path)
    entries = [*desk(*TRAJECTORY), *([Entry(id="webserver", name="webserver", config={"port": port})] if port is not None else [])]
    made = plugins(entries)
    async with Kernel(made, root=tmp_path) as kernel:
        if port is None:
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app=kernel.get(RestApp).build()), base_url="http://desk")
        else:
            webserver = made["webserver"]
            assert isinstance(webserver, WebServer)
            async with asyncio.timeout(5):
                while webserver.server is None or not webserver.server.started:
                    await asyncio.sleep(0.01)
            client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5)
        async with client:
            headers: Headers = {}
            for name in keys:
                role = {"scope": "Refund/support"} if name == "alice" else {}
                answer = await client.post("/token", data={"username": name, "password": keys[name], **role})
                assert answer.status_code == 200, answer.status_code
                headers[name] = {"Authorization": f"Bearer {answer.json()['access_token']}"}
            yield kernel, client, headers


def keep(recorder: Recorder, number: int, *events: dict[str, Any], outcome: dict[str, Any] | None = None) -> None:
    """Keep *events* of support's turn in return *number*, and end the run
    when an *outcome* is given: what the recorder does when it is told."""
    turn = recorder.turn("Refund/support", {"returnId": f"R-{number}"})
    for event in events:
        recorder.store.add(turn, event)
    if outcome is not None:
        recorder.store.finish(turn, outcome)
    recorder.wake()


async def test_traj_12_the_runs_of_one_turn_for_who_holds_the_scope(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys) as (kernel, client, headers):
        recorder, olga = kernel.get(Recorder), headers["olga"]
        protocol = recorder.turn("Refund/support", R1).protocol
        asked = {"role": "Refund/support", "keys": KEYS}
        assert (await client.get("/trajectories", headers=olga, params=asked)).json() == []
        keep(recorder, 1, CALL, TEXT, outcome=SENT)
        keep(recorder, 1, TEXT)  # asked again, and still at work
        keep(recorder, 2, CALL)
        answer = await client.get("/trajectories", headers=olga, params=asked)
        assert answer.status_code == 200
        first, second = answer.json()
        # A run: its number, the turn as an entry of the log names it, when it began and ended, what came of it, and its events.
        assert sorted(first) == ["began", "ended", "events", "outcome", "run", "turn"]
        assert (first["run"], first["turn"], first["outcome"]) == (1, {"protocol": protocol, "role": "support", "keys": R1}, SENT) and first["ended"] >= first["began"]
        assert [(one["place"], one["event"]["type"]) for one in first["events"]] == [(1, "RUN_STARTED"), (2, "TOOL_CALL_START"), (3, "TEXT_MESSAGE_CONTENT"), (4, "RUN_FINISHED")]
        assert first["events"][1] == {"place": 2, "at": first["events"][1]["at"], "event": CALL}
        # The run that is not ended has no end and no outcome yet; the other return's is not among them.
        assert (second["ended"], second["outcome"]) == (None, None) and [one["event"]["type"] for one in second["events"]] == ["RUN_STARTED", "TEXT_MESSAGE_CONTENT"]

        # It takes the scope: support's own token is refused, in the gate's words, and no token is 401.
        refused = await client.get("/trajectories", headers=headers["alice"], params=asked)
        assert refused.status_code == 403 and refused.json() == {"error": "PermissionDeniedError", "why": "no scope lets a caller read trajectory.events: it takes trajectory.events:read"}
        assert (await client.get("/trajectories", params=asked)).status_code == 401
        # A role that the runtime does not have is 404; keys that are no JSON object, and a turn that is half named, are 422.
        assert (await client.get("/trajectories", headers=olga, params={"role": "Refund/nobody", "keys": KEYS})).status_code == 404
        assert (await client.get("/trajectories", headers=olga, params={"role": "Refund/support", "keys": "[1]"})).status_code == 422
        assert (await client.get("/trajectories", headers=olga, params={"role": "Refund/support"})).status_code == 422

        # The plugin told the gate of its noun: a grant on another noun of that owner is refused while the deployment runs.
        gate = kernel.get(RestApp).gate
        assert gate.owned["trajectory"] == {"events"}
        with pytest.raises(UnknownNounError, match="is not a noun of 'trajectory': it has events"):
            await gate.grant("operator", "trajectory.runs:read")
        # The API says what the routes are.
        paths = kernel.get(RestApp).build().openapi()["paths"]
        assert "get" in paths["/trajectories"] and "get" in paths["/trajectories/events"]

    # The routes are over the recorder: a deployment that keeps no trajectories cannot name them.
    with pytest.raises(Unmet, match="'trajectories' needs Recorder"):
        Kernel(plugins(desk(TRAJECTORY[1]))).order()
    assert TrajectoryRoutes.needs == (Recorder, RestApp)


@asynccontextmanager
async def stream(client: httpx.AsyncClient, header: dict[str, str], **params: Any) -> AsyncIterator[Stream]:
    last = params.pop("last", None)
    more = {"Last-Event-ID": last} if last is not None else {}
    async with client.stream("GET", "/trajectories/events", params=params, headers={**header, **more}) as response:
        assert response.status_code == 200, response.status_code
        yield Stream(response)


async def test_traj_13_every_event_is_a_stream_from_a_place_and_of_one_turn_when_one_is_named(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, port=free_port()) as (kernel, client, headers):
        recorder, olga = kernel.get(Recorder), headers["olga"]
        protocol = recorder.turn("Refund/support", R1).protocol
        keep(recorder, 1, CALL)
        keep(recorder, 2, TEXT)

        # From the start: what is kept, each event with its place, its run and its turn.  Then what comes, while the stream is open.
        async with stream(client, olga, **{"from": "earliest"}) as whole:
            assert whole.response.headers["content-type"].startswith("text/event-stream")
            first = await whole.take(4)
            assert [id for id, _ in first] == ["1", "2", "3", "4"] and [data["place"] for _, data in first] == [1, 2, 3, 4]
            assert [(data["run"], data["turn"]["keys"]["returnId"], data["event"]["type"]) for _, data in first] == [
                (1, "R-1", "RUN_STARTED"), (1, "R-1", "TOOL_CALL_START"), (2, "R-2", "RUN_STARTED"), (2, "R-2", "TEXT_MESSAGE_CONTENT"),
            ]  # fmt: skip
            assert first[1][1] == {"place": 2, "run": 1, "at": first[1][1]["at"], "turn": {"protocol": protocol, "role": "support", "keys": R1}, "event": CALL}
            keep(recorder, 1, TEXT, outcome=SENT)
            assert [(id, data["event"]["type"]) for id, data in await whole.take(2)] == [("5", "TEXT_MESSAGE_CONTENT"), ("6", "RUN_FINISHED")]

        # From the end, which is where a stream with no start begins: only what comes.  And of one turn alone, when it is named.
        async with stream(client, olga) as latest, stream(client, olga, **{"from": "earliest", "role": "Refund/support", "keys": json.dumps({"returnId": "R-2"})}) as one:
            assert [data["place"] for _, data in await one.take(2)] == [3, 4]
            keep(recorder, 1, CALL)
            keep(recorder, 2, CALL)
            assert [data["place"] for _, data in await latest.take(3)] == [7, 8, 9]
            assert [(data["place"], data["turn"]["keys"]) for _, data in await one.take(1)] == [(9, {"returnId": "R-2"})]

        # A reader that was cut off sends the last place that it had, and goes on after it, whatever `from` says.
        async with stream(client, olga, last="7", **{"from": "earliest"}) as resumed:
            assert [id for id, _ in await resumed.take(2)] == ["8", "9"]
        async with stream(client, olga, **{"from": "9"}) as at:
            assert [id for id, _ in await at.take(1)] == ["9"]

        # A place that was never kept, and a start that is no place, are 422 before any stream; a turn that is half named too.
        for params, said in (({"from": "11"}, "no event was kept at place 11"), ({"from": "soon"}, "a reader starts at a place"), ({"role": "Refund/support"}, "'role' and 'keys'")):
            refused = await client.get("/trajectories/events", headers=olga, params=params)
            assert refused.status_code == 422 and said in refused.json()["why"], params
        gone = await client.get("/trajectories/events", headers={**olga, "Last-Event-ID": "10"})
        assert gone.status_code == 422 and "no event was kept at place '10'" in gone.json()["why"]
        # It takes the scope, as the runs do.
        assert (await client.get("/trajectories/events", headers=headers["alice"])).status_code == 403
        assert (await client.get("/trajectories/events")).status_code == 401

        # A stream that is open ends when the deployment stops: the server tells the app, and the recorder ends each reader.
        async with stream(client, olga) as held:
            stopping = asyncio.create_task(kernel.stop())
            assert await held.ended()
            await asyncio.wait_for(stopping, timeout=10)
