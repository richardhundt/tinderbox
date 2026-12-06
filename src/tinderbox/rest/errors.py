"""The service's refusals, as HTTP responses.

This module does not decide anything.  The service and its pieces raise an
error with a name, and this module maps each name to a status.  The body is
the same for every error: ``{"error": the name, "why": what the error
says}``.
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
    """The thing that a route was asked for does not exist: a turn, a
    record or a parked turn.  The service reported this by returning
    ``None``."""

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
"""The status of each error class.  When an error is an instance of two of
these classes, the nearer class in the error's method resolution order
decides."""


def body(error: Exception) -> dict[str, object]:
    said: dict[str, object] = {"error": type(error).__name__, "why": str(error)}
    if isinstance(error, DoesNotFit):
        said["misfits"] = error.misfits
    return said


def install(app: FastAPI) -> None:
    """Register a handler on *app* that answers each error class of
    ``STATUS`` with its status."""

    def handler(status: int):  # type: ignore[no-untyped-def]
        async def answer(request: Request, error: Exception) -> JSONResponse:
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
            return JSONResponse(body(error), status_code=status, headers=headers)

        return answer

    for kind, status in STATUS:
        app.add_exception_handler(kind, handler(status))
