"""Administration HTTP routes for the ontology, protocols, grants, and principals.

Every route requires a scope on the corresponding administrative noun:
``ontology``, ``grants``, or ``principals``. Authorization is enforced by the
underlying service; this module only forwards requests.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Body
from pydantic import BaseModel, Field

from tinderbox.knowledge import Ontology
from tinderbox.rest.deps import Admin

router = APIRouter(tags=["administration"])


class Grant(BaseModel):
    """A role-to-scope grant binding."""

    role: str = Field(description="A role of a loaded protocol, `Refund/support`, or a name outside any protocol.")
    scope: str = Field(description="`noun:verb`: an entity type or `*`, and `read`, `write` or `*`.")


class LoadedProtocolResponse(BaseModel):
    protocol: str


class NewPrincipal(BaseModel):
    name: str
    key: str | None = Field(default=None, description="The key of the principal.  Left out, one is made.")


class CreatedPrincipalResponse(BaseModel):
    """A principal and its secret key. The key is returned only in this response."""

    name: str
    key: str


class NewKey(BaseModel):
    key: str | None = Field(default=None, description="The new key.  Left out, one is made.")


class Role(BaseModel):
    role: str


class PrincipalResponse(BaseModel):
    name: str
    roles: list[str]


# -- Ontology ------------------------------------------------------------------------


@router.put("/ontology", status_code=204)
async def replace_ontology(ontology: Ontology, admin: Admin) -> None:
    """Replace the ontology.

    Rejected if any stored entity or link is incompatible with the new
    ontology, listing the incompatible items in the error response.
    Requires `knowledge.ontology:write`."""
    await admin.replace_ontology(ontology)


# -- Roles and grants ----------------------------------------------------------------


@router.get("/roles")
async def roles(admin: Admin) -> list[str]:
    """List all roles defined by the loaded protocols. Requires `gate.grants:read`."""
    return await admin.roles()


@router.post("/protocols", status_code=201)
async def load(document: Annotated[dict[str, Any], Body(description="A protocol document of flint-lang, with a verdict that shows the protocol safe.")], admin: Admin) -> LoadedProtocolResponse:
    """Load a verified protocol document so its roles can hold grants.
    Requires `gate.grants:write`."""
    return LoadedProtocolResponse(protocol=await admin.load(document))


@router.delete("/protocols/{protocol}", status_code=204)
async def forget(protocol: str, admin: Admin) -> None:
    """Unload a protocol's roles. Existing grants remain as stale grants.
    Requires `gate.grants:write`."""
    await admin.forget(protocol)


@router.get("/grants")
async def grants(admin: Admin) -> dict[str, list[str]]:
    """List every role that holds at least one grant along with its scopes.
    Requires `gate.grants:read`."""
    return {role: [str(scope) for scope in scopes] for role, scopes in (await admin.grants()).items()}


@router.get("/grants/stale")
async def stale(admin: Admin) -> list[Grant]:
    """List grants no longer backed by any loaded protocol or ontology type.
    Requires `gate.grants:read`."""
    return [Grant(role=role, scope=scope) for role, scope in await admin.stale()]


@router.put("/grants", status_code=204)
async def grant(body: Grant, admin: Admin) -> None:
    """Grant a scope to a role. Requires `gate.grants:write`."""
    await admin.grant(body.role, body.scope)


@router.delete("/grants", status_code=204)
async def revoke(body: Grant, admin: Admin) -> None:
    """Revoke a scope from a role. Requires `gate.grants:write`."""
    await admin.revoke(body.role, body.scope)


# -- Principals ----------------------------------------------------------------------


@router.get("/principals")
async def principals(admin: Admin) -> list[PrincipalResponse]:
    """List all principals and the roles each is bound to.
    Requires `identity.principals:read`."""
    return [PrincipalResponse(name=one.name, roles=list(one.roles)) for one in await admin.principals()]


@router.post("/principals", status_code=201)
async def add(body: NewPrincipal, admin: Admin) -> CreatedPrincipalResponse:
    """Create a principal. The generated or supplied key is returned only in
    this response. Requires `identity.principals:write`."""
    return CreatedPrincipalResponse(name=body.name, key=await admin.add(body.name, body.key))


@router.post("/principals/{name}/key")
async def rekey(name: str, admin: Admin, body: NewKey | None = None) -> CreatedPrincipalResponse:
    """Rotate a principal's key. The new key is returned only in this response,
    and all tokens issued under the previous key are immediately invalidated.
    Requires `identity.principals:write`."""
    return CreatedPrincipalResponse(name=name, key=await admin.rekey(name, body.key if body is not None else None))


@router.delete("/principals/{name}", status_code=204)
async def remove(name: str, admin: Admin) -> None:
    """Delete a principal. Requires `identity.principals:write`."""
    await admin.remove(name)


@router.put("/principals/{name}/roles", status_code=204)
async def bind(name: str, body: Role, admin: Admin) -> None:
    """Bind a principal to a role so it can authenticate in that role.
    Requires `identity.principals:write`."""
    await admin.bind(name, body.role)


@router.delete("/principals/{name}/roles", status_code=204)
async def unbind(name: str, body: Role, admin: Admin) -> None:
    """Unbind a principal from a role, immediately invalidating all tokens for
    that principal in that role. Requires `identity.principals:write`."""
    await admin.unbind(name, body.role)
