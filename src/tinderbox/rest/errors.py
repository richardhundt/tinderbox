"""Mapping from domain and service exceptions to HTTP JSON responses.

This module makes no authorization or validation decisions. Underlying services
raise typed exceptions, and ``install`` registers FastAPI handlers that map
each exception class to an HTTP status code with a uniform JSON payload::

    {"error": "<ExceptionClassName>", "why": "<message>"}

``DoesNotFit`` responses also include a ``"misfits"`` field listing validation
failures.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from flint.model.models import RuleBroken

from tinderbox.gate import UnknownRole
from tinderbox.identity import NameTaken, NotSignedIn, RoleNeeded, UnknownPrincipal
from tinderbox.knowledge import DoesNotFit, NotFound, QueryParseError, QueryValidationError
from tinderbox.runtime import UnknownConsumer
from tinderbox.runtime import UnknownRole as NoSuchRole


class NotThere(LookupError):
    """Raised when a requested resource (such as a turn, record, or parked turn)
    does not exist, typically after a service lookup returns ``None``."""

STATUS: list[tuple[type[Exception], int]] = [
    (NotSignedIn, 401),  # no good key, no good token
    (PermissionError, 403),  # the scopes do not allow it; the principal may not act in the role; the role is gone, or is no role of a protocol here
    (NotFound, 404),
    (NotThere, 404),
    (NoSuchRole, 404),  # an operator named a role that the runtime does not have
    (UnknownConsumer, 404),  # an operator named a consumer that is not attached
    (UnknownRole, 404),
    (UnknownPrincipal, 404),
    (NameTaken, 409),
    (RoleNeeded, 400),
    (QueryParseError, 400),
    (QueryValidationError, 400),
    (RuleBroken, 422),  # a protocol document that the loader refuses
    (ValueError, 422),  # what was sent does not fit: the ontology, the form of a scope, a name
]
"""Mapping of exception classes to HTTP status codes.

If an exception inherits from multiple listed classes, the most specific class
in its method resolution order takes precedence.
"""


def body(error: Exception) -> dict[str, object]:
    said: dict[str, object] = {"error": type(error).__name__, "why": str(error)}
    if isinstance(error, DoesNotFit):
        said["misfits"] = error.misfits
    return said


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
