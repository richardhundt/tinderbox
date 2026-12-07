"""The routes over the runtime (``docs/runtime.md``, TURN-1 to TURN-7): a
deployment of the returns desk with a person at support, under the kernel,
and a client on the same loop as the runtime, as uvicorn is.

No test reaches a model.  Support has no actor: a principal with a token
for ``Refund/support`` acts as it over HTTP.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import rest_data
from charter.ail import Charters
from charter.document import ProtocolDocument
from rest_data import request

from tinderbox.gate import Gate, SqliteGrantStore, UnknownNounError
from tinderbox.identity import Identity
from firebox import BadEntry, Clash, Entry, Kernel, NotActive, NotProvided, plugins, Unmet
from tinderbox.log import Log, SqliteLog
from tinderbox.rest import GatePlugin, RestApp, app_over, consumers, turns
from tinderbox.rest.deps import MissingServiceError
from tinderbox.runtime import Runtime, load_protocol

OPERATES = ("runtime.log:read", "runtime.parked:read", "runtime.parked:write", "runtime.consumers:read", "runtime.consumers:write")
"""What the role `operator` of the tests holds: each scope of the runtime's own nouns."""

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = ROOT / "examples" / "returns-desk" / "refund.protocol.json"
R1 = {"returnId": "R-1"}


def desk(*more: Entry) -> list[Entry]:
    """The returns desk with a person at support: an identity and a gate
    of its own, the app with the routes over the runtime, and functions
    at the customer and the carrier."""
    return [
        Entry(id="identity", name="identity", config={"directory": "who"}),
        Entry(id="gate", name="gate", config={"directory": "scopes"}),
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "desk.state"}),
        Entry(id="runtime", name="rest_data:QuickRuntime", config={"protocols": [str(DOCUMENT)], "retry": {"attempts": 1}}),
        Entry(id="rest", name="rest", config={"title": "The returns desk"}),
        Entry(id="turns", name="runtime-routes"),
        Entry(id="customer", name="function", config={"role": "Refund/customer", "function": "rest_data:shipping_customer"}),
        Entry(id="carrier", name="function", config={"role": "Refund/carrier", "function": "rest_data:waiting_carrier"}),
        *more,
    ]


@pytest.fixture
def keys(tmp_path: Path) -> dict[str, str]:
    """An identity and a gate, each in a directory of its own, as their
    operator made them from a shell: a principal for each role that a test
    acts as, and its key; and what each role holds.  The role `operator`
    operates the deployment.  Finance, a role of the protocol, may see the
    parked turns and no more."""
    made: dict[str, str] = {}

    async def make() -> None:
        with Identity.create(tmp_path / "who") as identity:
            for name, role in (("alice", "Refund/support"), ("carl", "Refund/customer"), ("olga", "operator"), ("eve", "Order/buyer")):
                made[name] = await identity.add(name)
                await identity.bind(name, role)
            await identity.bind("alice", "Refund/finance")
        with Gate.create(tmp_path / "scopes") as gate:
            await gate.load(load_protocol(DOCUMENT))
            for scope in OPERATES:
                await gate.grant("operator", scope)
            await gate.grant("Refund/finance", "runtime.parked:read")

    asyncio.run(make())
    rest_data.MENDED.clear()
    return made


Client = Callable[[str], httpx.AsyncClient]


@asynccontextmanager
async def serving(tmp_path: Path, keys: dict[str, str], *more: Entry) -> AsyncIterator[tuple[Kernel, httpx.AsyncClient, dict[str, dict[str, str]]]]:
    """The deployment, running, and a client of its app; with it, the
    header of each principal, signed in over HTTP."""
    async with Kernel(plugins(desk(*more)), root=tmp_path) as kernel:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=kernel.get(RestApp).build()), base_url="http://desk") as client:
            headers: dict[str, dict[str, str]] = {}
            for name in keys:
                role = {"scope": "Refund/support"} if name == "alice" else {}
                answer = await client.post("/token", data={"username": name, "password": keys[name], **role})
                assert answer.status_code == 200, answer.text
                headers[name] = {"Authorization": f"Bearer {answer.json()['access_token']}"}
            yield kernel, client, headers


