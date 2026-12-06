"""Principal authentication, role bindings, and JWT bearer tokens (`Identity`).

    identity = Identity(SqlitePrincipalStore.create("principals.sqlite"), Tokens(secret))

    key = await identity.add("desk-agent")                   # returned once; only its hash is stored
    await identity.bind("desk-agent", "Refund/support")
    token = await identity.token("desk-agent", key, "Refund/support")
    await identity.claims(token.text)                        # Claims(principal, role, expires)

A principal is an agent, service, or person authenticated by a secret key and
bound to one or more roles. Keys are stored only as Argon2 hashes (`pwdlib`).
Tokens are stateless JWTs signed by PyJWT and are not persisted; they expire at
`expires` and become invalid immediately if the principal is removed, rekeyed,
or unbound from the token's role.

Built on the security primitives from FastAPI's security guide and kept
intentionally minimal (no self-service sign-up or refresh tokens).
`PrincipalStore` defines the storage protocol, with `SqlitePrincipalStore` as
the built-in SQLite backend. See `docs/identity.md` for rules, design choices,
and limits.

An identity can also live in a standalone directory for deployments without a
knowledge service:

    python -m tinderbox.identity create who
    python -m tinderbox.identity add who alice              # prints the key once
    python -m tinderbox.identity bind who alice Refund/support

Layer boundary: standalone component. Imports PyJWT and pwdlib and no other
`tinderbox` component.
"""

from tinderbox.identity.identity import (
    ALGORITHM,
    ALL_ROLES,
    LIFETIME,
    PRINCIPALS,
    SECRET,
    AuthenticationError,
    Claims,
    Identity,
    InvalidCredentialsError,
    InvalidTokenError,
    Principal,
    PrincipalExistsError,
    RoleNotBoundError,
    RoleRequiredError,
    Token,
    Tokens,
    UnknownPrincipalError,
)
from tinderbox.identity.sqlite import InvalidPrincipalStoreError, SqlitePrincipalStore
from tinderbox.identity.store import PrincipalStore

__all__ = [
    "ALGORITHM", "ALL_ROLES", "AuthenticationError", "Claims", "Identity", "InvalidCredentialsError", "InvalidPrincipalStoreError", "InvalidTokenError", "LIFETIME",
    "PRINCIPALS", "Principal", "PrincipalExistsError", "PrincipalStore", "RoleNotBoundError", "RoleRequiredError", "SECRET", "SqlitePrincipalStore",
    "Token", "Tokens", "UnknownPrincipalError",
]
