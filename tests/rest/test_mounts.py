"""An app under a path of another (``docs/server.md``, MOUNT-1 to MOUNT-5):
two returns desks, each a group with an identity, a gate, a log and a
runtime of its own, served by one app at the top.  The entries of a desk
are written once, and do not say where they are served."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import yaml
from rest_data import request
from test_events import Stream, free_port
from test_turns import DOCUMENT, filled

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from firebox import BadEntry, Entry, Kernel, NotActive, NotProvided, plugins
from firebox.__main__ import main
from tinderbox.log import Log
from tinderbox.rest import InvalidMountPathError, MountPathConflictError, MountedGroup, RestApp, WebServer
from tinderbox.rest.plugin import mount_path
from tinderbox.runtime import load_protocol

DESK = [
    {"id": "identity", "name": "identity", "config": {"directory": "who"}},
    {"id": "gate", "name": "gate", "config": {"directory": "scopes"}},
    {"id": "log", "name": "sqlite-log", "config": {"file": "desk.sqlite"}},
    {"id": "state", "name": "sqlite-state", "config": {"file": "desk.state"}},
    {"id": "runtime", "name": "rest_data:QuickRuntime", "config": {"protocols": [str(DOCUMENT)]}},
    {"id": "rest", "name": "rest", "config": {"title": "A returns desk"}},
    {"id": "turns", "name": "runtime-routes"},
    {"id": "session", "name": "session"},
    {"id": "customer", "name": "function", "config": {"role": "Refund/customer", "function": "rest_data:shipping_customer"}},
]
"""The entries of one desk.  Nothing in them says a path."""


async def people(directory: Path, *names: tuple[str, str]) -> dict[str, str]:
    """An identity and a gate in *directory*, as their operator made
    them: a principal for each of *names* with its role, and its key."""
    directory.mkdir(parents=True, exist_ok=True)
    keys: dict[str, str] = {}
    with Identity.create(directory / "who") as identity:
        for name, role in names:
            keys[name] = await identity.add(name)
            await identity.bind(name, role)
    with Gate.create(directory / "scopes") as gate:
        await gate.load(load_protocol(DOCUMENT))
    return keys


def top(*mounts: Entry) -> list[Entry]:
    """The app at the top, with an identity and a gate of its own, and the
    desks that are mounted under it."""
    return [
        Entry(id="identity", name="identity", config={"directory": "who"}),
        Entry(id="gate", name="gate", config={"directory": "scopes"}),
        Entry(id="rest", name="rest", config={"title": "The desks"}),
        *mounts,
    ]


def desk(name: str, path: str) -> Entry:
    return Entry(id=name, name="mount", config={"path": path, "root": name, "include": "desk.yml"})


@asynccontextmanager
async def serving(tmp_path: Path, *mounts: Entry) -> AsyncIterator[tuple[Kernel, httpx.AsyncClient, dict[str, dict[str, str]]]]:
    """The deployment, and a client of the app at the top; with it, the
    keys of the people of the top and of each desk."""
    (tmp_path / "desk.yml").write_text(yaml.safe_dump(DESK), encoding="utf-8")
    keys = {"top": await people(tmp_path, ("olga", "operator"))}
    for name in ("acme", "globex"):
        keys[name] = await people(tmp_path / name, ("alice", "Refund/support"), ("carl", "Refund/customer"))
    async with Kernel(plugins(top(*mounts)), root=tmp_path) as kernel:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=kernel.get(RestApp).serving()), base_url="http://desks") as client:
            yield kernel, client, keys


async def token(client: httpx.AsyncClient, under: str, name: str, key: str) -> dict[str, str]:
    answer = await client.post(f"{under}/token", data={"username": name, "password": key})
    assert answer.status_code == 200, answer.status_code
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


async def test_mount_1_an_app_is_served_under_a_path_of_another_with_its_own_sign_in(tmp_path: Path) -> None:
    async with serving(tmp_path, desk("acme", "/acme"), desk("globex", "/clients/globex")) as (kernel, client, keys):
        acme, globex = kernel.groups()
        alice = await token(client, "/acme", "alice", keys["acme"]["alice"])
        carl = await token(client, "/acme", "carl", keys["acme"]["carl"])
        # The routes of a desk are under its path, each over the desk's own runtime: a return begun at one is in its log alone.
        opening = (await client.get("/acme/opening", headers=carl)).json()
        sent = await client.post("/acme/messages", headers=carl, json={"transaction": filled(opening, "RequestReturn", request(1))})
        assert sent.status_code == 201, sent.text
        assert [one["keys"] for one in (await client.get("/acme/turns", headers=alice)).json()] == [{"returnId": "R-1"}]
        assert acme.get(Log).end() == 3 and globex.get(Log).end() == 0
        other = await token(client, "/clients/globex", "alice", keys["globex"]["alice"])
        assert (await client.get("/clients/globex/turns", headers=other)).json() == []
        # Each desk signs its own people in: a key and a token of one are nothing to the other, or to the top.
        assert (await client.post("/clients/globex/token", data={"username": "alice", "password": keys["acme"]["alice"]})).status_code == 401
        assert (await client.get("/clients/globex/turns", headers=alice)).status_code == 401
        assert (await client.get("/me", headers=alice)).status_code == 401
        # The app at the top has its own sign-in and its own routes, and none of a desk's.
        olga = await token(client, "", "olga", keys["top"]["olga"])
        assert (await client.get("/me", headers=olga)).json()["principal"] == "olga" and (await client.get("/turns", headers=olga)).status_code == 404
        assert (await client.get("/acme/me", headers=olga)).status_code == 401
        # A desk says what it is under its own path, with its routes as it has them.
        described = (await client.get("/acme/openapi.json")).json()
        assert described["info"]["title"] == "A returns desk" and "/turns" in described["paths"] and "/acme/turns" not in described["paths"]
        assert "/turns" not in (await client.get("/openapi.json")).json()["paths"]
        app = kernel.get(RestApp)
        assert app.mounted == {"/acme": acme.own(RestApp), "/clients/globex": globex.own(RestApp)}
    # Unmounted, nothing is mounted under the app.
    assert app.mounted == {}


async def test_mount_2_the_cookie_of_a_session_is_of_the_path_that_its_app_is_under(tmp_path: Path) -> None:
    async with serving(tmp_path, desk("acme", "/acme"), desk("globex", "/globex")) as (kernel, client, keys):
        signed = await client.post("/acme/session", data={"username": "alice", "password": keys["acme"]["alice"]})
        assert signed.status_code == 200 and signed.json()["principal"] == "alice"
        cookie = signed.headers["set-cookie"]
        assert "Path=/acme" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
        # The browser sends it under that path, and to no desk beside it: the client keeps cookies as a browser does.
        assert (await client.get("/acme/me")).json()["principal"] == "alice"
        assert (await client.get("/globex/me")).status_code == 401
        # Signed in at the other desk too, each cookie is its own desk's.
        await client.post("/globex/session", data={"username": "carl", "password": keys["globex"]["carl"]})
        assert (await client.get("/acme/me")).json()["principal"] == "alice" and (await client.get("/globex/me")).json()["principal"] == "carl"
        # Signing out of one drops that one's cookie.
        out = await client.delete("/acme/session", headers={"Origin": "http://desks"})
        assert out.status_code == 204 and "Path=/acme" in out.headers["set-cookie"]
        assert (await client.get("/acme/me")).status_code == 401 and (await client.get("/globex/me")).json()["principal"] == "carl"


async def test_mount_3_an_app_is_mounted_and_taken_away_while_the_one_above_is_served(tmp_path: Path) -> None:
    async with serving(tmp_path, desk("acme", "/acme")) as (kernel, client, keys):
        app, acme = kernel.get(RestApp), kernel.groups()[0].own(RestApp)
        alice = await token(client, "/acme", "alice", keys["acme"]["alice"])
        assert (await client.get("/again/turns", headers=alice)).status_code == 404
        # Mounted while the app is served: there at the next request.  Taken away: gone at the next.
        with app.mount("/again", acme):
            assert (await client.get("/again/turns", headers=alice)).status_code == 200
            assert sorted(app.mounted) == ["/acme", "/again"]
            # A path is taken once.
            with pytest.raises(MountPathConflictError, match="an app is mounted under /again already"):
                with app.mount("/again", acme):
                    pass
        assert (await client.get("/again/turns", headers=alice)).status_code == 404 and (await client.get("/acme/turns", headers=alice)).status_code == 200
        assert sorted(app.mounted) == ["/acme"]
        # A path begins with a slash, does not end with one, and has no part that is empty or of dots; an app is not under itself.
        for wrong in ("acme", "clients/acme", "/", "", "/acme/", "/a//b", "/../x", "/a/./b"):
            with pytest.raises(InvalidMountPathError, match="an app is mounted under a path such as /acme"):
                with app.mount(wrong, acme):
                    pass
        with pytest.raises(InvalidMountPathError, match="an app is not mounted under itself"):
            with app.mount("/self", app):
                pass
        assert mount_path("/clients/acme") == "/clients/acme" and sorted(app.mounted) == ["/acme"]
        # An app that is built again has what is mounted then.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.build()), base_url="http://desks") as again:
            assert (await again.get("/acme/turns", headers=alice)).status_code == 200


async def test_mount_4_the_entry_that_mounts_a_group_says_the_path_and_the_entries_of_the_group_do_not(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    async with serving(tmp_path, desk("acme", "/acme")) as (kernel, client, keys):
        plugin = kernel.plugins["acme"]
        # The plugin is a group of entries with a path: it needs the app above, and what its entries need from above, which is nothing.
        assert isinstance(plugin, MountedGroup) and plugin.config.path == "/acme" and plugin.needed(tmp_path) == (RestApp,)
        assert kernel.order() == ["identity", "gate", "rest", "acme"] and "acme" not in yaml.safe_dump(DESK)
    # It is mounted after the app above, wherever it is listed.
    listed_first = [desk("acme", "/acme"), *top()]
    assert Kernel(plugins(listed_first), root=tmp_path).order() == ["identity", "gate", "rest", "acme"]
    (tmp_path / "tinderbox.yml").write_text(yaml.safe_dump([entry.model_dump(exclude_none=True) for entry in listed_first]), encoding="utf-8")
    assert main(["plan", str(tmp_path / "tinderbox.yml")]) == 0
    # One line for each plugin.  A newer firebox prints each plugin's settings under it, indented: those lines are not compared.
    lines = [line for line in capsys.readouterr().out.splitlines() if not line.startswith(" ")]
    assert lines[3] == "acme: MountedGroup, needs RestApp, provides nothing" and "acme/rest: Rest, needs Identity, Gate, provides RestApp" in lines
    # A path that is none, and a path that two entries name, start nothing.
    with pytest.raises(BadEntry, match="the settings of 'acme' .* do not fit"):
        plugins([desk("acme", "acme")])
    with pytest.raises(NotActive):
        await Kernel(plugins(top(desk("acme", "/same"), desk("globex", "/same"))), root=tmp_path).start(strict=True)
    # A group with no app of its own has nothing to serve: it is not the app above that is mounted under itself.
    bare = Entry(id="bare", name="mount", config={"path": "/bare", "entries": [{"id": "log", "name": "sqlite-log", "config": {"file": "bare.sqlite"}}]})
    with pytest.raises(NotActive, match="no mounted plugin of the group 'bare' provides RestApp"):
        await Kernel(plugins(top(bare)), root=tmp_path).start(strict=True)


async def test_mount_5_a_stream_of_a_mounted_app_ends_when_the_deployment_stops(tmp_path: Path) -> None:
    (tmp_path / "desk.yml").write_text(yaml.safe_dump([*DESK, {"id": "events", "name": "event-routes"}]), encoding="utf-8")
    await people(tmp_path, ("olga", "operator"))
    keys = await people(tmp_path / "acme", ("alice", "Refund/support"), ("carl", "Refund/customer"))
    port = free_port()
    made = plugins([*top(desk("acme", "/acme")), Entry(id="webserver", name="webserver", config={"port": port})])
    webserver = made["webserver"]
    assert isinstance(webserver, WebServer)
    async with Kernel(made, root=tmp_path) as kernel:
        async with asyncio.timeout(5):
            while webserver.server is None or not webserver.server.started:
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
            carl = await token(client, "/acme", "carl", keys["carl"])
            opening = (await client.get("/acme/opening", headers=carl)).json()
            assert (await client.post("/acme/messages", headers=carl, json={"transaction": filled(opening, "RequestReturn", request(1))})).status_code == 201
            # The desk's stream is under its path, on the server of the top.
            async with client.stream("GET", "/acme/events", params={"from": "earliest"}, headers=carl) as response:
                assert response.status_code == 200
                stream = Stream(response)
                assert [id for id, _ in await stream.take(1)] == ["1"]
                # The tasks of a group end before those of the group above: the desk's feed has stopped before the
                # server at the top is asked to, so the stream ends and the server does not wait for it.
                before = time.monotonic()
                stopping = asyncio.create_task(kernel.stop())
                assert await stream.ended()
                await asyncio.wait_for(stopping, timeout=10)
                assert time.monotonic() - before < 2.5