async def until(condition: Callable[[], bool], *, within: float = 5.0) -> None:
    async with asyncio.timeout(within):
        while not condition():
            await asyncio.sleep(0.01)


def filled(turn: dict[str, Any], message: str, out: dict[str, Any]) -> dict[str, Any]:
    """The transaction of *message* of a turn as the app gave it, with
    *out* supplied: what a client makes of a template."""
    template = next(one for one in turn["templates"] if one["message"] == message)
    return {"protocol": template["protocol"], "message": message, "keys": template["keys"], "out": out}


async def begun(client: httpx.AsyncClient, header: dict[str, str], number: int) -> None:
    """The customer begins return *number* over HTTP."""
    opening = (await client.get("/opening", headers=header)).json()
    answer = await client.post("/messages", headers=header, json={"transaction": filled(opening, "RequestReturn", request(number))})
    assert answer.status_code == 201, answer.text


async def test_turn_1_a_caller_sees_the_turns_of_the_role_of_its_token(tmp_path: Path, keys: dict[str, str]) -> None:
    async with serving(tmp_path, keys) as (kernel, client, headers):
        runtime = kernel.get(Runtime)
        protocol, _ = runtime.role("Refund/support")
        assert (await client.get("/turns", headers=headers["alice"])).json() == []
        for number in (1, 2, 3):
            await begun(client, headers["carl"], number)
        turns = (await client.get("/turns", headers=headers["alice"])).json()
        # A turn for each return, the one that began first here first: the role by the name of its protocol, the enactment, the templates, the record.
        assert [(one["role"], one["protocol"], one["keys"]) for one in turns] == [("Refund/support", protocol.content_hash, {"returnId": f"R-{number}"}) for number in (1, 2, 3)]
        assert sorted(turns[0]) == ["keys", "protocol", "record", "role", "templates"] and {one["message"] for one in turns[0]["templates"]} == {"Approve", "Reject"}
        assert turns[0]["record"] == runtime.host.record(protocol.content_hash, "support", R1)
        assert [one["keys"] for one in (await client.get("/turns", headers=headers["alice"], params={"limit": 2})).json()] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
        assert (await client.get("/turns", headers=headers["alice"], params={"limit": 0})).status_code == 422
        # The customer's token sees the customer's turns, which are none now, and nothing of support's.
        assert (await client.get("/turns", headers=headers["carl"])).json() == []
        # No token: 401.  A token for a role that is no role of a protocol here, an operator's too: 403, in the runtime's words.
        assert (await client.get("/turns")).status_code == 401
        for name in ("eve", "olga"):
            refused = await client.get("/turns", headers=headers[name])
            assert refused.status_code == 403 and refused.json()["error"] == "UnauthorizedRoleError" and "is no role of a protocol here" in refused.json()["why"]
        # Signing in is the identity's, and says who and in which role; a principal with two roles names the one.
        me = (await client.get("/me", headers=headers["alice"])).json()
        assert (me["principal"], me["role"]) == ("alice", "Refund/support")
        other = await client.post("/token", data={"username": "alice", "password": keys["alice"], "scope": "Refund/finance"})
        assert other.json()["role"] == "Refund/finance" and (await client.get("/turns", headers={"Authorization": f"Bearer {other.json()['access_token']}"})).json() == []


