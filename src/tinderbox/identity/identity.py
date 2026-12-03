"""Identity: who is asking, and in which role.

A principal is an agent, a service or a person, with a key.  It is bound
to the roles that it may act in.  With its name and its key it asks for a
token in one of those roles; the token then says, for a while, who is
asking and as what.

It is built from what FastAPI's guide to security names: a key is hashed
with ``pwdlib`` (Argon2), and a token is a JWT, signed and read with
PyJWT.  It is kept small on purpose: no sign-up and no token that renews
another.  A deployment with a system of its own for all this uses that
system.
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
"""The files of an identity in a directory: the principal store, and the
secret that signs tokens."""

LIFETIME = 1800.0
"""How long a token is good for, in seconds: half an hour."""

ALGORITHM = "HS256"


class NotSignedIn(Exception):
    """Who is asking is not shown: there is no good key or no good token."""


class BadCredentials(NotSignedIn):
    """The name or the key is wrong.  Which of the two is not said."""


class BadToken(NotSignedIn):
    """The text is no token of ours, or the token has ended."""


class NotBound(PermissionError):
    """The principal may not act in this role."""


class RoleNeeded(ValueError):
    """The principal may act in more than one role, and none was named."""


class UnknownPrincipal(LookupError):
    """There is no such principal."""


class NameTaken(ValueError):
    """There is a principal of this name already."""


@dataclass(frozen=True)
class Principal:
    """A principal, and the roles that it may act in."""

    name: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class Token:
    """A token and when it ends, in seconds since 1970.  The text is the
    secret: it is not in the ``repr``."""

    text: str = field(repr=False)
    expires: float


@dataclass(frozen=True)
class Claims:
    """What a good token says: who is asking, in which role, until when."""

    principal: str
    role: str
    expires: float


class Tokens:
    """Tokens as JWTs, signed with one secret.

    Whoever has the secret can make a token for any principal, so it is
    the deployment's to keep: it is handed in, and it is in no store.
    """

    def __init__(self, secret: str, *, algorithm: str = ALGORITHM) -> None:
        if len(secret) < 32:
            raise ValueError("the secret that signs tokens has 32 characters or more: secrets.token_hex(32) makes one")
        self._secret = secret
        self.algorithm = algorithm

    @staticmethod
    def new_secret() -> str:
        """A secret to sign tokens with."""
        return secrets.token_hex(32)

    def encode(self, principal: str, role: str, stamp: str, expires: float) -> str:
        """The token that says *principal* acts as *role* until *expires*.
        *stamp* ties it to the key that the principal had."""
        return jwt.encode({"sub": principal, "role": role, "key": stamp, "exp": int(expires)}, self._secret, algorithm=self.algorithm)

    def decode(self, text: str) -> tuple[str, str, str, float]:
        """The principal, the role, the stamp and the end that a token of
        ours says, or ``BadToken``.  Whether its time is over is not asked
        here: ``Identity`` asks its own clock."""
        try:
            said = jwt.decode(text, self._secret, algorithms=[self.algorithm], options={"verify_exp": False, "require": ["sub", "role", "key", "exp"]})
            return str(said["sub"]), str(said["role"]), str(said["key"]), float(said["exp"])
        except (InvalidTokenError, TypeError, ValueError) as error:
            raise BadToken("this is no token, or it has ended") from error


class Identity:
    """The principals of a deployment, the roles of each, and their tokens.

    The store has the hash of each key and no token.  A role is text here;
    whether there is such a role is asked where the roles are kept.

    A token ends at its time.  It also ends when its principal is removed,
    is given another key, or may no longer act in its role: each is asked
    of the store when the token is read.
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
        """A new identity in *directory*, which is made, or is empty: a
        principal store, and a new secret that only its owner can read."""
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
        """The identity in *directory*, which ``create`` made.  The
        directory of a knowledge service has one too."""
        where = Path(directory)
        if not (where / SECRET).is_file():
            raise FileNotFoundError(f"{where} has no identity: it has no {SECRET}")
        store = SqlitePrincipalStore.open(where / PRINCIPALS)
        return cls(store, Tokens((where / SECRET).read_text().strip()), closing=store.close)

    def close(self) -> None:
        """Close the store, when this identity opened it."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    def new_key(self) -> str:
        """A key for a principal that names none: 32 random bytes, as
        text."""
        return secrets.token_urlsafe(32)

    def stamp(self, kept: str) -> str:
        """What a token carries of the key that its principal had: a part
        of a hash of the hash that the store keeps."""
        return hashlib.sha256(kept.encode()).hexdigest()[:16]

    # -- principals --------------------------------------------------------------------

    async def add(self, name: str, key: str | None = None) -> str:
        """Make the principal *name*, with *key* or with a key that is made
        here.  The key comes back, this once: it is not kept, and cannot
        be shown again."""
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a principal")
        return await asyncio.to_thread(self._add, name, key)

    def _add(self, name: str, key: str | None) -> str:
        if self.store.key(name) is not None:
            raise NameTaken(f"there is a principal '{name}' already")
        return self._keyed(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        """Give *name* another key, which comes back this once.  The old
        key is no key any more, and each token that was made with it has
        ended."""
        return await asyncio.to_thread(lambda: (self._there(name), self._keyed(name, key))[1])

    def _keyed(self, name: str, key: str | None) -> str:
        key = key if key is not None else self.new_key()
        if key == "":
            raise ValueError("a key is not empty")
        self.store.put(name, self.hasher.hash(key))
        return key

    async def remove(self, name: str) -> None:
        """Remove the principal, with its roles.  Its tokens have ended."""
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
        """Let *name* act as *role*."""
        await asyncio.to_thread(lambda: (self._there(name), self.store.bind(name, role)))

    async def unbind(self, name: str, role: str) -> None:
        """Take that away.  A token of *name* in that role has ended."""
        await asyncio.to_thread(lambda: (self._there(name), self.store.unbind(name, role)))

    # -- tokens ------------------------------------------------------------------------

    async def token(self, name: str, key: str, role: str | None = None) -> Token:
        """A token for *name* in *role*; with no role, in the one role that
        *name* may act in.  ``BadCredentials`` when the name or the key is
        wrong, ``NotBound`` when *name* may not act as *role*, and
        ``RoleNeeded`` when it has several roles and none is named."""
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
        """What *token* says, or ``BadToken``: the text is no token of
        ours, its time is over, or its principal is gone, has another key,
        or may no longer act in its role."""
        return await asyncio.to_thread(self._claims, token)

    def _claims(self, token: str) -> Claims:
        name, role, stamp, expires = self.tokens.decode(token)
        kept = self.store.key(name)
        if expires <= self.clock() or kept is None or self.stamp(kept) != stamp or role not in self.store.roles(name):
            raise BadToken("this is no token, or it has ended")
        return Claims(name, role, expires)
