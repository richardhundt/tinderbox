"""The runtime's log as server-sent events (``docs/runtime.md``, EVENT-5 to
EVENT-7): the returns desk with a person at support, served by the real
web server on a port of this machine, since a stream that does not end
cannot be read through a client that waits for the whole answer.

The customer begins a return over HTTP, which is two entries: the message
as the customer sent it, and as support received it.  Support has no
actor, so nothing else is added.
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_turns import begun, desk, keys  # noqa: F401  (``keys`` is a fixture)

from firebox import Entry, Kernel, Unmet, plugins
from tinderbox.log import Log
from tinderbox.rest import AppClosing, EventRoutes, RestApp, WebServer, events
from tinderbox.runtime import Feed, Runtime

Headers = dict[str, dict[str, str]]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def served_desk(port: int) -> list[Entry]:
    """The desk of the turn routes, with the stream of its log and a web
    server.  The stream is named before the server, so that the server is
    the first to be asked to stop."""
    return [*desk(), Entry(id="events", name="event-routes"), Entry(id="webserver", name="webserver", config={"port": port})]


@asynccontextmanager
async def serving(tmp_path: Path, keys: dict[str, str], *, grace: float = 5.0) -> AsyncIterator[tuple[Kernel, httpx.AsyncClient, Headers]]:
    """The deployment, served on a port, and a client of it; with it, the
    header of each principal, signed in over HTTP."""
    made = plugins(served_desk(free_port()))
    webserver = made["webserver"]
    assert isinstance(webserver, WebServer)
    async with Kernel(made, root=tmp_path, grace=grace) as kernel:
        async with asyncio.timeout(5):
            while webserver.server is None or not webserver.server.started:
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{webserver.port}", timeout=5) as client:
            headers: Headers = {}
            for name in keys:
                role = {"scope": "Refund/support"} if name == "alice" else {}
                answer = await client.post("/token", data={"username": name, "password": keys[name], **role})
                assert answer.status_code == 200, answer.status_code
                headers[name] = {"Authorization": f"Bearer {answer.json()['access_token']}"}
            yield kernel, client, headers


class Stream:
    """An open stream of events, read as a browser reads one."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.lines = response.aiter_lines()
        self.comments = 0

    async def take(self, count: int) -> list[tuple[str, Any]]:
        """The next *count* events: the ``id`` and the data of each."""
        taken: list[tuple[str, Any]] = []
        id, data = "", ""
        async with asyncio.timeout(5):
            while len(taken) < count:
                line = await anext(self.lines)
                if line.startswith(":"):
                    self.comments += 1
                elif line.startswith("id: "):
                    id = line[4:]
                elif line.startswith("data: "):
                    data = line[6:]
                elif line == "":
                    if data:
                        taken.append((id, json.loads(data)))
                    id, data = "", ""
                else:
                    raise AssertionError(f"a line that is no event: {line!r}")
        return taken

    async def ended(self) -> bool:
        """Whether the stream ends, with nothing more in it."""
        async with asyncio.timeout(5):
            return [line async for line in self.lines if line and not line.startswith(":")] == []


@asynccontextmanager
async def stream(client: httpx.AsyncClient, header: dict[str, str], **params: Any) -> AsyncIterator[Stream]:
    last = params.pop("last", None)
    more = {"Last-Event-ID": last} if last is not None else {}
    async with client.stream("GET", "/events", params=params, headers={**header, **more}) as response:
        assert response.status_code == 200, response.status_code
        yield Stream(response)