async def test_turn_2_a_filled_template_is_sent_as_the_role_and_the_engines_word_is_the_status(tmp_path: Path, keys: dict[str, str]) -> None:
    async with serving(tmp_path, keys) as (kernel, client, headers):
        log = kernel.get(Log)
        await begun(client, headers["carl"], 1)
        [turn] = (await client.get("/turns", headers=headers["alice"])).json()
        approve = filled(turn, "Approve", {"decision": "approved", "label": "DHL-RET-R-1"})
        reject = filled(turn, "Reject", {"decision": "rejected", "rejection": "worn", "settlement": "none"})

        # Accepted: 201, with where the entry is; and the entry says who sent it.
        sent = await client.post("/messages", headers=headers["alice"], json={"transaction": approve})
        assert sent.status_code == 201 and sent.json()["outcome"]["outcome"] == "accepted" and sent.json()["offset"] == 2 and sent.json()["delivery"]["outcome"] == "accepted"
        assert log.read(2, 1)[0].value["envelope"] == {"by": "alice"}
        # The same message again, a second click: 200, and nothing is written.
        again = await client.post("/messages", headers=headers["alice"], json={"transaction": approve})
        assert again.status_code == 200 and again.json() == {"outcome": {"outcome": "duplicate"}, "offset": None, "delivery": None}
        # A message that the record does not allow any more, the second tab: 409, with the engine's reasons.
        late = await client.post("/messages", headers=headers["alice"], json={"transaction": reject})
        assert late.status_code == 409 and late.json()["outcome"]["outcome"] == "refused" and {"parameter": "decision", "reason": "already known"} in late.json()["outcome"]["reasons"]
        # What is no transaction of the role: 422.  The engine says so, or the host does.
        assert (await client.post("/messages", headers=headers["alice"], json={"transaction": {**approve, "out": "nothing"}})).json()["outcome"]["outcome"] == "malformed"
        for wrong, said in (
            ({**approve, "out": "nothing"}, None),
            ({**approve, "message": "Ship", "out": {"shippedAt": "2026-11-04T09:00:00Z"}}, "'support' does not send 'Ship'"),
            ({**approve, "protocol": "sha256:another"}, "a message of 'Refund/support' is of protocol 'Refund'"),
        ):
            refused = await client.post("/messages", headers=headers["alice"], json={"transaction": wrong})
            assert refused.status_code == 422 and (said is None or said in refused.json()["why"])
        assert (await client.post("/messages", headers=headers["alice"], json={"message": "Approve"})).status_code == 422
        # Another role's token cannot send it: the customer does not send ``Approve``.
        assert (await client.post("/messages", headers=headers["carl"], json={"transaction": approve})).status_code == 422
        assert (await client.post("/messages", json={"transaction": approve})).status_code == 401
        # The runtime goes on from what a person sent: the customer, a function, ships.
        await until(lambda: any(kept.value["kind"] == "sent" and kept.value["message"]["message"] == "Ship" for kept in log.read(0, 100)))
        assert [kept.value["envelope"] for kept in log.read(0, 100) if kept.value["kind"] == "sent"][:2] == [{"by": "carl"}, {"by": "alice"}]


async def test_turn_3_a_role_begins_an_enactment_and_reads_its_record(tmp_path: Path, keys: dict[str, str]) -> None:
    async with serving(tmp_path, keys) as (kernel, client, headers):
        # The customer can begin a return; support cannot.
        opening = await client.get("/opening", headers=headers["carl"])
        assert opening.status_code == 200 and opening.json()["keys"] == {} and [one["message"] for one in opening.json()["templates"]] == ["RequestReturn"]
        nothing = await client.get("/opening", headers=headers["alice"])
        assert nothing.status_code == 404 and nothing.json() == {"error": "ResourceNotFoundError", "why": "'Refund/support' can begin no enactment"}
        await begun(client, headers["carl"], 1)
        # A seed is a JSON object; this protocol takes none but an empty one.
        assert (await client.get("/opening", headers=headers["carl"], params={"seed": "{}"})).status_code == 200
        assert (await client.get("/opening", headers=headers["carl"], params={"seed": "[1]"})).status_code == 422

        # Its record of one enactment, by the keys of the enactment.
        record = await client.get("/record", headers=headers["alice"], params={"keys": json.dumps(R1)})
        assert record.status_code == 200 and record.json()["entry"] == R1
        for wrong, status in (({"returnId": "R-9"}, 404), ({}, 404), ([1], 422), ("R-1", 422)):
            assert (await client.get("/record", headers=headers["alice"], params={"keys": json.dumps(wrong)})).status_code == status
        assert (await client.get("/record", headers=headers["alice"], params={"keys": "{not json"})).status_code == 422
        assert (await client.get("/record", headers=headers["alice"])).status_code == 422
        assert (await client.get("/record", params={"keys": json.dumps(R1)})).status_code == 401


