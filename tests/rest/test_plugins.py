"""The knowledge server as plugins (``docs/plugins.md``, PLUGIN-1 to
PLUGIN-5): the example deployment under ``examples/knowledge-server``, over
a knowledge base in a temporary directory."""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from rest_data import signed_in

from firebox import Context, Entry, Kernel, NotProvided, Plugin, load, patched, plugins
from firebox.__main__ import main
from tinderbox.rest import RestApp, WebServer
from tinderbox.rest.deps import Caller
from tinderbox.service import KnowledgeService

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "knowledge-server"


@pytest.fixture
def example(monkeypatch: pytest.MonkeyPatch) -> Path:
    """The example, with its own plugin where Python finds it: the example
    is run from its directory."""
    monkeypatch.syspath_prepend(str(EXAMPLE))
    return EXAMPLE / "tinderbox.yml"


def over(example: Path, directory: Path, *more: Entry) -> list[Entry]:
    """The entries of the example, with the knowledge base of the test."""
    return patched(load(example), [Entry(id="knowledge", config={"directory": str(directory)}), *more])


async def test_plugin_1_a_deployment_file_mounts_the_knowledge_service_the_app_and_a_plugin_of_its_own(example: Path, directory: Path, owner_key: str) -> None:
    entries = over(example, directory, Entry(id="webserver", disabled=True))
    # The patch beside the root was laid over it: the port is this machine's.
    assert next(entry for entry in load(example) if entry.id == "webserver").config == {"host": "127.0.0.1", "port": 8765}
    kernel = Kernel(plugins(entries), root=example.parent)
    assert kernel.order() == ["knowledge", "rest", "knowledge-routes", "about"]
    async with kernel:
        service, rest = kernel.get(KnowledgeService), kernel.get(RestApp)
        # The two routers of the knowledge routes and the one of the deployment's own plugin, over the service that was shared with the app.
        assert len(rest.routers) == 3 and rest.services == {KnowledgeService: service} and rest.identity is service.identity
        with TestClient(rest.build()) as client:
            header = signed_in(client, "owner", owner_key)
            # The plugin's route, with the plugin's settings, behind a token like every other.
            assert client.get("/about", headers=header).json() == {"title": "The shop's knowledge", "principal": "owner", "role": "owner"}
            assert client.get("/about").status_code == 401
            assert "/about" in client.get("/openapi.json").json()["paths"]
            # The app's own routes are there as before, over the same service.
            assert client.put("/entities/Order/O-1", json={"price": "1.00"}, headers=header).status_code == 200
        assert (await service.knowledge.get("Order", "O-1")).properties["price"] == "1.00"
    # Unmounted: the plugin's route is taken away, the service is gone, and its stores are closed.
    assert rest.routers == [] and rest.services == {}
    with pytest.raises(NotProvided):
        kernel.get(KnowledgeService)
    with pytest.raises(Exception, match="closed"):
        service.knowledge.store.refs()


