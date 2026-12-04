"""The administration over HTTP: the ontology, the roles and their grants,
and the principals.

Each route is behind a scope on one of the pieces' own nouns:
``ontology``, ``grants`` or ``principals``.  The service refuses; this
only carries what was sent.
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
    """A principal and its key.  The key is shown this once."""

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
    """Replace the ontology.  Refused, with what does not fit, when an
    entity or a link that is there has no place in the new one.  Takes
    `knowledge.ontology:write`."""
    await admin.replace_ontology(ontology)


# -- roles and grants ------------------------------------------------------------------


@router.get("/roles")
async def roles(admin: Admin) -> list[str]:
    """Each role of the protocols that are loaded.  Takes `gate.grants:read`."""
    return await admin.roles()


@router.post("/protocols", status_code=201)
async def load(document: Annotated[dict[str, Any], Body(description="A protocol document of flint-lang, with a verdict that shows the protocol safe.")], admin: Admin) -> Loaded:
    """Load a protocol, so that its roles can hold grants.  Takes
    `gate.grants:write`."""
    return Loaded(protocol=await admin.load(document))


@router.delete("/protocols/{protocol}", status_code=204)
async def forget(protocol: str, admin: Admin) -> None:
    """Forget the roles of a protocol.  Their grants stay, and are stale.
    Takes `gate.grants:write`."""
    await admin.forget(protocol)


@router.get("/grants")
async def grants(admin: Admin) -> dict[str, list[str]]:
    """Each role that has a grant, with its scopes.  Takes `gate.grants:read`."""
    return {role: [str(scope) for scope in scopes] for role, scopes in (await admin.grants()).items()}


@router.get("/grants/stale")
async def stale(admin: Admin) -> list[Grant]:
    """The grants that the protocols and the ontology no longer bear.
    Takes `gate.grants:read`."""
    return [Grant(role=role, scope=scope) for role, scope in await admin.stale()]


@router.put("/grants", status_code=204)
async def grant(given: Grant, admin: Admin) -> None:
    """Give a role a scope.  Takes `gate.grants:write`."""
    await admin.grant(given.role, given.scope)


@router.delete("/grants", status_code=204)
async def revoke(given: Grant, admin: Admin) -> None:
    """Take a scope from a role.  Takes `gate.grants:write`."""
    await admin.revoke(given.role, given.scope)


# -- principals ------------------------------------------------------------------------


@router.get("/principals")
async def principals(admin: Admin) -> list[PrincipalAnswer]:
    """Each principal and the roles that it may act in.  Takes
    `identity.principals:read`."""
    return [PrincipalAnswer(name=one.name, roles=list(one.roles)) for one in await admin.principals()]


@router.post("/principals", status_code=201)
async def add(given: NewPrincipal, admin: Admin) -> Keyed:
    """Make a principal.  Its key comes back this once.  Takes
    `identity.principals:write`."""
    return Keyed(name=given.name, key=await admin.add(given.name, given.key))


@router.post("/principals/{name}/key")
async def rekey(name: str, admin: Admin, given: NewKey | None = None) -> Keyed:
    """Give a principal another key, which comes back this once.  Each
    token of the old key has ended.  Takes `identity.principals:write`."""
    return Keyed(name=name, key=await admin.rekey(name, given.key if given is not None else None))


@router.delete("/principals/{name}", status_code=204)
async def remove(name: str, admin: Admin) -> None:
    """Remove a principal.  Takes `identity.principals:write`."""
    await admin.remove(name)


@router.put("/principals/{name}/roles", status_code=204)
async def bind(name: str, given: Role, admin: Admin) -> None:
    """Let a principal act as a role.  Takes `identity.principals:write`."""
    await admin.bind(name, given.role)


@router.delete("/principals/{name}/roles", status_code=204)
async def unbind(name: str, given: Role, admin: Admin) -> None:
    """Take a role from a principal.  A token of it in that role has
    ended.  Takes `identity.principals:write`."""
    await admin.unbind(name, given.role)