async def test_turn_4_an_operator_releases_a_parked_turn_while_the_deployment_runs(tmp_path: Path, keys: dict[str, str]) -> None:
    async with serving(tmp_path, keys) as (kernel, client, headers):
        runtime, log = kernel.get(Runtime), kernel.get(Log)
        await begun(client, headers["carl"], 1)
        [turn] = (await client.get("/turns", headers=headers["alice"])).json()
        assert (await client.post("/messages", headers=headers["alice"], json={"transaction": filled(turn, "Approve", {"decision": "approved", "label": "DHL-RET-R-1"})})).status_code == 201
        # The customer ships; the carrier's endpoint is down, and its turn is parked at the first ask.
        await until(lambda: len(runtime.parked()) == 1)

        # Only who holds the scope to read the parked turns sees them: the gate says what the role of the token holds.
        for name in ("alice", "carl", "eve"):
            refused = await client.get("/parked", headers=headers[name])
            assert refused.status_code == 403 and refused.json() == {"error": "PermissionDeniedError", "why": "no scope lets a caller read runtime.parked: it takes runtime.parked:read"}
        assert (await client.get("/parked")).status_code == 401
        # A role of a protocol can hold one too.  Finance may see the parked turns, and may not release one.
        signed = await client.post("/token", data={"username": "alice", "password": keys["alice"], "scope": "Refund/finance"})
        finance = {"Authorization": f"Bearer {signed.json()['access_token']}"}
        assert len((await client.get("/parked", headers=finance)).json()) == 1
        kept = await client.post("/parked/release", headers=finance, json={"role": "Refund/carrier", "keys": R1})
        assert kept.status_code == 403 and kept.json()["why"] == "no scope lets a caller write runtime.parked: it takes runtime.parked:write" and len(runtime.parked()) == 1
        # What a role holds is asked at each request: a grant that is taken is gone from the next, with the same token.
        gate = kernel.get(Gate)
        await gate.revoke("Refund/finance", "runtime.parked:read")
        assert (await client.get("/parked", headers=finance)).status_code == 403
        parked = (await client.get("/parked", headers=headers["olga"])).json()
        assert [(one["role"], one["keys"], one["error"], one["reason"], one["attempts"]) for one in parked] == [("Refund/carrier", R1, "NoMessageError", "exhausted", 1)]

        # What is not parked: 404.  A role that the runtime does not have: 404.  Somebody who is no operator: 403.
        for wrong in ({"role": "Refund/carrier", "keys": {"returnId": "R-9"}}, {"role": "Refund/support", "keys": R1}, {"role": "Refund/nobody", "keys": R1}):
            assert (await client.post("/parked/release", headers=headers["olga"], json=wrong)).status_code == 404
        assert (await client.post("/parked/release", headers=headers["alice"], json={"role": "Refund/carrier", "keys": R1})).status_code == 403
        assert (await client.post("/parked/release", headers=headers["olga"], json={"role": "Refund/carrier"})).status_code == 422

        # Released while the deployment runs, when the endpoint is mended: the carrier is asked at once, with no restart.
        rest_data.MENDED.append(True)
        released = await client.post("/parked/release", headers=headers["olga"], json={"role": "Refund/carrier", "keys": R1})
        assert released.status_code == 204 and (await client.get("/parked", headers=headers["olga"])).json() == []
        await until(lambda: any(kept.value["kind"] == "sent" and kept.value["message"]["message"] == "Received" for kept in log.read(0, 100)))
        assert (await client.post("/parked/release", headers=headers["olga"], json={"role": "Refund/carrier", "keys": R1})).status_code == 404
        # It is the person's turn again: support can refund now.
        [turn] = (await client.get("/turns", headers=headers["alice"])).json()
        assert {one["message"] for one in turn["templates"]} == {"Refund", "Escalate"}