async def test_plugin_2_the_web_server_serves_the_app_with_each_plugins_routes_until_it_is_stopped(example: Path, directory: Path, owner_key: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    made = plugins(over(example, directory, Entry(id="webserver", config={"port": free})))
    webserver = made["webserver"]
    assert isinstance(webserver, WebServer)
    kernel = Kernel(made, root=example.parent)
    running = asyncio.create_task(kernel.run(strict=True))
    for _ in range(200):
        if webserver.server is not None and webserver.server.started:
            break
        await asyncio.sleep(0.01)
    # It serves on the port of its settings.
    assert webserver.port == free
    url = f"http://127.0.0.1:{webserver.port}"
    async with httpx.AsyncClient(base_url=url, timeout=5) as client:
        assert (await client.get("/about")).status_code == 401
        token = (await client.post("/token", data={"username": "owner", "password": owner_key})).json()["access_token"]
        about = await client.get("/about", headers={"Authorization": f"Bearer {token}"})
        assert about.json()["principal"] == "owner"
    # The run is ended: the server is asked to end, ``run`` returns, and everything is unmounted.
    kernel.finish()
    await asyncio.wait_for(running, timeout=10)
    with pytest.raises(NotProvided):
        kernel.get(RestApp)
    with pytest.raises(RuntimeError, match="has not started"):
        WebServer().port


def test_plugin_3_the_plan_of_the_example(example: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["plan", str(example)]) == 0
    # One line for each plugin.  A newer firebox prints each plugin's settings under it, indented: those lines are not compared.
    assert [line for line in capsys.readouterr().out.splitlines() if not line.startswith(" ")] == [
        "knowledge: KnowledgeServer, needs nothing, provides KnowledgeService, Identity, Gate",
        "rest: Rest, needs Identity, Gate, provides RestApp",
        "knowledge-routes: KnowledgeRoutes, needs KnowledgeService, RestApp, provides nothing",
        "about: About, needs RestApp, provides nothing",
        "webserver: WebServer, needs RestApp, provides nothing",
    ]
    # A deployment whose knowledge base is not there: the plugin fails when it is mounted, and a strict run ends and says so.
    nowhere = tmp_path / "nowhere.yml"
    nowhere.write_text(f"- id: knowledge\n  config:\n    directory: {tmp_path / 'no-such-kb'}\n")
    assert main(["run", str(example), "--patch", str(nowhere), "--strict"]) == 1
    assert "is no deployment" in capsys.readouterr().err


class Streams(Plugin):
    """Adds a route whose answer never ends, as a stream of events does."""

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        router = APIRouter()

        @router.get("/stream")
        async def stream(caller: Caller) -> StreamingResponse:
            async def forever() -> AsyncIterator[bytes]:
                yield b"first\n"
                await asyncio.Event().wait()

            return StreamingResponse(forever(), media_type="text/plain")

        await ctx.enter(ctx.get(RestApp).include(router))


async def test_plugin_4_the_web_server_ends_within_the_grace_with_a_request_still_open(example: Path, directory: Path, owner_key: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    made = plugins(over(example, directory, Entry(id="webserver", config={"port": free})))
    made["streams"] = Streams()
    webserver = made["webserver"]
    assert isinstance(webserver, WebServer)
    kernel = Kernel(made, root=example.parent, grace=1.0)
    running = asyncio.create_task(kernel.run(strict=True))
    for _ in range(200):
        if webserver.server is not None and webserver.server.started:
            break
        await asyncio.sleep(0.01)
    assert webserver.server is not None and webserver.server.config.timeout_graceful_shutdown == 1
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{free}", timeout=5) as client:
        token = (await client.post("/token", data={"username": "owner", "password": owner_key})).json()["access_token"]
        async with client.stream("GET", "/stream", headers={"Authorization": f"Bearer {token}"}) as response:
            assert await anext(response.aiter_bytes()) == b"first\n"
            # The request is open, and would stay open for ever.  The run is ended, so the server is asked to end.
            began = time.monotonic()
            kernel.finish()
            # A server that waited for the request would never return: this fails then, and does not hang.
            await asyncio.wait_for(running, timeout=8)
            assert time.monotonic() - began < 4


async def test_plugin_5_the_web_server_serves_the_app_as_it_is_at_each_request(example: Path, directory: Path, owner_key: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]

    def made(title: str) -> dict[str, Plugin[Any]]:
        return plugins(over(example, directory, Entry(id="webserver", config={"port": free}), Entry(id="about", config={"title": title})))

    first = made("first")
    webserver = first["webserver"]
    assert isinstance(webserver, WebServer)
    kernel = Kernel(first, root=example.parent)
    running = asyncio.create_task(kernel.run(strict=True))
    for _ in range(200):
        if webserver.server is not None and webserver.server.started:
            break
        await asyncio.sleep(0.01)
    server = webserver.server
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{free}", timeout=5) as client:
        token = (await client.post("/token", data={"username": "owner", "password": owner_key})).json()["access_token"]
        header = {"Authorization": f"Bearer {token}"}
        assert (await client.get("/about", headers=header)).json()["title"] == "first"
        # The kernel replaces the plugin of the route.  The next request has the new route, and the server was not started again.
        assert (await kernel.apply(made("second"))).replaced == ("about",)
        assert (await client.get("/about", headers=header)).json()["title"] == "second"
        # Removed, its route is gone and the others answer.  Added, it is there again, and the app describes it.
        await kernel.remove("about")
        assert (await client.get("/about", headers=header)).status_code == 404
        assert "/about" not in (await client.get("/openapi.json")).json()["paths"]
        assert (await client.get("/entities/Order", headers=header)).status_code == 200
        await kernel.add("about", made("third")["about"])
        assert (await client.get("/about", headers=header)).json()["title"] == "third"
        assert "/about" in (await client.get("/openapi.json")).json()["paths"]
    assert webserver.server is server and kernel.plugins["webserver"] is webserver
    # ``build`` gives the app as it is at the call, and a later change does not reach it.
    rest = kernel.get(RestApp)
    built = rest.build()
    await kernel.remove("about")
    assert "/about" in built.openapi()["paths"] and "/about" not in rest.build().openapi()["paths"]
    kernel.finish()
    await asyncio.wait_for(running, timeout=10)
