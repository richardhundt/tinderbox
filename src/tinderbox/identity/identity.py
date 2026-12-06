"""Identity: who is asking, and in which role.

A principal is an agent, a service or a person, with a key.  A principal
is bound to the roles that it may act in.  With its name and its key, the
principal requests a token for one of those roles.  Until the token
expires, the token states who is asking and in which role.

The module uses the building blocks that FastAPI's guide to security
names.  ``pwdlib`` hashes a key with Argon2, and PyJWT signs and decodes a
token, which is a JWT.  The module is small on purpose: it does not have a
sign-up, or a token that renews another token.  A deployment that has its
own system for these things uses that system.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Self

import jwt
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash

from tinderbox.identity.sqlite import SqlitePrincipalStore
from tinderbox.identity.store import PrincipalStore

PRINCIPALS = "principals.sqlite"
SECRET = "token.secret"
"""The names of the two files of an identity in a directory: ``PRINCIPALS``
for the principal store, and ``SECRET`` for the secret that signs
tokens."""

LIFETIME = 1800.0
"""How long a token is valid, in seconds: half an hour."""

ALGORITHM = "HS256"


class NotSignedIn(Exception):
    """Raised when a caller has not proved who it is, because it did not
    give a valid key or a valid token."""


class BadCredentials(NotSignedIn):
    """The name or the key is wrong.  The error does not say which of the
    two is wrong."""


class BadToken(NotSignedIn):
    """The text is not a token signed with this identity's secret, or the
    token is no longer valid."""


class NotBound(PermissionError):
    """The principal may not act in this role."""


class RoleNeeded(ValueError):
    """The principal may act in more than one role, and none was named."""


class UnknownPrincipal(LookupError):
    """There is no such principal."""


class NameTaken(ValueError):
    """A principal with this name already exists."""


@dataclass(frozen=True)
class Principal:
    """A principal, and the roles that it may act in."""

    name: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class Token:
    """A token and its expiry time, in seconds since 1970.  The text is
    secret, so the ``repr`` does not show it."""

    text: str = field(repr=False)
    expires: float


@dataclass(frozen=True)
class Claims:
    """The claims of a valid token: who is asking, in which role, and until
    when."""

    principal: str
    role: str
    expires: float


class Tokens:
    """Tokens as JWTs, signed with one secret.

    Whoever has the secret can make a token for any principal, so the
    deployment must keep the secret.  The deployment passes the secret to
    the constructor, and no store keeps it.
    """

    def __init__(self, secret: str, *, algorithm: str = ALGORITHM) -> None:
        if len(secret) < 32:
            raise ValueError("the secret that signs tokens has 32 characters or more: secrets.token_hex(32) makes one")
        self._secret = secret
        self.algorithm = algorithm

    @staticmethod
    def new_secret() -> str:
        """Return a new secret to sign tokens with."""
        return secrets.token_hex(32)

    def encode(self, principal: str, role: str, stamp: str, expires: float) -> str:
        """Return a token stating that *principal* acts as *role* until
        *expires*.  *stamp* ties the token to the key that the principal
        had when the token was made."""
        return jwt.encode({"sub": principal, "role": role, "key": stamp, "exp": int(expires)}, self._secret, algorithm=self.algorithm)

    def decode(self, text: str) -> tuple[str, str, str, float]:
        """Return the principal, the role, the stamp and the expiry time in
        a token signed with this secret.  Raise ``BadToken`` when *text* is
        not such a token.  This method does not check whether the token has
        expired, because ``Identity`` checks that against its own clock."""
        try:
            said = jwt.decode(text, self._secret, algorithms=[self.algorithm], options={"verify_exp": False, "require": ["sub", "role", "key", "exp"]})
            return str(said["sub"]), str(said["role"]), str(said["key"]), float(said["exp"])
        except (InvalidTokenError, TypeError, ValueError) as error:
            raise BadToken("this is no token, or it has ended") from error


class Identity:
    """The principals of a deployment, the roles of each, and their tokens.

    The store keeps the hash of each key and does not keep any token.  A
    role is plain text here.  The piece that keeps the roles checks whether
    such a role exists.

    A token expires at its expiry time.  It also stops being valid when its
    principal is removed, when the principal gets another key, or when the
    principal may no longer act in the token's role.  ``claims`` checks
    each of these against the store when it reads the token.
    """

    def __init__(
        self,
        store: PrincipalStore,
        tokens: Tokens,
        *,
        hasher: PasswordHash | None = None,
        lifetime: float = LIFETIME,
        clock: Callable[[], float] = time.time,
        closing: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self._closing = closing
        self.tokens = tokens
        self.hasher = hasher if hasher is not None else PasswordHash.recommended()
        self.lifetime = lifetime
        self.clock = clock
        # What a wrong name is compared with, so that it takes as long as a wrong key.
        self._dummy = self.hasher.hash(self.new_key())

    # -- an identity in a directory ----------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path) -> Self:
        """Create a new identity in *directory*, and create the directory
        if it does not exist.  The directory must be empty.  The identity
        is a principal store and a new secret in a file that only the
        file's owner can read."""
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        secret = os.open(where / SECRET, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(secret, "w") as file:
            file.write(Tokens.new_secret())
        SqlitePrincipalStore.create(where / PRINCIPALS).close()
        return cls.open(where)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """Open the identity in *directory*, which ``create`` made.  The
        directory of a knowledge service also holds an identity."""
        where = Path(directory)
        if not (where / SECRET).is_file():
            raise FileNotFoundError(f"{where} has no identity: it has no {SECRET}")
        store = SqlitePrincipalStore.open(where / PRINCIPALS)
        return cls(store, Tokens((where / SECRET).read_text().strip()), closing=store.close)

    def close(self) -> None:
        """Close the store if this identity opened it."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    def new_key(self) -> str:
        """Return a new key, for a principal that is added without one: 32
        random bytes, as text."""
        return secrets.token_urlsafe(32)

    def stamp(self, kept: str) -> str:
        """Return the stamp of a principal's key that a token carries: a
        part of a SHA-256 hash of the key's hash that the store keeps."""
        return hashlib.sha256(kept.encode()).hexdigest()[:16]

    # -- principals --------------------------------------------------------------------

    async def add(self, name: str, key: str | None = None) -> str:
        """Add the principal *name* with *key*, or with a new key when *key*
        is ``None``, and return the key.  This is the only time the key is
        shown: the store does not keep it, so it cannot be shown again."""
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a principal")
        return await asyncio.to_thread(self._add, name, key)

    def _add(self, name: str, key: str | None) -> str:
        if self.store.key(name) is not None:
            raise NameTaken(f"there is a principal '{name}' already")
        return self._keyed(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        """Give *name* a new key, and return the key.  This is the only
        time the key is shown.  The old key stops working, and each token
        that was made with the old key is no longer valid."""
        return await asyncio.to_thread(lambda: (self._there(name), self._keyed(name, key))[1])

    def _keyed(self, name: str, key: str | None) -> str:
        key = key if key is not None else self.new_key()
        if key == "":
            raise ValueError("a key is not empty")
        self.store.put(name, self.hasher.hash(key))
        return key

    async def remove(self, name: str) -> None:
        """Remove the principal and its roles.  The principal's tokens are
        no longer valid."""
        await asyncio.to_thread(lambda: (self._there(name), self.store.remove(name)))

    async def principal(self, name: str) -> Principal:
        return await asyncio.to_thread(lambda: (self._there(name), Principal(name, tuple(self.store.roles(name))))[1])

    async def principals(self) -> list[Principal]:
        return await asyncio.to_thread(lambda: [Principal(name, tuple(self.store.roles(name))) for name in self.store.principals()])

    def _there(self, name: str) -> None:
        if self.store.key(name) is None:
            raise UnknownPrincipal(f"there is no principal '{name}'")

    # -- roles -------------------------------------------------------------------------

    async def bind(self, name: str, role: str) -> None:
        """Allow *name* to act as *role*."""
        await asyncio.to_thread(lambda: (self._there(name), self.store.bind(name, role)))

    async def unbind(self, name: str, role: str) -> None:
        """Stop *name* from acting as *role*.  A token of *name* for *role*
        is no longer valid."""
        await asyncio.to_thread(lambda: (self._there(name), self.store.unbind(name, role)))

    # -- tokens ------------------------------------------------------------------------

    async def token(self, name: str, key: str, role: str | None = None) -> Token:
        """Return a token for *name* in *role*.  When *role* is ``None``, the
        token is for the one role that *name* may act in.  Raise
        ``BadCredentials`` when the name or the key is wrong, ``NotBound``
        when *name* may not act as *role*, and ``RoleNeeded`` when *name*
        has several roles and the caller does not name one."""
        return await asyncio.to_thread(self._token, name, key, role)

    def _token(self, name: str, key: str, role: str | None) -> Token:
        kept = self.store.key(name)
        if kept is None:
            self.hasher.verify(key, self._dummy)
            raise BadCredentials("the name or the key is wrong")
        if not self.hasher.verify(key, kept):
            raise BadCredentials("the name or the key is wrong")
        roles = self.store.roles(name)
        if role is None:
            if len(roles) > 1:
                raise RoleNeeded(f"'{name}' may act as {', '.join(roles)}: say which")
            if len(roles) == 0:
                raise NotBound(f"'{name}' may not act in any role")
            role = roles[0]
        if role not in roles:
            raise NotBound(f"'{name}' may not act as '{role}'")
        expires = float(int(self.clock() + self.lifetime))
        return Token(self.tokens.encode(name, role, self.stamp(kept), expires), expires)

    async def claims(self, token: str) -> Claims:
        """Return the claims of *token*.  Raise ``BadToken`` when the text
        is not a token signed with this identity's secret, when the token
        has expired, or when its principal is gone, has another key, or may
        no longer act in the token's role."""
        return await asyncio.to_thread(self._claims, token)

    def _claims(self, token: str) -> Claims:
        name, role, stamp, expires = self.tokens.decode(token)
        kept = self.store.key(name)
        if expires <= self.clock() or kept is None or self.stamp(kept) != stamp or role not in self.store.roles(name):
            raise BadToken("this is no token, or it has ended")
        return Claims(name, role, expires)