async def test_turn_5_the_api_says_what_it_is_and_has_the_routes_of_what_the_deployment_names(tmp_path: Path, keys: dict[str, str]) -> None:
    async with serving(tmp_path, keys) as (kernel, client, headers):
        spec = (await client.get("/openapi.json")).json()
        assert spec["info"]["title"] == "The returns desk"
        # Signing in, and the routes over the runtime; no route over the knowledge service, which this deployment does not have.
        assert sorted(spec["paths"]) == ["/consumers", "/consumers/{name}/retry", "/consumers/{name}/rewind", "/me", "/messages", "/opening", "/parked", "/parked/release", "/record", "/token", "/turns"]
        # This deployment has no consumer of its log, and an operator is told so.
        assert (await client.get("/consumers", headers=headers["olga"])).json() == []
        open_routes = sorted(f"{method.upper()} {path}" for path, item in spec["paths"].items() for method, said in item.items() if said.get("security") != [{"OAuth2PasswordBearer": []}])
        assert open_routes == ["POST /token"]
        for name in ("TurnResponse", "Message", "SendResponse", "ParkedTurnResponse", "Release", "TokenResponse", "Me"):
            assert name in spec["components"]["schemas"], name
        # Each status of a sent message is in the document.
        assert sorted(spec["paths"]["/messages"]["post"]["responses"]) == ["200", "201", "409", "422"]
        assert (await client.get("/entities/Order/O-1", headers=headers["alice"])).status_code == 404
        assert (await client.get("/scopes", headers=headers["alice"])).status_code == 404


async def test_turn_6_the_plugins_of_the_surface(tmp_path: Path, keys: dict[str, str]) -> None:
    kernel = Kernel(plugins(desk()), root=tmp_path)
    assert kernel.order() == ["identity", "gate", "log", "state", "runtime", "rest", "turns", "customer", "carrier"]
    async with kernel:
        rest, identity, gate = kernel.get(RestApp), kernel.get(Identity), kernel.get(Gate)
        # The identity and the gate, each of a directory under the root: the app signs in by the one and asks the other what
        # a role holds, and its routes are over the runtime that was shared with it.
        assert rest.identity is identity and rest.gate is gate and rest.services == {Runtime: kernel.get(Runtime)} and rest.routers == [turns.router, consumers.router]
        assert type(kernel.plugins["gate"]) is GatePlugin and rest.build().state.gate is gate
        # The app can carry the runtime, so the gate is told of the runtime's own nouns for as long as the app is mounted.
        assert gate.owned == {"runtime": {"log", "parked", "consumers"}}
        with pytest.raises(UnknownNounError, match="is not a noun of 'runtime': it has consumers, log, parked"):
            await gate.grant("operator", "runtime.turns:read")
        assert [one.name for one in await identity.principals()] == ["alice", "carl", "eve", "olga"]
        # One service of a kind.
        with pytest.raises(ValueError, match="the app has a Runtime already"):
            with rest.share(Runtime, kernel.get(Runtime)):
                pass
    # Unmounted: the routes and the service are taken away, the gate is not told of the runtime's nouns any more, and
    # the identity and the gate are closed.
    assert rest.routers == [] and rest.services == {} and gate.owned == {}
    with pytest.raises(Exception, match="closed"):
        await gate.grants()
    with pytest.raises(NotProvided):
        kernel.get(Identity)
    with pytest.raises(Exception, match="closed"):
        await identity.principals()

    # The app needs an identity; the routes need the app and the runtime.
    without = [entry for entry in desk() if entry.id != "identity"]
    with pytest.raises(Unmet, match="'rest' needs Identity"):
        Kernel(plugins(without), root=tmp_path).check()
    # And a gate: what a caller's role holds is asked of it.
    with pytest.raises(Unmet, match="'rest' needs Gate"):
        Kernel(plugins([entry for entry in desk() if entry.id != "gate"]), root=tmp_path).check()
    # There is no list of operators in the runtime's settings any more: who operates is who holds the scopes.
    with pytest.raises(BadEntry, match="operators"):
        plugins([Entry(id="runtime", name="runtime", config={"protocols": [str(DOCUMENT)], "operators": ["operator"]})])
    with pytest.raises(Unmet, match="'turns' needs Runtime"):
        Kernel(plugins([entry for entry in desk() if entry.id in ("identity", "gate", "rest", "turns")]), root=tmp_path).check()
    # An identity that is not there is said when the plugin is mounted.
    with pytest.raises(NotActive, match="has no identity"):
        await Kernel(plugins([Entry(id="identity", name="identity", config={"directory": "nowhere"})]), root=tmp_path).start(strict=True)
    # And so is a gate that is not there.
    with pytest.raises(NotActive):
        await Kernel(plugins([Entry(id="gate", name="gate", config={"directory": "nowhere"})]), root=tmp_path).start(strict=True)
    # Two plugins that each provide an identity: refused before anything is mounted.
    twice = [*desk(), Entry(id="knowledge", name="knowledge-server", config={"directory": "kb"})]
    with pytest.raises(Clash, match="both provide Identity"):
        await Kernel(plugins(twice), root=tmp_path).start()
    # Routes without what they are over: a fault of the deployment, said by its name at the first request.
    async with Kernel(plugins([entry for entry in desk() if entry.id in ("identity", "gate", "rest")]), root=tmp_path) as kernel:
        rest = kernel.get(RestApp)
        with rest.include(turns.router):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=rest.build()), base_url="http://desk") as client:
                token = (await client.post("/token", data={"username": "carl", "password": keys["carl"]})).json()["access_token"]
                with pytest.raises(MissingServiceError, match="this app was not given a Runtime"):
                    await client.get("/turns", headers={"Authorization": f"Bearer {token}"})


