"""Signing in: a token for a name, a key and a role.

The request is OAuth2's password form, as FastAPI's ``OAuth2PasswordBearer``
expects it, so the "Authorize" button of the documentation page works:
``username`` is the name of the principal, ``password`` is its key, and
``scope`` names the one role that the token is for.  A principal with one
role need not name it.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from tinderbox.identity import RoleNeeded
from tinderbox.rest.deps import Caller, Service

router = APIRouter(tags=["signing in"])


class TokenAnswer(BaseModel):
    """A token, as OAuth2 answers with one."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    """Seconds until the token ends."""
    role: str
    """The role that the token is for."""


class Me(BaseModel):
    """Who a token says is asking, and what that role may do now."""

    principal: str
    role: str
    expires: float
    scopes: list[str]


@router.post("/token")
async def token(form: Annotated[OAuth2PasswordRequestForm, Depends()], service: Service) -> TokenAnswer:
    """A token for the principal `username` with the key `password`, in
    the role that `scope` names."""
    if len(form.scopes) > 1:
        raise RoleNeeded(f"a token is for one role, and 'scope' names {len(form.scopes)}")
    made = await service.token(form.username, form.password, form.scopes[0] if form.scopes else None)
    said = await service.claims(made.text)
    return TokenAnswer(access_token=made.text, expires_in=max(0, round(made.expires - time.time())), role=said.role)


@router.get("/me")
async def me(caller: Caller, service: Service) -> Me:
    """Who is asking, in which role, and the scopes of that role now."""
    scopes = await service.scopes(caller.role)
    return Me(principal=caller.principal, role=caller.role, expires=caller.expires, scopes=[str(one) for one in scopes])
