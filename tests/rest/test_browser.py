"""The app for a page in a browser (``docs/server.md``, SESSION-1 to
SESSION-4 and CORS-1 to CORS-2): the returns desk with a person at support,
under the kernel, with the plugins ``session`` and ``cors``.

A browser is stood for by what it sends: the cookie that it was given, and
the headers ``Origin`` and ``Sec-Fetch-Site`` that say where a page is
from.  The client keeps cookies as a browser does.
"""

from __future__ import annotations

import asyncio
import time
from http.cookies import Morsel, SimpleCookie
from pathlib import Path
from typing import Any

import httpx
import pytest
from rest_data import request
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from test_events import Stream, free_port
from test_turns import desk, filled, keys, serving  # noqa: F401  (``keys`` is a fixture)

from tinderbox.identity import Identity
from firebox import BadEntry, Entry, Kernel, Unmet, plugins
from tinderbox.log import Log
from tinderbox.rest import Cors, Origins, RestApp, SessionRoutes, Sessions, WebServer, session
from tinderbox.rest.browser import origin

SESSION = Entry(id="session", name="session")
UI = "http://localhost:5173"
CORS = Entry(id="cors", name="cors", config={"origins": [UI]})
COOKIE = "tinderbox_session"


def cookie_of(answer: httpx.Response, name: str = COOKIE) -> Morsel[str]:
    """The cookie that *answer* sets, as a browser reads it."""
    return SimpleCookie(answer.headers["set-cookie"])[name]


async def signed_in(client: httpx.AsyncClient, keys: dict[str, str], name: str, **more: str) -> httpx.Response:  # noqa: F811
    answer = await client.post("/session", data={"username": name, "password": keys[name], **more})
    assert answer.status_code == 200, answer.text
    return answer


async def sent(client: httpx.AsyncClient, number: int, **headers: str) -> httpx.Response:
    """The customer begins return *number*, with *headers* and whatever
    cookie the client has."""
    opening = (await client.get("/opening", headers={key: value for key, value in headers.items() if key == "Authorization"})).json()
    return await client.post("/messages", headers=headers, json={"transaction": filled(opening, "RequestReturn", request(number))})


async def test_session_1_a_page_signs_in_to_a_cookie_that_it_cannot_read(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, SESSION) as (kernel, client, _):
        before = time.time()
        answer = await signed_in(client, keys, "carl")
        # The answer says who signed in, in which role and until when: what ``GET /me`` says.  The token is not in it.
        said = answer.json()
        assert sorted(said) == ["expires", "principal", "role", "roles"] and (said["principal"], said["role"], said["roles"]) == ("carl", "Refund/customer", ["Refund/customer"])
        kept = cookie_of(answer)
        assert kept.value not in answer.text and len(kept.value) > 40
        # The cookie holds a token of the identity, for that principal and role.
        claims = await kernel.get(Identity).claims(kept.value)
        assert (claims.principal, claims.role, claims.expires) == ("carl", "Refund/customer", said["expires"])
        # A page cannot read it, a page of another site does not send it, it is for each path, and it ends when the token does.
        assert kept["httponly"] is True and kept["samesite"] == "strict" and kept["path"] == "/"
        assert round(claims.expires - time.time()) - 1 <= int(kept["max-age"]) <= round(claims.expires - before) + 1
        # Over HTTP it is not held back to HTTPS: a deployment on this machine has none.
        assert kept["secure"] == ""

        # The form is the one of ``POST /token``: a principal with two roles names one in ``scope``, and one only.
        assert cookie_of(await signed_in(client, keys, "alice", scope="Refund/finance")).value != kept.value
        assert (await client.get("/me")).json()["role"] == "Refund/finance"
        for scope, why in (({}, None), ({"scope": "Refund/support Refund/finance"}, "a session is for one role, and 'scope' names 2")):
            refused = await client.post("/session", data={"username": "alice", "password": keys["alice"], **scope})
            assert refused.status_code == 400 and refused.json()["error"] == "RoleRequiredError" and "set-cookie" not in refused.headers
            assert why is None or refused.json()["why"] == why
        # A wrong key and a name that there is not are 401, in the same words, and no cookie.
        wrong = [await client.post("/session", data={"username": name, "password": key}) for name, key in (("carl", "not the key"), ("nobody", keys["carl"]))]
        assert [one.status_code for one in wrong] == [401, 401] and wrong[0].json() == wrong[1].json()
        assert all("set-cookie" not in one.headers for one in wrong)

        # Over HTTPS the cookie goes over HTTPS only.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=kernel.get(RestApp).build()), base_url="https://desk") as secure:
            assert cookie_of(await signed_in(secure, keys, "carl"))["secure"] is True