ORDER = """
protocol Order {
  roles { buyer: Agent; seller: Agent; }
  bindings {
    orderId: String @key @external;
    budget: Decimal(8, 2) @external;
    item: String;
    price: Decimal(8, 2);
  }
  messages {
    buyer -> seller.Ask { in orderId; in budget; out item; }
    seller -> buyer.Quote { in orderId; in item; out price; }
  }
}
"""


async def test_turn_7_an_enactment_with_a_seed_is_begun_with_it(tmp_path: Path, keys: dict[str, str]) -> None:
    # A protocol with external parameters: the seed of an enactment comes with the message that begins it.
    order = ProtocolDocument.from_json(Charters().documents(ORDER)["Order"]).protocol
    seed = {"orderId": "O-1", "budget": "100.00"}
    with SqliteLog.create(tmp_path / "orders.sqlite") as log, Identity.open(tmp_path / "who") as identity:
        runtime = Runtime(log, [order])
        app = app_over(identity, Gate(SqliteGrantStore.create(tmp_path / "none.sqlite")), {Runtime: runtime}, [turns.router])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://orders") as client:
            token = (await client.post("/token", data={"username": "eve", "password": keys["eve"]})).json()["access_token"]
            eve = {"Authorization": f"Bearer {token}"}
            # The turn that begins the enactment of a seed: its template reads what the seed has.
            opening = await client.get("/opening", headers=eve, params={"seed": json.dumps(seed)})
            assert opening.status_code == 200 and opening.json()["keys"] == {"orderId": "O-1"}
            ask = filled(opening.json(), "Ask", {"item": "Trail Runner shoes"})
            # Sent with its seed: accepted, and the entry has the seed.  Sent without: the engine does not take it.
            assert (await client.post("/messages", headers=eve, json={"transaction": ask})).status_code != 201
            sent = await client.post("/messages", headers=eve, json={"transaction": ask, "seed": seed})
            assert sent.status_code == 201 and log.read(0, 1)[0].value["seed"] == {"budget": "100.00", "orderId": "O-1"}
            record = await client.get("/record", headers=eve, params={"keys": json.dumps({"orderId": "O-1"})})
            assert record.status_code == 200 and record.json()["seed"] == {"budget": "100.00", "orderId": "O-1"}


