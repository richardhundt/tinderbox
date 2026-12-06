"""Authentication routes: OAuth2 password-grant token issuance and caller lookup.

Uses FastAPI's ``OAuth2PasswordRequestForm`` so the interactive OpenAPI UI's
Authorize flow works out of the box: ``username`` is the principal name,
``password`` is its key, and ``scope`` specifies the single role for the token
(optional if the principal is bound to only one role).
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from tinderbox.identity import RoleRequiredError
from tinderbox.rest.deps import Caller, Signed

router = APIRouter(tags=["signing in"])


class TokenResponse(BaseModel):
    """OAuth2 bearer token response."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    """Seconds remaining until the token expires."""
    role: str
    """Role bound to this token."""


class Me(BaseModel):
    """Authenticated principal, active role, all bound roles, and token expiration timestamp."""

    principal: str
    role: str
    roles: list[str]
    expires: float


@router.post("/token")
async def token(form: Annotated[OAuth2PasswordRequestForm, Depends()], identity: Signed) -> TokenResponse:
    """Issue a bearer token for principal `username` and key `password`,
    scoped to the role in `scope` (optional if the principal has only one role)."""
    if len(form.scopes) > 1:
        raise RoleRequiredError(f"a token is for one role, and 'scope' names {len(form.scopes)}")
    made = await identity.token(form.username, form.password, form.scopes[0] if form.scopes else None)
    said = await identity.claims(made.text)
    return TokenResponse(access_token=made.text, expires_in=max(0, round(made.expires - time.time())), role=said.role)


@router.get("/me")
async def me(caller: Caller, identity: Signed) -> Me:
    """Return the authenticated principal, active role, bound roles, and token expiry.

    To inspect what the role is permitted to do, query the relevant service
    (for example, `GET /scopes` for the knowledge base)."""
    who = await identity.principal(caller.principal)
    return Me(principal=caller.principal, role=caller.role, roles=list(who.roles), expires=caller.expires)
