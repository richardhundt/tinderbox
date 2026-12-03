"""What a route is handed: who is asking, and the service that the route
is over, as that caller may use it.

Each is a dependency of FastAPI's.  A route declares the one it needs, and
is then behind a bearer token: there is no route that reads or writes
without one.

Who is asking is identity's to say, whatever the route is over.  What the
caller may do is the service's: the knowledge service for ``Seen`` and
``Admin``, the runtime for ``AsRole``, ``AsOperator`` and ``Watcher``.  A plugin shares
its service with the app, and a route of an app that was not given the
service is a fault of the deployment.
"""

# No ``from __future__ import annotations`` in this package: FastAPI reads
# the annotations of a route and of a dependency as they are.

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer

from tinderbox.identity import Claims, Identity
from tinderbox.knowledge import Knowledge
from tinderbox.runtime import Acting, Feed, Operating, Runtime
from tinderbox.service import GatedAdministration, KnowledgeService

bearer = OAuth2PasswordBearer(tokenUrl="token", description="A token from `POST /token`, for one role of a principal.")
"""The token of a request, from its ``Authorization`` header.  A request
without one is answered 401 here, before any route."""


class NotShared(RuntimeError):
    """A route needs a service that this app was not given: the deployment
    has the routes and not the plugin that brings what they are over."""


def identity(request: Request) -> Identity:
    """The identity of this app."""
    return request.app.state.identity


Signed = Annotated[Identity, Depends(identity)]


async def claims(token: Annotated[str, Depends(bearer)], identity: Signed) -> Claims:
    """Who is asking, and in which role, by the token."""
    return await identity.claims(token)


Caller = Annotated[Claims, Depends(claims)]


def shared[T](kind: type[T]) -> Callable[[Request], T]:
    """A dependency that hands a route the service of the type *kind*,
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
    """The knowledge base, as the caller's role may read and write it."""
    return await service.seen(caller.role)


Seen = Annotated[Knowledge, Depends(seen)]


async def admin(caller: Caller, service: Service) -> GatedAdministration:
    """The administration, as the caller's role may use it."""
    return await service.administer(caller.role)


Admin = Annotated[GatedAdministration, Depends(admin)]

# -- over the runtime ---------------------------------------------------------------

TheRuntime = Annotated[Runtime, Depends(shared(Runtime))]


def acting(caller: Caller, runtime: TheRuntime) -> Acting:
    """The runtime, as the caller's role acts in it."""
    return runtime.acting(caller.role)


AsRole = Annotated[Acting, Depends(acting)]


def operating(caller: Caller, runtime: TheRuntime) -> Operating:
    """The runtime, as the caller's role operates it."""
    return runtime.operating(caller.role)


AsOperator = Annotated[Operating, Depends(operating)]

# -- over the feed of the runtime's log ----------------------------------------------

TheFeed = Annotated[Feed, Depends(shared(Feed))]


def watching(caller: Caller, feed: TheFeed) -> Operating | Acting:
    """The runtime, as the caller's role watches its log."""
    return feed.runtime.watching(caller.role)


Watcher = Annotated[Operating | Acting, Depends(watching)]
