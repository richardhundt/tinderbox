"""Cookie-based session routes for browser frontends.

Endpoints::

    POST /session       OAuth2 password form; stores the issued token in an HttpOnly cookie
    PATCH /session      switches the active role of the signed-in principal without re-entering the key
    DELETE /session     clears the session cookie

Responses return caller metadata without exposing the raw token to page
scripts, mitigating token theft via XSS. Cookie handling and CSRF checks are
delegated to ``browser.Sessions``.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from tinderbox.identity import RoleRequiredError
from tinderbox.rest.auth import Me
from tinderbox.rest.browser import Sessions
from tinderbox.rest.deps import Signed, bearer, shared

router = APIRouter(tags=["signing in"])

TheSessions = Annotated[Sessions, Depends(shared(Sessions))]


class SwitchRole(BaseModel):
    """Request body for switching the active role of an authenticated session."""

    role: str
    """Target role bound to the signed-in principal."""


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
    who = await identity.principal(said.principal)
    sessions.set_cookie(response, request, made, time.time())
    return Me(principal=said.principal, role=said.role, roles=list(who.roles), expires=said.expires)


@router.patch("/session")
async def switch(
    request: Request,
    response: Response,
    body: SwitchRole,
    token: Annotated[str, Depends(bearer)],
    identity: Signed,
    sessions: TheSessions,
) -> Me:
    """Switch the signed-in principal's active role to another bound role
    without re-entering the secret key. Preserves the existing session expiry
    and replaces the HttpOnly session cookie."""
    sessions.require_trusted_origin(request)
    made = await identity.switch(token, body.role)
    said = await identity.claims(made.text)
    who = await identity.principal(said.principal)
    sessions.set_cookie(response, request, made, time.time())
    return Me(principal=said.principal, role=said.role, roles=list(who.roles), expires=said.expires)


@router.delete("/session", status_code=204)
async def end(request: Request, response: Response, sessions: TheSessions) -> None:
    """Sign the browser client out by clearing the session cookie. The token
    itself remains valid until expiry if held elsewhere, though only the
    browser held it via the HttpOnly cookie."""
    sessions.require_trusted_origin(request)
    sessions.clear_cookie(response, request)
