"""The objects that FastAPI passes to a route: who is asking, and the
service that the route is over, as that caller may use it.

Each object is a FastAPI dependency.  A route declares the dependency that
it needs, and so requires a token: no route reads or writes without one.
The token is in the ``Authorization`` header or, in a deployment with
sessions, in the session's cookie (``browser``).

Identity says who is asking, whatever service the route is over, and the
gate says which scopes the caller's role holds.  The service decides what
the caller may do: the knowledge service for ``Seen`` and ``Admin``, and
the runtime for ``AsRole``, ``AsOperator`` and ``Watcher``.  A plugin
shares its service with the app.  When an app has a route but was not
given the route's service, the deployment is at fault.
"""

# No ``from __future__ import annotations`` in this package: FastAPI reads
# the annotations of a route and of a dependency as they are.

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from starlette.requests import HTTPConnection

from tinderbox.gate import Gate, Scopes
from tinderbox.identity import Claims, Identity
from tinderbox.knowledge import Knowledge
from tinderbox.rest.browser import Sessions
from tinderbox.runtime import Acting, Feed, Operating, Runtime
from tinderbox.service import GatedAdministration, KnowledgeService

class Bearer(OAuth2PasswordBearer):
    """The token of a request.  It comes from the ``Authorization``
    header or, when there is no such header and the app has sessions, from
    the session's cookie."""

    async def __call__(self, request: HTTPConnection) -> str | None:
        # A cookie signs a request of HTTP and nothing else that connects.
        if isinstance(request, Request) and "Authorization" not in request.headers:
            sessions = request.app.state.services.get(Sessions)
            if sessions is not None:
                kept = sessions.token(request)
                if kept is not None:
                    return kept
        return await super().__call__(request)


bearer = Bearer(tokenUrl="token", scheme_name="OAuth2PasswordBearer", description="A token from `POST /token`, for one role of a principal.")
"""The token of a request.  This dependency answers a request without a
token with 401, before any route runs."""


class NotShared(RuntimeError):
    """A route needs a service that this app was not given.  The
    deployment has the routes but not the plugin that provides the service
    that they are over."""


def identity(request: Request) -> Identity:
    """Return this app's identity."""
    return request.app.state.identity


Signed = Annotated[Identity, Depends(identity)]


async def claims(token: Annotated[str, Depends(bearer)], identity: Signed) -> Claims:
    """Return who is asking, and in which role, as the token says."""
    return await identity.claims(token)


Caller = Annotated[Claims, Depends(claims)]


def the_gate(request: Request) -> Gate:
    """Return this app's gate."""
    return request.app.state.gate


TheGate = Annotated[Gate, Depends(the_gate)]


async def held(caller: Caller, gate: TheGate) -> Scopes:
    """Return the scopes that the caller's role holds now.  A role that
    the gate does not have does not hold any scope."""
    return await gate.held(caller.role)


Held = Annotated[Scopes, Depends(held)]


def shared[T](kind: type[T]) -> Callable[[Request], T]:
    """Return a dependency that passes a route the service of type *kind*,
    which a plugin shared with the app."""

    def get(request: Request) -> T:
        services = request.app.state.services
        if kind not in services:
            raise NotShared(f"this app was not given a {kind.__name__}")
        return services[kind]

    return get


# -- over the knowledge service ----------------------------------------------------

Service = Annotated[KnowledgeService, Depends(shared(KnowledgeService))]


async def seen(caller: Caller, service: Service) -> Knowledge:
    """Return the knowledge base, as the caller's role may read and write
    it."""
    return await service.seen(caller.role)


Seen = Annotated[Knowledge, Depends(seen)]


async def admin(caller: Caller, service: Service) -> GatedAdministration:
    """Return the administration, as the caller's role may use it."""
    return await service.administer(caller.role)


Admin = Annotated[GatedAdministration, Depends(admin)]

# -- over the runtime ---------------------------------------------------------------

TheRuntime = Annotated[Runtime, Depends(shared(Runtime))]


def acting(caller: Caller, runtime: TheRuntime) -> Acting:
    """Return the runtime, as the caller's role acts in it."""
    return runtime.acting(caller.role)


AsRole = Annotated[Acting, Depends(acting)]


def operating(held: Held, runtime: TheRuntime) -> Operating:
    """Return the runtime, as far as the scopes of the caller's role let
    the caller operate it."""
    return runtime.operating(held)


AsOperator = Annotated[Operating, Depends(operating)]

# -- over the feed of the runtime's log ----------------------------------------------

TheFeed = Annotated[Feed, Depends(shared(Feed))]


def watching(caller: Caller, held: Held, feed: TheFeed) -> Operating | Acting:
    """Return the runtime, as the caller's role watches its log, with the
    scopes that the role holds."""
    return feed.runtime.watching(caller.role, held)


Watcher = Annotated[Operating | Acting, Depends(watching)]