async def test_event_5_the_log_is_a_stream_from_an_offset_that_the_reader_names(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys) as (kernel, client, headers):
        log, olga = kernel.get(Log), headers["olga"]
        await begun(client, headers["carl"], 1)
        await begun(client, headers["carl"], 2)
        assert log.end() == 5

        # From the start: what the log has, each entry one event.  Its ``id`` is the offset, its data the entry with its offset.
        async with stream(client, olga, **{"from": "earliest"}) as whole:
            assert whole.response.headers["content-type"].startswith("text/event-stream")
            first = await whole.take(5)
            assert [id for id, _ in first] == ["0", "1", "2", "3", "4"]
            assert [data for _, data in first] == [{"offset": kept.offset, "entry": kept.value} for kept in log.read(0, 5)]
            # And then each entry as it is added, while the stream is open.
            await begun(client, headers["carl"], 3)
            assert [id for id, _ in await whole.take(2)] == ["5", "6"]

            # From an offset of the log, and from its end, which is what a stream with no ``from`` starts at: only what comes.
            async with stream(client, olga, **{"from": 4}) as middle, stream(client, olga, **{"from": "latest"}) as end, stream(client, olga) as plain:
                assert [id for id, _ in await middle.take(3)] == ["4", "5", "6"]
                await asyncio.sleep(0.05)
                await begun(client, headers["carl"], 4)
                for one in (end, plain, middle, whole):
                    assert [id for id, _ in await one.take(2)] == ["7", "8"]

        # A reader that was cut off comes back with the ``id`` of the last event that it had: the stream goes on after it,
        # whatever ``from`` says, and nothing is missed.
        async with stream(client, olga, last="4", **{"from": "latest"}) as back:
            assert [id for id, _ in await back.take(4)] == ["5", "6", "7", "8"]
        async with stream(client, olga, last="8") as level:
            await asyncio.sleep(0.05)
            await begun(client, headers["carl"], 5)
            assert [id for id, _ in await level.take(2)] == ["9", "10"]


async def test_event_6_a_role_gets_the_entries_of_its_own_messages_and_what_is_wrong_is_no_stream(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys) as (kernel, client, headers):
        for number in (1, 2, 3):
            await begun(client, headers["carl"], number)
        # The customer sent each request, and support received each: a role gets its own entries, with the gaps of the others.
        async with stream(client, headers["carl"], **{"from": "earliest"}) as customer, stream(client, headers["alice"], **{"from": "earliest"}) as support:
            sent, received = await customer.take(3), await support.take(3)
            assert [id for id, _ in sent] == ["1", "3", "5"] and [id for id, _ in received] == ["2", "4", "6"]
            assert all(data["entry"]["kind"] == "sent" and data["entry"]["role"] == "customer" for _, data in sent)
            assert all(data["entry"]["kind"] == "received" and data["entry"]["role"] == "support" for _, data in received)
            # The same when an entry comes while the stream is open.
            await begun(client, headers["carl"], 4)
            assert [id for id, _ in await customer.take(1)] == ["7"] and [id for id, _ in await support.take(1)] == ["8"]

        # No token: 401.  A role that is neither a role of a protocol here nor an operator: 403, in the runtime's words.
        assert (await client.get("/events")).status_code == 401
        refused = await client.get("/events", headers=headers["eve"])
        assert refused.status_code == 403 and refused.json()["error"] == "UnauthorizedRoleError"
        # A start that the log does not have, and what is no start: 422 as an error, before any stream begins.
        for params, last, said in (
            ({"from": 10}, None, "the log has no offset 10"),
            ({"from": "newest"}, None, "a reader starts at an offset, at 'earliest' or at 'latest', not at 'newest'"),
            ({}, "9", "the log has no entry at offset '9'"),
            ({"from": "earliest"}, "the last one", "the log has no entry at offset 'the last one'"),
        ):
            wrong = await client.get("/events", params=params, headers={**headers["olga"], **({"Last-Event-ID": last} if last is not None else {})})
            assert wrong.status_code == 422 and wrong.headers["content-type"] == "application/json", params
            assert wrong.json() == {"error": "ValueError", "why": said}

        # The API says what the stream is: it takes the token, where it starts, and what one event holds.
        route = (await client.get("/openapi.json")).json()["paths"]["/events"]["get"]
        assert route["security"] == [{"OAuth2PasswordBearer": []}] and route["tags"] == ["events"]
        assert sorted((one["name"], one["in"]) for one in route["parameters"]) == [("Last-Event-ID", "header"), ("from", "query"), ("keys", "query"), ("protocol", "query")]
        event = route["responses"]["200"]["content"]["text/event-stream"]["itemSchema"]
        assert event["required"] == ["id", "data"] and sorted(event["properties"]["data"]["contentSchema"]["properties"]) == ["entry", "offset"]


