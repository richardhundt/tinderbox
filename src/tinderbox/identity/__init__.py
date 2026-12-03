"""Identity: who is asking, and in which role.

    identity = Identity(SqlitePrincipalStore.create("principals.sqlite"), Tokens(secret))

    key = await identity.add("desk-agent")                   # the key, shown this once
    await identity.bind("desk-agent", "Refund/support")
    token = await identity.token("desk-agent", key, "Refund/support")
    await identity.claims(token.text)                        # Claims(principal, role, expires)

A principal is an agent, a service or a person with a key.  A token is for
one role that the principal is bound to.  A key is kept as its hash, by
``pwdlib`` (Argon2); a token is a JWT, by PyJWT, and is kept nowhere.  A
token ends at its time, and also when its principal is removed, is given
another key, or may no longer act in its role.

These are the building blocks of FastAPI's guide to security.  It is
small on purpose: no sign-up, no token that renews another.
``PrincipalStore`` is the port of its store, and ``SqlitePrincipalStore``
the first, in a file of its own.  ``docs/identity.md`` has the rules, the
choices and the limits.

An identity can live in a directory of its own, for a deployment that has
no knowledge service to keep it:

    python -m tinderbox.identity create who
    python -m tinderbox.identity add who alice              # prints the key, this once
    python -m tinderbox.identity bind who alice Refund/support

This piece imports PyJWT and pwdlib.  It imports no other piece.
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
