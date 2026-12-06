"""Sign-in: a token for a name, a key and a role.

The request is OAuth2's password form, as FastAPI's ``OAuth2PasswordBearer``
expects it, so the "Authorize" button of the documentation page works:
``username`` is the name of the principal, ``password`` is its key, and
``scope`` names the one role that the token is for.  A principal with only
one role does not have to name it.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from tinderbox.identity import RoleNeeded
from tinderbox.rest.deps import Caller, Signed

router = APIRouter(tags=["signing in"])


class TokenAnswer(BaseModel):
    """A token, in the form of OAuth2's token response."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    """The number of seconds until the token expires."""
    role: str
    """The role that the token is for."""


class Me(BaseModel):
    """The principal that a token names, its role, and when the token
    expires."""

    principal: str
    role: str
    expires: float


@router.post("/token")
async def token(form: Annotated[OAuth2PasswordRequestForm, Depends()], identity: Signed) -> TokenAnswer:
    """Return a token for the principal `username` with the key
    `password`, in the role that `scope` names."""
    if len(form.scopes) > 1:
        raise RoleNeeded(f"a token is for one role, and 'scope' names {len(form.scopes)}")
    made = await identity.token(form.username, form.password, form.scopes[0] if form.scopes else None)
    said = await identity.claims(made.text)
    return TokenAnswer(access_token=made.text, expires_in=max(0, round(made.expires - time.time())), role=said.role)


@router.get("/me")
async def me(caller: Caller) -> Me:
    """Return who is asking, and in which role.

    To learn what that role may do, ask the service that the role acts on:
    `GET /scopes` for the knowledge base."""
    return Me(principal=caller.principal, role=caller.role, expires=caller.expires)
