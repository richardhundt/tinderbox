"""FastAPI dependency providers for authentication, scopes, and service lookup.

Every protected route declares a dependency from this module and therefore
requires a valid token, supplied via the ``Authorization`` header or—when
browser sessions are enabled—via the session cookie (``browser``).

``Identity`` authenticates the caller and ``Gate`` resolves the scopes held by
the caller's role. Each underlying service enforces authorization:
``KnowledgeService`` backs ``ScopedKnowledge`` and ``Admin``, while ``Runtime`` backs
``RoleDep``, ``OperatorDep``, and ``Watcher``. Plugins register their services on
app state; hitting a route whose backing service was not registered raises
``MissingServiceError`` to signal a deployment misconfiguration.
"""

# Avoid ``from __future__ import annotations`` in this package: FastAPI evaluates
# route and dependency type annotations at runtime.

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from starlette.requests import HTTPConnection

from tinderbox.gate import Gate, Scopes
from tinderbox.identity import Claims, Identity
from tinderbox.knowledge import Knowledge
from tinderbox.rest.browser import Sessions
from tinderbox.runtime import Feed, MultiRoleWatcher, OperatorClient, RoleClient, Runtime
from tinderbox.service import GatedAdministration, KnowledgeService

class Bearer(OAuth2PasswordBearer):
    """OAuth2 bearer token extractor with optional session-cookie fallback.

    Reads the token from the ``Authorization`` header. If that header is absent
    and the application has ``Sessions`` enabled, falls back to the session
    cookie on HTTP requests.
    """

    async def __call__(self, request: HTTPConnection) -> str | None:
        # Session cookies apply only to HTTP requests, not other connection types.
        if isinstance(request, Request) and "Authorization" not in request.headers:
            sessions = request.app.state.services.get(Sessions)
            if sessions is not None:
                kept = sessions.token(request)
                if kept is not None:
                    return kept
        return await super().__call__(request)


bearer = Bearer(tokenUrl="token", scheme_name="OAuth2PasswordBearer", description="A token from `POST /token`, for one role of a principal.")
"""FastAPI dependency that extracts the bearer token or rejects with HTTP 401."""


class MissingServiceError(RuntimeError):
    """Raised when a route requires a service type not registered on the app.

    Indicates a misconfigured deployment where routes were mounted without the
    plugin providing their backing service.
    """


def identity(request: Request) -> Identity:
    """Return the application's ``Identity`` instance."""
    return request.app.state.identity


Signed = Annotated[Identity, Depends(identity)]


async def claims(token: Annotated[str, Depends(bearer)], identity: Signed) -> Claims:
    """Verify the request's bearer token and return the caller's claims."""
    return await identity.claims(token)


Caller = Annotated[Claims, Depends(claims)]


def get_gate(request: Request) -> Gate:
    """Return the application's ``Gate`` instance."""
    return request.app.state.gate


TheGate = Annotated[Gate, Depends(get_gate)]


async def caller_scopes(caller: Caller, gate: TheGate) -> Scopes:
    """Return the scopes currently held by the caller's active role(s).

    Returns an empty ``Scopes`` set if none of the roles are known to the gate.
    """
    return await gate.effective_scopes_for(caller.roles)


Held = Annotated[Scopes, Depends(caller_scopes)]


def shared[T](kind: type[T]) -> Callable[[Request], T]:
    """Create a FastAPI dependency that resolves a shared service by type.

    Args:
        kind: The registered service class to retrieve from ``app.state.services``.

    Returns:
        A dependency callable returning the service instance, or raising
        ``MissingServiceError`` if ``kind`` is not registered.
    """

    def get(request: Request) -> T:
        services = request.app.state.services
        if kind not in services:
            raise MissingServiceError(f"this app was not given a {kind.__name__}")
        return services[kind]

    return get


# -- Knowledge service dependencies -----------------------------------------------

Service = Annotated[KnowledgeService, Depends(shared(KnowledgeService))]


async def scoped_knowledge(caller: Caller, service: Service) -> Knowledge:
    """Return a view of the knowledge base scoped to the caller's role(s)."""
    return await service.for_roles(caller.roles)


ScopedKnowledge = Annotated[Knowledge, Depends(scoped_knowledge)]


async def admin(caller: Caller, service: Service) -> GatedAdministration:
    """Return the administration facade scoped to the caller's role(s)."""
    return await service.administer_for(caller.roles)


Admin = Annotated[GatedAdministration, Depends(admin)]

# -- Runtime dependencies ---------------------------------------------------------

TheRuntime = Annotated[Runtime, Depends(shared(Runtime))]


def role_client(caller: Caller, runtime: TheRuntime) -> RoleClient:
    """Return a runtime handle bound to act as the caller's role."""
    return runtime.acting(caller.role)


RoleDep = Annotated[RoleClient, Depends(role_client)]


def operator_client(scopes: Held, runtime: TheRuntime) -> OperatorClient:
    """Return an operator handle for the runtime gated by the caller's scopes."""
    return runtime.operating(scopes)


OperatorDep = Annotated[OperatorClient, Depends(operator_client)]

# -- Runtime log feed dependencies ------------------------------------------------

TheFeed = Annotated[Feed, Depends(shared(Feed))]


def log_watcher(caller: Caller, scopes: Held, feed: TheFeed) -> OperatorClient | RoleClient | MultiRoleWatcher:
    """Return a log-watching handle for the caller's role(s) and current scopes."""
    return feed.runtime.watching_roles(caller.roles, scopes)


Watcher = Annotated[OperatorClient | RoleClient | MultiRoleWatcher, Depends(log_watcher)]
