"""The routes over the consumers of the log (``docs/runtime.md``,
CONSUMER-4): a deployment of the returns desk with a knowledge server, the
bridge as a deployment file names it, and an operator over HTTP.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from bridge_data import DESK, DOCUMENT, FACTS, until, whole
from charter.engine import Engine
from test_bridge_plugin import shop

from tinderbox.bridge import Bridge
from tinderbox.gate import Gate, UnknownNounError
from firebox import Entry, Kernel, plugins
from tinderbox.log import Log
from tinderbox.rest import RestApp
from tinderbox.runtime import Runtime
from tinderbox.service import KnowledgeService


def desk() -> list[Entry]:
    """The returns desk with a knowledge server, the bridge, and the app
    with the routes over the runtime: a function at each role, and one
    operator."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="runtime", config={"protocols": [str(DOCUMENT)]}),
        Entry(id="knowledge", name="knowledge-server", config={"directory": "kb"}),
        *(Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"bridge_data:{role}"}) for role in ("customer", "support", "carrier", "payments", "finance")),
        Entry(id="returns-to-shop", name="bridge", config={"facts": FACTS}),
        Entry(id="rest", name="rest"),
        Entry(id="turns", name="runtime-routes"),
    ]


async def principals(directory: Path) -> dict[str, str]:
    """A principal for the operator and one for a role of the protocol, as
    the operator of the knowledge server made them; the key of each."""
    with KnowledgeService.open(directory) as service:
        keys = {name: await service.identity.add(name) for name in ("olga", "alice")}
        await service.identity.bind("olga", "operator")
        await service.identity.bind("alice", "Refund/support")
        # The operator sees the consumers of the log and has one retry and rewind: the two scopes on that noun of the runtime.
        for scope in ("runtime.consumers:read", "runtime.consumers:write"):
            await service.administration.grant("operator", scope)
    return keys


