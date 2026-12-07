"""Mapping from domain and service exceptions to HTTP JSON responses.

This module makes no authorization or validation decisions. Underlying services
raise typed exceptions, and ``install`` registers FastAPI handlers that map
each exception class to an HTTP status code with a uniform JSON payload::

    {"error": "<ExceptionClassName>", "why": "<message>"}

``OntologyMigrationError`` responses also include a ``"misfits"`` field listing validation
failures.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from charter.model.models import RuleBroken

from tinderbox.gate import UnknownRoleError as GateRoleError
from tinderbox.identity import AuthenticationError, PrincipalExistsError, RoleRequiredError, UnknownPrincipalError
from tinderbox.knowledge import NotFoundError, OntologyMigrationError, QueryParseError, QueryValidationError
from tinderbox.runtime import UnknownConsumerError, UnknownRoleError


class ResourceNotFoundError(LookupError):
    """Raised when a requested resource (such as a turn, record, or parked turn)
    does not exist, typically after a service lookup returns ``None``."""

STATUS: list[tuple[type[Exception], int]] = [
    (AuthenticationError, 401),  # Invalid credentials or bearer token
    (PermissionError, 403),  # Missing scope, unbound role, removed role, or unknown protocol role
    (NotFoundError, 404),
    (ResourceNotFoundError, 404),
    (UnknownRoleError, 404),  # Role not registered in the runtime
    (UnknownConsumerError, 404),  # Consumer not attached to the runtime
    (GateRoleError, 404),
    (UnknownPrincipalError, 404),
    (PrincipalExistsError, 409),
    (RoleRequiredError, 400),
    (QueryParseError, 400),
    (QueryValidationError, 400),
    (RuleBroken, 422),  # Protocol document rejected by the loader
    (ValueError, 422),  # Invalid payload, ontology mismatch, malformed scope, or invalid name
]
"""Mapping of exception classes to HTTP status codes.

If an exception inherits from multiple listed classes, the most specific class
in its method resolution order takes precedence.
"""


def body(error: Exception) -> dict[str, object]:
    payload: dict[str, object] = {"error": type(error).__name__, "why": str(error)}
    if isinstance(error, OntologyMigrationError):
        payload["misfits"] = error.misfits
    return payload


def install(app: FastAPI) -> None:
    """Register exception handlers on ``app`` for every entry in ``STATUS``.

    Responses with status 401 include a ``WWW-Authenticate: Bearer`` header.

    Args:
        app: The FastAPI application to configure.
    """

    def handler(status: int):  # type: ignore[no-untyped-def]
        async def answer(request: Request, error: Exception) -> JSONResponse:
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
            return JSONResponse(body(error), status_code=status, headers=headers)

        return answer

    for kind, status in STATUS:
        app.add_exception_handler(kind, handler(status))
