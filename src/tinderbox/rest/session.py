"""Cookie-based session routes for browser frontends.

Endpoints::

    POST /session       OAuth2 password form; stores the issued token in an HttpOnly cookie
    DELETE /session     clears the session cookie

Responses return caller metadata without exposing the raw token to page
scripts, mitigating token theft via XSS. Cookie handling and CSRF checks are
delegated to ``browser.Sessions``.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm

from tinderbox.identity import RoleRequiredError
from tinderbox.rest.auth import Me
from tinderbox.rest.browser import Sessions
from tinderbox.rest.deps import Signed, shared

router = APIRouter(tags=["signing in"])

TheSessions = Annotated[Sessions, Depends(shared(Sessions))]


@router.post("/session")
async def begin(request: Request, response: Response, form: Annotated[OAuth2PasswordRequestForm, Depends()], identity: Signed, sessions: TheSessions) -> Me:
    """Sign a browser client in as principal `username` with key `password` in
    the role named by `scope` (optional if the principal has only one role).
    Stores the issued token in an HttpOnly cookie sent automatically on
    subsequent requests."""
    sessions.require_trusted_origin(request)
    if len(form.scopes) > 1:
        raise RoleRequiredError(f"a session is for one role, and 'scope' names {len(form.scopes)}")
    made = await identity.token(form.username, form.password, form.scopes[0] if form.scopes else None)
    said = await identity.claims(made.text)
    sessions.set_cookie(response, request, made, time.time())
    return Me(principal=said.principal, role=said.role, expires=said.expires)


@router.delete("/session", status_code=204)
async def end(request: Request, response: Response, sessions: TheSessions) -> None:
    """Sign the browser client out by clearing the session cookie. The token
    itself remains valid until expiry if held elsewhere, though only the
    browser held it via the HttpOnly cookie."""
    sessions.require_trusted_origin(request)
    sessions.clear_cookie(response, request)