async def test_event_7_the_plugin_and_a_deployment_that_stops_ends_each_open_stream(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    opened: list[Stream] = []
    async with serving(tmp_path, keys, grace=5.0) as (kernel, client, headers):
        rest, runtime, plugin = kernel.get(RestApp), kernel.get(Runtime), kernel.plugins["events"]
        # The plugin needs the runtime and the app.  It shares the feed of the runtime's log with the app, and adds the route.
        assert type(plugin) is EventRoutes and [one.__name__ for one in plugin.needs] == ["Runtime", "RestApp"]
        feed = rest.services[Feed]
        assert type(feed) is Feed and feed.runtime is runtime and feed.log is kernel.get(Log) and events.router in rest.routers
        await begun(client, headers["carl"], 1)

        # Two streams are open, with nothing more to send.
        async with stream(client, headers["olga"], **{"from": "earliest"}) as first, stream(client, headers["alice"]) as second:
            assert [id for id, _ in await first.take(3)] == ["0", "1", "2"]
            opened += [first, second]
            # The deployment stops.  Each stream ends at once, with nothing more in it, and the server does not wait
            # out its grace for them: the server is the first to be asked, and it tells the app before it stops.
            before = time.monotonic()
            stopping = asyncio.create_task(kernel.stop())
            assert await first.ended() and await second.ended()
            await asyncio.wait_for(stopping, timeout=10)
            assert time.monotonic() - before < 2.5
    # Unmounted: the route and the feed are taken away, and the feed gives nothing more.
    assert rest.routers == [] and rest.services == {}
    assert [kept async for kept in feed.follow(0)] == []
    # The plugins that listened for the closing of the app do not listen any more.
    assert kernel.events.listeners(AppClosing) == []

    # Without the app or the runtime there is no stream.
    for missing, said in (("rest", "RestApp"), ("runtime", "Runtime")):
        with pytest.raises(Unmet, match=f"needs {said}"):
            Kernel(plugins([entry for entry in served_desk(free_port()) if entry.id not in (missing, "turns", "webserver", "customer", "carrier")]), root=tmp_path).check()


async def test_event_8_stream_filters_by_protocol_and_enactment_keys(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys) as (kernel, client, headers):
        olga, carl = headers["olga"], headers["carl"]
        await begun(client, carl, 1)
        await begun(client, carl, 2)

        # Filter to enactment R-2 only: receives only R-2's entries (offsets 3 and 4), skipping protocol + R-1.
        async with stream(client, olga, **{"from": "earliest", "protocol": "Refund", "keys": json.dumps({"returnId": "R-2"})}) as only_two:
            seen = await only_two.take(2)
            assert [id for id, _ in seen] == ["3", "4"]
            assert all(item["entry"]["message"]["keys"] == {"returnId": "R-2"} for _, item in seen)

        # Protocol filter also accepts content hash.
        protocol_hash = next(iter(kernel.get(Runtime).protocols.values())).content_hash
        async with stream(client, olga, **{"from": "earliest", "protocol": protocol_hash, "keys": json.dumps({"returnId": "R-1"})}) as only_one:
            seen = await only_one.take(2)
            assert [id for id, _ in seen] == ["1", "2"]

        # Invalid filters fail with HTTP 422 before opening the stream.
        assert (await client.get("/events", headers=olga, params={"protocol": "NoSuchProtocol"})).status_code == 422
        assert (await client.get("/events", headers=olga, params={"keys": "not-json"})).status_code == 422
        assert (await client.get("/events", headers=olga, params={"keys": "[1, 2]"})).status_code == 422