async def test_consumer_4_over_http_an_operator_sees_the_bridge_and_has_it_retry_and_rewind(tmp_path: Path) -> None:
    await shop(tmp_path / "kb")
    keys = await principals(tmp_path / "kb")
    async with Kernel(plugins(desk()), root=tmp_path) as kernel:
        runtime, log, service, bridge = kernel.get(Runtime), kernel.get(Log), kernel.get(KnowledgeService), kernel.get(Bridge)
        protocol, _ = runtime.role("Refund/support")
        engine = Engine(protocol)

        def ended(returns: int) -> Callable[[], bool]:
            return lambda: len(DESK.whole(protocol, log)) == returns and all(engine.done(record) for record in DESK.whole(protocol, log).values()) and bridge.offset == log.end()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=kernel.get(RestApp).build()), base_url="http://desk") as client:
            headers: dict[str, dict[str, str]] = {}
            for name, key in keys.items():
                signed = await client.post("/token", data={"username": name, "password": key})
                assert signed.status_code == 200, signed.status_code
                headers[name] = {"Authorization": f"Bearer {signed.json()['access_token']}"}
            olga, alice = headers["olga"], headers["alice"]

            async def consumers() -> Any:
                answer = await client.get("/consumers", headers=olga)
                assert answer.status_code == 200, answer.text
                return answer.json()

            # The bridge is a consumer of the log, by the id of its entry in the deployment file.  Nothing is there yet.
            assert await consumers() == [{"name": "returns-to-shop", "offset": 0, "end": 0, "set_aside": []}]
            # Only who holds the scope, and nobody without a token.
            for method, path, sent, takes in (
                ("GET", "/consumers", None, "runtime.consumers:read"),
                ("POST", "/consumers/returns-to-shop/retry", None, "runtime.consumers:write"),
                ("POST", "/consumers/returns-to-shop/rewind", {"offset": 0}, "runtime.consumers:write"),
            ):
                refused = await client.request(method, path, headers=alice, json=sent)
                assert refused.status_code == 403 and refused.json()["error"] == "PermissionDeniedError" and refused.json()["why"].endswith(f"it takes {takes}"), (method, path)
                assert (await client.request(method, path, json=sent)).status_code == 401, (method, path)
            # The gate of the knowledge server is the one that is asked, and it is told of the runtime's nouns: a
            # grant on a noun that the runtime has not is refused, over HTTP too.
            assert kernel.get(Gate) is service.gate and service.gate.owned["runtime"] == {"log", "parked", "consumers"}
            with pytest.raises(UnknownNounError, match="'runtime.parkd' of 'runtime.parkd:read' is not a noun of 'runtime': it has consumers, log, parked"):
                await service.administration.grant("operator", "runtime.parkd:read")

            # Two returns run to their end: the bridge has come to the end of the log, and nothing is set aside.
            DESK.begin(runtime.host, protocol, 2)
            await until(ended(2))
            end = log.end()
            assert end > 0 and await consumers() == [{"name": "returns-to-shop", "offset": end, "end": end, "set_aside": []}]

            # The bridge loses a scope, and a third return runs: each entry that makes a fact is set aside, in the service's words.
            await service.administration.revoke("bridge", "Return:write")
            DESK.begin(runtime.host, protocol, 3)
            await until(ended(3))
            [shown] = await consumers()
            aside = [one["offset"] for one in shown["set_aside"]]
            assert shown["offset"] == shown["end"] == log.end() and len(aside) > 0 and all(end <= offset < log.end() for offset in aside)
            assert all(one["error"] == "PermissionDeniedError" and "Return:write" in one["why"] for one in shown["set_aside"])
            # A retry while the scope is still gone applies nothing, and says what stays.
            again = await client.post("/consumers/returns-to-shop/retry", headers=olga)
            assert again.status_code == 200 and again.json()["applied"] == [] and [one["offset"] for one in again.json()["set_aside"]] == aside
            # Granted again: the retry applies each, and the facts of the third return are there.
            await service.administration.grant("bridge", "Return:write")
            again = await client.post("/consumers/returns-to-shop/retry", headers=olga)
            assert again.status_code == 200 and again.json() == {"applied": aside, "set_aside": []}
            assert (await consumers())[0]["set_aside"] == []
            assert (await service.knowledge.get("Return", "R-3")).properties["settlement"] == "refunded"

            # A rewind while the deployment runs: a return that was deleted from the knowledge base is made again from
            # the log, with its link, and nothing else is changed.
            before = await whole(service.knowledge)
            await service.knowledge.delete("Return", "R-1")
            assert "R-1" not in (await whole(service.knowledge))["returns"]
            assert (await client.post("/consumers/returns-to-shop/rewind", headers=olga, json={"offset": 0})).status_code == 204
            await until(lambda: bridge.offset == log.end())
            assert await whole(service.knowledge) == before and (await consumers())[0]["set_aside"] == []

            # An offset that the log does not have, and what is no offset: 422, and the bridge stays where it is.
            beyond = await client.post("/consumers/returns-to-shop/rewind", headers=olga, json={"offset": log.end() + 1})
            assert beyond.status_code == 422 and beyond.json() == {"error": "ValueError", "why": f"the log has no offset {log.end() + 1}"}
            for wrong in ({"offset": -1}, {"offset": "the start"}, {}):
                assert (await client.post("/consumers/returns-to-shop/rewind", headers=olga, json=wrong)).status_code == 422, wrong
            assert (await consumers())[0]["offset"] == log.end()
            # A name that no consumer has: 404, in the runtime's words.
            for path, sent in (("/consumers/bridge/retry", None), ("/consumers/bridge/rewind", {"offset": 0})):
                missing = await client.post(path, headers=olga, json=sent)
                assert missing.status_code == 404 and missing.json() == {"error": "UnknownConsumerError", "why": "there is no consumer 'bridge': the consumers are returns-to-shop"}

            # What a role holds is asked at each request.  With the scope to write taken, the operator still sees and no longer rewinds.
            await service.administration.revoke("operator", "runtime.consumers:write")
            assert (await client.post("/consumers/returns-to-shop/rewind", headers=olga, json={"offset": 0})).status_code == 403
            assert (await client.post("/consumers/returns-to-shop/retry", headers=olga)).status_code == 403 and (await consumers())[0]["offset"] == log.end()

            # The API says what the routes are: each takes the token, and each body and answer is a named model.
            spec = (await client.get("/openapi.json")).json()
            routes = {"/consumers": "get", "/consumers/{name}/retry": "post", "/consumers/{name}/rewind": "post"}
            for path, method in routes.items():
                assert spec["paths"][path][method]["security"] == [{"OAuth2PasswordBearer": []}] and spec["paths"][path][method]["tags"] == ["consumers"], path
            for name in ("ConsumerResponse", "SetAsideResponse", "RetryResponse", "Rewind"):
                assert name in spec["components"]["schemas"], name
            assert "204" in spec["paths"]["/consumers/{name}/rewind"]["post"]["responses"]
    # Unmounted: the bridge is no consumer of the runtime any more.
    assert runtime.consumers() == {}