async def test_wildcard_all_roles_session_unions_scopes_and_preserves_sender_role(tmp_path: Path, keys: dict[str, str]) -> None:
    """A ``scope="*"`` token holds the union of scopes explicitly granted to the
    principal's bound roles (never inventing ungranted scopes), aggregates turns
    across bound protocol roles, and resolves the exact declared sender role on
    ``POST /messages`` while rejecting messages for unbound roles."""
    async with serving(tmp_path, keys) as (kernel, client, headers):
        identity, log = kernel.get(Identity), kernel.get(Log)
        # alice is bound to Refund/support and Refund/finance (NOT Refund/customer, NOT operator).
        signed = await client.post("/token", data={"username": "alice", "password": keys["alice"], "scope": "*"})
        assert signed.status_code == 200 and signed.json()["role"] == "*"
        alice_all = {"Authorization": f"Bearer {signed.json()['access_token']}"}

        # Union of scopes: Refund/finance holds runtime.parked:read (so GET /parked succeeds),
        # but neither role holds runtime.parked:write (so POST /parked/release is STILL 403!).
        assert (await client.get("/parked", headers=alice_all)).status_code == 200
        assert (await client.post("/parked/release", headers=alice_all, json={"role": "Refund/carrier", "keys": R1})).status_code == 403

        # Unbinding Refund/finance revokes runtime.parked:read immediately on the next request.
        await identity.unbind("alice", "Refund/finance")
        assert (await client.get("/parked", headers=alice_all)).status_code == 403
        await identity.bind("alice", "Refund/finance")

        # GET /opening requires ?role= for "*" and refuses unbound roles with 403.
        assert (await client.get("/opening", headers=alice_all)).status_code == 422
        assert (await client.get("/opening", headers=alice_all, params={"role": "Refund/customer"})).status_code == 403

        # Bind alice to Refund/customer too: now she can open as customer AND approve as support with ZERO switching.
        await identity.bind("alice", "Refund/customer")
        opened = await client.get("/opening", headers=alice_all, params={"role": "Refund/customer"})
        assert opened.status_code == 200 and opened.json()["role"] == "Refund/customer"
        req = filled(opened.json(), "RequestReturn", request(99))
        sent_req = await client.post("/messages", headers=alice_all, json={"transaction": req})
        assert sent_req.status_code == 201, sent_req.text

        # GET /turns aggregates turns across alice's bound roles (Refund/support now has R-99!).
        all_turns = (await client.get("/turns", headers=alice_all)).json()
        support_turn = next(t for t in all_turns if t["role"] == "Refund/support" and t["keys"] == {"returnId": "R-99"})
        approve = filled(support_turn, "Approve", {"decision": "approved", "label": "DHL-R-99"})
        sent_app = await client.post("/messages", headers=alice_all, json={"transaction": approve})
        assert sent_app.status_code == 201, sent_app.text

        # Verify the Charter log recorded exact protocol sender roles + by="alice".
        entries = [e.value for e in log.read(0, 50) if e.value.get("kind") == "sent"]
        by_msg = {e["message"]["message"]: (e["role"], e["envelope"]["by"]) for e in entries}
        assert by_msg["RequestReturn"] == ("customer", "alice")
        assert by_msg["Approve"] == ("support", "alice")

        # Bind alice to operator too (mix of non-protocol + protocol roles, like a superuser):
        # GET /turns skips non-protocol roles cleanly instead of raising UnauthorizedRoleError.
        await identity.bind("alice", "operator")
        mixed_turns = await client.get("/turns", headers=alice_all)
        assert mixed_turns.status_code == 200
        # And Runtime.watching_roles works for both operator+roles (full log) and multi-protocol-roles (union).
        runtime = kernel.get(Runtime)
        from tinderbox.gate import Gate
        gate = kernel.get(Gate)
        op_watcher = runtime.watching_roles(("operator", "Refund/support"), await gate.effective_scopes_for(("operator", "Refund/support")))
        assert all(op_watcher.can_see(e) for e in log.read(0, 50))
        multi_watcher = runtime.watching_roles(("Refund/support", "Refund/customer"), await gate.effective_scopes_for(("Refund/support", "Refund/customer")))
        seen_roles = {e.value.get("role") for e in log.read(0, 50) if multi_watcher.can_see(e)}
        assert seen_roles == {"customer", "support"}
        await identity.unbind("alice", "operator")

        # Unbind Refund/customer: attempting to submit a customer message now fails with 403!
        await identity.unbind("alice", "Refund/customer")
        req2 = filled(opened.json(), "RequestReturn", request(100))
        assert (await client.post("/messages", headers=alice_all, json={"transaction": req2})).status_code == 403