async def test_session_2_the_cookie_signs_a_request_that_has_no_header(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, SESSION) as (kernel, client, headers):
        log = kernel.get(Log)
        # With no header and no cookie a request is answered as it was before there were sessions.
        nobody = await client.get("/me")
        assert nobody.status_code == 401 and nobody.json() == {"detail": "Not authenticated"} and nobody.headers["www-authenticate"] == "Bearer"
        await signed_in(client, keys, "carl")
        # Each route takes the cookie where it took the header: who is asking, a read, and a write.
        assert (await client.get("/me")).json()["principal"] == "carl"
        assert (await client.get("/opening")).status_code == 200
        assert (await sent(client, 1)).status_code == 201 and log.end() == 3
        # A request with a header is signed by the header, whatever the cookie says.
        assert (await client.get("/me", headers=headers["olga"])).json()["principal"] == "olga"
        refused = await client.get("/me", headers={"Authorization": "Bearer not-a-token"})
        assert refused.status_code == 401 and refused.json()["error"] == "InvalidTokenError"

        # Signing out: the browser is told to drop the cookie, and the next request is not signed.
        out = await client.delete("/session")
        assert out.status_code == 204 and cookie_of(out).value == "" and cookie_of(out)["max-age"] == "0" and cookie_of(out)["path"] == "/"
        assert COOKIE not in client.cookies and (await client.get("/me")).status_code == 401
        assert (await client.delete("/session")).status_code == 204

        # A cookie that holds no good token is 401, as a header with one is.
        client.cookies.set(COOKIE, "not-a-token")
        bad = await client.get("/me")
        assert bad.status_code == 401 and bad.json()["error"] == "InvalidTokenError" and bad.headers["www-authenticate"] == "Bearer"


