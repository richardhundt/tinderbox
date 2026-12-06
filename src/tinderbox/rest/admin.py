"""The administration over HTTP: the ontology, the roles and their grants,
and the principals.

Each route requires a scope on one of the pieces' own nouns:
``ontology``, ``grants`` or ``principals``.  The service refuses what the
scopes do not allow; this module only passes on what the request sent.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Body
from pydantic import BaseModel, Field

from tinderbox.knowledge import Ontology
from tinderbox.rest.deps import Admin

router = APIRouter(tags=["administration"])


class Grant(BaseModel):
    """A scope of a role."""

    role: str = Field(description="A role of a loaded protocol, `Refund/support`, or a name outside any protocol.")
    scope: str = Field(description="`noun:verb`: an entity type or `*`, and `read`, `write` or `*`.")


class Loaded(BaseModel):
    protocol: str


class NewPrincipal(BaseModel):
    name: str
    key: str | None = Field(default=None, description="The key of the principal.  Left out, one is made.")


class Keyed(BaseModel):
    """A principal and its key.  The response shows the key only this once."""

    name: str
    key: str


class NewKey(BaseModel):
    key: str | None = Field(default=None, description="The new key.  Left out, one is made.")


class Role(BaseModel):
    role: str


class PrincipalAnswer(BaseModel):
    name: str
    roles: list[str]


# -- the ontology ----------------------------------------------------------------------


@router.put("/ontology", status_code=204)
async def replace_ontology(ontology: Ontology, admin: Admin) -> None:
    """Replace the ontology.

    The service refuses the new ontology, and names what does not fit it,
    when an entity or a link that is already stored has no place in it.
    Requires `knowledge.ontology:write`."""
    await admin.replace_ontology(ontology)


# -- roles and grants ------------------------------------------------------------------


@router.get("/roles")
async def roles(admin: Admin) -> list[str]:
    """List each role of the loaded protocols.  Requires `gate.grants:read`."""
    return await admin.roles()


@router.post("/protocols", status_code=201)
async def load(document: Annotated[dict[str, Any], Body(description="A protocol document of flint-lang, with a verdict that shows the protocol safe.")], admin: Admin) -> Loaded:
    """Load a protocol, so that its roles can hold grants.  Requires
    `gate.grants:write`."""
    return Loaded(protocol=await admin.load(document))


@router.delete("/protocols/{protocol}", status_code=204)
async def forget(protocol: str, admin: Admin) -> None:
    """Forget the roles of a protocol.  Their grants stay, as stale grants.
    Requires `gate.grants:write`."""
    await admin.forget(protocol)


@router.get("/grants")
async def grants(admin: Admin) -> dict[str, list[str]]:
    """List each role that has a grant, with its scopes.  Requires
    `gate.grants:read`."""
    return {role: [str(scope) for scope in scopes] for role, scopes in (await admin.grants()).items()}


@router.get("/grants/stale")
async def stale(admin: Admin) -> list[Grant]:
    """List the grants that the loaded protocols and the ontology no longer
    support.  Requires `gate.grants:read`."""
    return [Grant(role=role, scope=scope) for role, scope in await admin.stale()]


@router.put("/grants", status_code=204)
async def grant(given: Grant, admin: Admin) -> None:
    """Grant a scope to a role.  Requires `gate.grants:write`."""
    await admin.grant(given.role, given.scope)


@router.delete("/grants", status_code=204)
async def revoke(given: Grant, admin: Admin) -> None:
    """Revoke a scope from a role.  Requires `gate.grants:write`."""
    await admin.revoke(given.role, given.scope)


# -- principals ------------------------------------------------------------------------


@router.get("/principals")
async def principals(admin: Admin) -> list[PrincipalAnswer]:
    """List each principal and the roles that it may act in.  Requires
    `identity.principals:read`."""
    return [PrincipalAnswer(name=one.name, roles=list(one.roles)) for one in await admin.principals()]


@router.post("/principals", status_code=201)
async def add(given: NewPrincipal, admin: Admin) -> Keyed:
    """Add a principal.  The response holds its key, and only this
    response does.  Requires `identity.principals:write`."""
    return Keyed(name=given.name, key=await admin.add(given.name, given.key))


@router.post("/principals/{name}/key")
async def rekey(name: str, admin: Admin, given: NewKey | None = None) -> Keyed:
    """Give a principal a new key.  The response holds the new key, and
    only this response does.  Every token that was made with the old key
    has ended.  Requires `identity.principals:write`."""
    return Keyed(name=name, key=await admin.rekey(name, given.key if given is not None else None))


@router.delete("/principals/{name}", status_code=204)
async def remove(name: str, admin: Admin) -> None:
    """Remove a principal.  Requires `identity.principals:write`."""
    await admin.remove(name)


@router.put("/principals/{name}/roles", status_code=204)
async def bind(name: str, given: Role, admin: Admin) -> None:
    """Bind a principal to a role, so that it may act in the role.
    Requires `identity.principals:write`."""
    await admin.bind(name, given.role)


@router.delete("/principals/{name}/roles", status_code=204)
async def unbind(name: str, given: Role, admin: Admin) -> None:
    """Unbind a principal from a role.  Every token of the principal in
    that role has ended.  Requires `identity.principals:write`."""
    await admin.unbind(name, given.role)
