"""Identity: who is asking, and in which role.

    identity = Identity(SqlitePrincipalStore.create("principals.sqlite"), Tokens(secret))

    key = await identity.add("desk-agent")                   # the key, shown this once
    await identity.bind("desk-agent", "Refund/support")
    token = await identity.token("desk-agent", key, "Refund/support")
    await identity.claims(token.text)                        # Claims(principal, role, expires)

A principal is an agent, a service or a person with a key.  A token is for
one role that the principal is bound to.  The store keeps a key only as
its hash, made by ``pwdlib`` (Argon2).  A token is a JWT, made by PyJWT,
and no store keeps it.  A token expires at its expiry time.  It also stops
being valid when its principal is removed, when the principal gets another
key, or when the principal may no longer act in the token's role.

The package uses the building blocks of FastAPI's guide to security.  It
is small on purpose: it does not have a sign-up, or a token that renews
another token.  ``PrincipalStore`` is the port of the identity's store,
and ``SqlitePrincipalStore`` is the first store, in a file of its own.
``docs/identity.md`` has the rules, the choices and the limits.

An identity can live in a directory of its own.  This is for a deployment
that does not have a knowledge service to keep the identity:

    python -m tinderbox.identity create who
    python -m tinderbox.identity add who alice              # prints the key, this once
    python -m tinderbox.identity bind who alice Refund/support

This piece imports PyJWT and pwdlib.  It does not import any other piece.
"""

from tinderbox.identity.identity import (
    ALGORITHM,
    LIFETIME,
    PRINCIPALS,
    SECRET,
    BadCredentials,
    BadToken,
    Claims,
    Identity,
    NameTaken,
    NotBound,
    NotSignedIn,
    Principal,
    RoleNeeded,
    Token,
    Tokens,
    UnknownPrincipal,
)
from tinderbox.identity.sqlite import NotAPrincipalStore, SqlitePrincipalStore
from tinderbox.identity.store import PrincipalStore

__all__ = [
    "ALGORITHM", "BadCredentials", "BadToken", "Claims", "Identity", "LIFETIME", "NameTaken", "NotAPrincipalStore", "NotBound", "NotSignedIn",
    "PRINCIPALS", "Principal", "PrincipalStore", "RoleNeeded", "SECRET", "SqlitePrincipalStore", "Token", "Tokens", "UnknownPrincipal",
]