async def test_session_2_the_stream_of_events_takes_the_cookie_as_an_event_source_sends_it(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    # A stream does not end, so this is the real web server on a port of this machine, as for the stream's own rules.
    made = plugins([*desk(SESSION, CORS), Entry(id="events", name="event-routes"), Entry(id="webserver", name="webserver", config={"port": free_port()})])
    webserver = made["webserver"]
    assert isinstance(webserver, WebServer)
    async with Kernel(made, root=tmp_path):
        async with asyncio.timeout(5):
            while webserver.server is None or not webserver.server.started:
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{webserver.port}", timeout=5) as client:
            assert (await client.get("/events")).status_code == 401
            await signed_in(client, keys, "carl")
            # An ``EventSource`` of a page at a named origin sends the cookie and no header of its own making.
            async with client.stream("GET", "/events", params={"from": "earliest"}, headers={"Origin": UI, "Accept": "text/event-stream"}) as response:
                assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
                assert response.headers["access-control-allow-origin"] == UI and response.headers["access-control-allow-credentials"] == "true"
                assert (await sent(client, 1)).status_code == 201
                # The customer's own entry, as the token in the cookie says who is reading (offset 0 is host.protocol/1).
                (id, data), = await Stream(response).take(1)
                assert id == "1" and (data["entry"]["kind"], data["entry"]["role"]) == ("sent", "customer")


async def test_session_3_a_write_by_cookie_is_taken_from_a_page_that_the_deployment_trusts(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, SESSION, CORS) as (kernel, client, headers):
        log = kernel.get(Log)
        await signed_in(client, keys, "carl")
        number = 0
        for said, taken in (
            # A browser says where the page is from.  The app's own pages may write, and a request that no page made.
            ({"Sec-Fetch-Site": "same-origin"}, True),
            ({"Sec-Fetch-Site": "none"}, True),
            ({"Sec-Fetch-Site": "same-origin", "Origin": "http://desk"}, True),
            # Another site's page may not; nor a page of the same site at another origin, which the cookie itself does not hold back.
            ({"Sec-Fetch-Site": "cross-site", "Origin": "http://elsewhere.example"}, False),
            ({"Sec-Fetch-Site": "same-site", "Origin": "http://localhost:9999"}, False),
            ({"Sec-Fetch-Site": "cross-site"}, False),
            # An origin that the deployment names in ``cors`` may, in whatever letters.
            ({"Sec-Fetch-Site": "same-site", "Origin": UI}, True),
            ({"Sec-Fetch-Site": "cross-site", "Origin": "HTTP://LOCALHOST:5173"}, True),
            # A browser that does not say is held to its ``Origin`` against the host that it asked.
            ({"Origin": "http://desk"}, True),
            ({"Origin": "https://desk:8443"}, False),
            ({"Origin": "http://elsewhere.example"}, False),
            ({"Origin": "null"}, False),
            # With neither, no browser sent it: a program that keeps cookies.
            ({}, True),
        ):
            number, before = number + 1, log.end()
            answer = await sent(client, number, **said)
            if taken:
                expected = before + (3 if before == 0 else 2)
                assert answer.status_code == 201 and log.end() == expected, said
            else:
                # Refused, in words that name the page, and nothing is written.
                assert answer.status_code == 403 and answer.json()["error"] == "CrossSiteRequestError" and log.end() == before, said
                where = said.get("Origin") or "another site"
                assert answer.json()["why"] == f"a POST with the cookie of a session came from a page of {where}, which this deployment does not name"

        # A read is not asked where its page is from: what it answers, another origin's page cannot read.
        assert (await client.get("/me", headers={"Sec-Fetch-Site": "cross-site", "Origin": "http://elsewhere.example"})).status_code == 200
        # A write that is signed by a header is not asked either: a page of another site has no token to put there.
        number += 1
        assert (await sent(client, number, **headers["carl"], **{"Sec-Fetch-Site": "cross-site", "Origin": "http://elsewhere.example"})).status_code == 201

        # Signing in and out are writes too: another site's page cannot sign this browser in, or out.
        elsewhere = {"Sec-Fetch-Site": "cross-site", "Origin": "http://elsewhere.example"}
        for refused in (await client.post("/session", data={"username": "olga", "password": keys["olga"]}, headers=elsewhere), await client.delete("/session", headers=elsewhere)):
            assert refused.status_code == 403 and refused.json()["error"] == "CrossSiteRequestError" and "set-cookie" not in refused.headers
        assert (await client.get("/me")).json()["principal"] == "carl"
        assert (await client.post("/session", data={"username": "olga", "password": keys["olga"]}, headers={"Sec-Fetch-Site": "same-site", "Origin": UI})).status_code == 200

    # With no ``cors`` the app trusts its own pages only.
    async with serving(tmp_path, keys, SESSION) as (kernel, client, _):
        await signed_in(client, keys, "carl")
        assert (await sent(client, 90, **{"Sec-Fetch-Site": "same-site", "Origin": UI})).status_code == 403
        assert (await sent(client, 90, **{"Sec-Fetch-Site": "same-origin"})).status_code == 201


class Other(Sessions):
    """Sessions of a deployment that takes a write from wherever."""

    def is_trusted_origin(self, request: Any) -> bool:
        return True


class OtherSessions(SessionRoutes):
    def sessions(self) -> Sessions:
        return Other("other")


async def test_session_4_the_plugin(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, Entry(id="session", name="session", config={"cookie": "desk"})) as (kernel, client, _):
        rest, plugin = kernel.get(RestApp), kernel.plugins["session"]
        # The plugin needs the app.  It shares the sessions with it, by the name of its settings, and adds the two routes.
        assert type(plugin) is SessionRoutes and plugin.needs == (RestApp,)
        sessions = rest.services[Sessions]
        assert type(sessions) is Sessions and sessions.cookie == "desk" and session.router in rest.routers
        assert cookie_of(await signed_in(client, keys, "carl"), "desk").value != ""
        paths = (await client.get("/openapi.json")).json()["paths"]
        assert sorted(paths["/session"]) == ["delete", "patch", "post"] and paths["/session"]["post"]["tags"] == ["signing in"]
        # A route is behind the token as before, under the name that the API had for it.
        assert paths["/me"]["get"]["security"] == [{"OAuth2PasswordBearer": []}]
        # The cookie of another name signs nothing.
        client.cookies.clear()
        client.cookies.set(COOKIE, "whatever")
        assert (await client.get("/me")).status_code == 401
    # Unmounted: the routes and the sessions are taken away.
    assert rest.routers == [] and rest.services == {}

    # Without the plugin there is no session: no route, and a cookie signs nothing.
    async with serving(tmp_path, keys) as (kernel, client, headers):
        assert (await client.post("/session", data={"username": "carl", "password": keys["carl"]})).status_code == 404
        client.cookies.set(COOKIE, headers["carl"]["Authorization"].removeprefix("Bearer "))
        assert (await client.get("/me")).status_code == 401
    # A subclass changes a step: what reads and writes the cookie.
    async with serving(tmp_path, keys, Entry(id="session", name="test_browser:OtherSessions")) as (kernel, client, _):
        assert cookie_of(await signed_in(client, keys, "carl"), "other").value != ""
        assert (await sent(client, 91, **{"Sec-Fetch-Site": "cross-site"})).status_code == 201

    # Without the app there are no sessions; and a cookie has a name.
    with pytest.raises(Unmet, match="needs RestApp"):
        Kernel(plugins([Entry(id="identity", name="identity", config={"directory": "who"}), Entry(id="gate", name="gate", config={"directory": "scopes"}), SESSION]), root=tmp_path).check()
    with pytest.raises(BadEntry, match=r"the settings of 'session' \(session\) do not fit"):
        plugins([Entry(id="session", name="session", config={"cookie": ""})])


async def test_cors_1_a_page_of_an_origin_that_the_deployment_names_may_call_the_app(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, SESSION, CORS) as (kernel, client, headers):
        # Before a request with a token or a body, a browser asks.  The answer names the origin, and allows the cookie,
        # the method and the headers that were asked for.
        asked = await client.options("/messages", headers={"Origin": UI, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type,last-event-id"})
        assert asked.status_code == 200 and asked.headers["access-control-allow-origin"] == UI and asked.headers["access-control-allow-credentials"] == "true"
        assert "POST" in asked.headers["access-control-allow-methods"] and "DELETE" in asked.headers["access-control-allow-methods"]
        assert asked.headers["access-control-allow-headers"] == "authorization,content-type,last-event-id"
        # Each answer to that origin says that its page may read it, with the cookie: by a header, by the cookie,
        # and an answer that is an error too, so that the page reads what was wrong.
        await signed_in(client, keys, "carl")
        for answer, status in (
            (await client.get("/me", headers={"Origin": UI, **headers["olga"]}), 200),
            (await client.get("/me", headers={"Origin": UI}), 200),
            (await client.get("/me", headers={"Origin": UI, "Authorization": "Bearer not-a-token"}), 401),
            (await sent(client, 1, **{"Origin": "http://localhost:9999", "Sec-Fetch-Site": "same-site"}), 403),
        ):
            assert answer.status_code == status
            named = answer.request.headers["origin"] == UI
            # A page of an origin that is not named gets no such line, and a browser then keeps the answer from it.
            assert answer.headers.get("access-control-allow-origin") == (UI if named else None), status
            assert not named or answer.headers["access-control-allow-credentials"] == "true"
            assert "Origin" in answer.headers["vary"]
        # Another origin's question is refused, and a request with no ``Origin`` is answered as it was.
        other = await client.options("/messages", headers={"Origin": "http://elsewhere.example", "Access-Control-Request-Method": "POST"})
        assert other.status_code == 400 and "access-control-allow-origin" not in other.headers
        plain = await client.get("/me", headers=headers["olga"])
        assert plain.status_code == 200 and "access-control-allow-origin" not in plain.headers

    # Without the plugin no origin is named: a browser's question has no answer, and no page of another origin reads one.
    async with serving(tmp_path, keys, SESSION) as (kernel, client, headers):
        assert (await client.options("/messages", headers={"Origin": UI, "Access-Control-Request-Method": "POST"})).status_code == 405
        assert "access-control-allow-origin" not in (await client.get("/me", headers={"Origin": UI, **headers["olga"]})).headers


class Marked:
    """A middleware that writes its mark into a header of each answer,
    after what the ones inside it wrote."""

    def __init__(self, app: ASGIApp, mark: str) -> None:
        self.app, self.mark = app, mark

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = httpx.Headers(message["headers"])
                message["headers"] = [*[(key, value) for key, value in message["headers"] if key != b"x-marks"], (b"x-marks", (headers.get("x-marks", "") + self.mark).encode())]
            await send(message)

        await self.app(scope, receive, marked)


async def test_cors_2_the_plugin_and_what_is_put_around_the_app(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, CORS) as (kernel, client, _):
        rest, plugin = kernel.get(RestApp), kernel.plugins["cors"]
        # The plugin needs the app.  It shares the origins of its settings with it, and puts Starlette's middleware around it.
        assert type(plugin) is Cors and plugin.needs == (RestApp,)
        origins = rest.services[Origins]
        assert type(origins) is Origins and origins.origins == (UI,) and UI in origins and "http://localhost:9999" not in origins and None not in origins
        assert [one.cls for one in rest.middleware] == [CORSMiddleware]
        assert rest.middleware[0].kwargs == {"allow_origins": [UI], "allow_credentials": True, "allow_methods": ["*"], "allow_headers": ["*"]}
    # Unmounted: nothing is around the app, and no origin is named.
    assert rest.middleware == [] and rest.services == {}

    # What is put around the app has each answer after the routes, an error's too; the first that is put is the outermost.
    with rest.wrap(Middleware(Marked, mark="a")), rest.wrap(Middleware(Marked, mark="b")):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=rest.build()), base_url="http://desk") as client:
            assert [(await client.get(path)).headers["x-marks"] for path in ("/me", "/nothing-here")] == ["ba", "ba"]
    assert rest.middleware == []

    # An origin is a scheme, a host and a port.  What is none is refused when the deployment is read, and so is no origin at all.
    assert origin("HTTPS://Desk.Example:8443") == "https://desk.example:8443"
    for given, why in (
        (["*"], "'*' is not an origin"),
        (["http://localhost:5173/"], "'http://localhost:5173/' is not an origin"),
        (["http://*.example.com"], "'http://*.example.com' is not an origin"),
        (["localhost:5173"], "'localhost:5173' is not an origin"),
        (["ftp://files.example"], "'ftp://files.example' is not an origin"),
        ([UI, "http://localhost:5173?x=1"], "'http://localhost:5173?x=1' is not an origin"),
        (["http://localhost:5173#top"], "'http://localhost:5173#top' is not an origin"),
        (["http://"], "'http://' is not an origin"),
        ([], "List should have at least 1 item"),
    ):
        with pytest.raises(BadEntry, match=r"the settings of 'cors' \(cors\) do not fit") as refused:
            plugins([Entry(id="cors", name="cors", config={"origins": given})])
        assert why in str(refused.value), given
    with pytest.raises(Unmet, match="needs RestApp"):
        Kernel(plugins([CORS]), root=tmp_path).check()


async def test_session_switch_changes_active_role_without_key_and_preserves_expiry(tmp_path: Path, keys: dict[str, str]) -> None:  # noqa: F811
    async with serving(tmp_path, keys, SESSION) as (kernel, client, _):
        # Unauthenticated switch is 401.
        assert (await client.patch("/session", json={"role": "Refund/support"})).status_code == 401

        # Alice holds both Refund/finance and Refund/support.
        first = await signed_in(client, keys, "alice", scope="Refund/finance")
        said = first.json()
        assert (said["principal"], said["role"]) == ("alice", "Refund/finance")
        assert sorted(said["roles"]) == ["Refund/finance", "Refund/support"]
        first_cookie = cookie_of(first).value

        # Switch to Refund/support without re-sending her key.
        switched = await client.patch("/session", json={"role": "Refund/support"})
        assert switched.status_code == 200, switched.text
        body = switched.json()
        assert (body["principal"], body["role"], body["expires"]) == ("alice", "Refund/support", said["expires"])
        assert sorted(body["roles"]) == ["Refund/finance", "Refund/support"]
        assert cookie_of(switched).value != first_cookie
        assert (await client.get("/me")).json()["role"] == "Refund/support"

        # Switching to an unbound role is 403 and leaves the active role intact.
        refused = await client.patch("/session", json={"role": "Refund/customer"})
        assert refused.status_code == 403 and refused.json()["error"] == "RoleNotBoundError"
        assert (await client.get("/me")).json()["role"] == "Refund/support"

        # Cross-site PATCH /session is refused by CSRF check.
        cross = await client.patch("/session", json={"role": "Refund/finance"}, headers={"Origin": "https://evil.example"})
        assert cross.status_code == 403 and cross.json()["error"] == "CrossSiteRequestError"
        assert (await client.get("/me")).json()["role"] == "Refund/support"

        # Switching into and signing in with scope="*" (all bound roles) works over cookies too.
        all_roles = await client.patch("/session", json={"role": "*"})
        assert all_roles.status_code == 200 and all_roles.json()["role"] == "*"
        assert (await client.get("/me")).json()["role"] == "*"
        assert (await client.get("/parked")).status_code == 200
        signed_all = await signed_in(client, keys, "alice", scope="*")
        assert signed_all.json()["role"] == "*"
        assert (await client.get("/me")).json()["role"] == "*"
