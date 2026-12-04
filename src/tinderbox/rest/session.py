"""A session for a page in a browser: signing in to a cookie.

    POST /session       the form of POST /token; the token goes into a cookie
    DELETE /session     the browser drops the cookie

The answer says who signed in and does not have the token: the page cannot
read it, so a script that got into the page cannot take it away.  What the
cookie signs, and from which pages, is ``browser.Sessions``'s to say.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm

from tinderbox.identity import RoleNeeded
from tinderbox.rest.auth import Me
from tinderbox.rest.browser import Sessions
from tinderbox.rest.deps import Signed, shared

router = APIRouter(tags=["signing in"])

TheSessions = Annotated[Sessions, Depends(shared(Sessions))]


@router.post("/session")
async def begin(request: Request, response: Response, form: Annotated[OAuth2PasswordRequestForm, Depends()], identity: Signed, sessions: TheSessions) -> Me:
    """Sign the browser in as the principal `username` with the key
    `password`, in the role that `scope` names.  The token is kept in a
    cookie that the browser sends with each request from then on."""
    sessions.check(request)
    if len(form.scopes) > 1:
        raise RoleNeeded(f"a session is for one role, and 'scope' names {len(form.scopes)}")
    made = await identity.token(form.username, form.password, form.scopes[0] if form.scopes else None)
    said = await identity.claims(made.text)
    sessions.keep(response, request, made, time.time())
    return Me(principal=said.principal, role=said.role, expires=said.expires)


@router.delete("/session", status_code=204)
async def end(request: Request, response: Response, sessions: TheSessions) -> None:
    """Sign the browser out: it drops the cookie.  The token is good until
    it ends, for whoever has it; the browser was the only one that did."""
    sessions.check(request)
    sessions.forget(response, request)
