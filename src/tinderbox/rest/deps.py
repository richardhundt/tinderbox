"""What a route is handed: the service, who is asking, and what that
caller may see and do.

Each is a dependency of FastAPI's.  A route declares the one it needs, and
is then behind a bearer token: there is no route that reads or writes
without one.
"""

# No ``from __future__ import annotations`` in this package: FastAPI reads
# the annotations of a route and of a dependency as they are.

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer

from tinderbox.identity import Claims
from tinderbox.knowledge import Knowledge
from tinderbox.service import GatedAdministration, KnowledgeService

bearer = OAuth2PasswordBearer(tokenUrl="token", description="A token from `POST /token`, for one role of a principal.")
"""The token of a request, from its ``Authorization`` header.  A request
without one is answered 401 here, before any route."""


def service(request: Request) -> KnowledgeService:
    """The service of this app, which its lifespan opened."""
    return request.app.state.service


Service = Annotated[KnowledgeService, Depends(service)]


async def claims(token: Annotated[str, Depends(bearer)], service: Service) -> Claims:
    """Who is asking, and in which role, by the token."""
    return await service.claims(token)


Caller = Annotated[Claims, Depends(claims)]


async def seen(caller: Caller, service: Service) -> Knowledge:
    """The knowledge base, as the caller's role may read and write it."""
    return await service.seen(caller.role)


Seen = Annotated[Knowledge, Depends(seen)]


async def admin(caller: Caller, service: Service) -> GatedAdministration:
    """The administration, as the caller's role may use it."""
    return await service.administer(caller.role)


Admin = Annotated[GatedAdministration, Depends(admin)]
