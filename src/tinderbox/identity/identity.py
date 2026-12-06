"""Core `Identity` and `Tokens` implementation for principals and JWT auth.

Authenticates principals (agents, services, or people) by secret key, manages
role bindings, and issues/verifies short-lived JWTs scoped to a single role.
Uses `pwdlib` (Argon2) for key hashing and PyJWT for HMAC-signed JWTs,
following FastAPI's security guide. Intentionally minimal—no self-service
sign-up or refresh tokens; deployments requiring those integrate an external
identity provider.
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
from jwt.exceptions import InvalidTokenError as JwtInvalidTokenError
from pwdlib import PasswordHash

from tinderbox.identity.sqlite import SqlitePrincipalStore
from tinderbox.identity.store import PrincipalStore

PRINCIPALS = "principals.sqlite"
SECRET = "token.secret"
"""Filenames within a directory-backed identity: `PRINCIPALS` for the SQLite
principal store and `SECRET` for the token-signing secret."""

LIFETIME = 1800.0
"""Default token lifetime in seconds (30 minutes)."""

ALGORITHM = "HS256"

ALL_ROLES = "*"
"""Wildcard role scope granting a session all roles currently bound to the principal."""


class AuthenticationError(Exception):
    """Base exception raised when authentication fails due to an invalid key or token."""


class InvalidCredentialsError(AuthenticationError):
    """Raised when a principal name or key is invalid (intentionally indistinguishable)."""


class InvalidTokenError(AuthenticationError):
    """Raised when a string is not a valid, active token signed by this identity."""


class RoleNotBoundError(PermissionError):
    """Raised when a principal is not bound to the requested role."""


class RoleRequiredError(ValueError):
    """Raised when a principal has multiple bound roles and none was specified."""


class UnknownPrincipalError(LookupError):
    """Raised when no principal exists with the given name."""


class PrincipalExistsError(ValueError):
    """Raised when attempting to add a principal whose name already exists."""


@dataclass(frozen=True)
class Principal:
    """A principal and its bound roles.

    Attributes:
        name: Principal identifier.
        roles: Sorted tuple of roles the principal may act in.
    """

    name: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class Token:
    """An issued bearer token and its expiration time.

    Attributes:
        text: Encoded JWT string (omitted from `repr` to avoid leaking secrets).
        expires: Expiration as a Unix timestamp (seconds).
    """

    text: str = field(repr=False)
    expires: float


@dataclass(frozen=True)
class Claims:
    """Verified claims extracted from an active token.

    Attributes:
        principal: Authenticated principal name.
        role: Role authorized by this token, or ``"*"`` (``ALL_ROLES``) for
            a multi-role session holding all of the principal's bound roles.
        expires: Expiration as a Unix timestamp (seconds).
        roles: Non-empty tuple of roles currently authorized by this token
            (a 1-tuple ``(role,)`` for single-role tokens, or all currently
            bound roles for ``"*"`` tokens).
    """

    principal: str
    role: str
    expires: float
    roles: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.roles:
            object.__setattr__(self, "roles", (self.role,))


class Tokens:
    """JWT encoder/decoder backed by a single HMAC signing secret.

    Anyone holding the signing secret can forge tokens for any principal, so
    the deployment must safeguard it; no store persists the secret.

    Args:
        secret: Signing secret of at least 32 characters (e.g. from
            `new_secret`).
        algorithm: JWT signing algorithm (default `HS256`).

    Raises:
        ValueError: If `secret` is shorter than 32 characters.
    """

    def __init__(self, secret: str, *, algorithm: str = ALGORITHM) -> None:
        if len(secret) < 32:
            raise ValueError("the secret that signs tokens has 32 characters or more: secrets.token_hex(32) makes one")
        self._secret = secret
        self.algorithm = algorithm

    @staticmethod
    def new_secret() -> str:
        """Generate a new 64-character hex signing secret (32 random bytes)."""
        return secrets.token_hex(32)

    def encode(self, principal: str, role: str, stamp: str, expires: float) -> str:
        """Encode a signed JWT for `principal` acting as `role` until `expires`.

        Args:
            principal: Principal name (`sub` claim).
            role: Active role (`role` claim).
            stamp: Key-hash fingerprint binding the token to the principal's
                current key (`key` claim).
            expires: Expiration Unix timestamp in seconds (`exp` claim,
                truncated to integer seconds).
        """
        return jwt.encode({"sub": principal, "role": role, "key": stamp, "exp": int(expires)}, self._secret, algorithm=self.algorithm)

    def decode(self, text: str) -> tuple[str, str, str, float]:
        """Verify signature and decode `(principal, role, stamp, expires)` from `text`.

        Expiration is intentionally not verified here; `Identity` checks `exp`
        against its own injectable clock.

        Raises:
            InvalidTokenError: If `text` is malformed, not signed with this secret, or
                missing required claims.
        """
        try:
            said = jwt.decode(text, self._secret, algorithms=[self.algorithm], options={"verify_exp": False, "require": ["sub", "role", "key", "exp"]})
            return str(said["sub"]), str(said["role"]), str(said["key"]), float(said["exp"])
        except (JwtInvalidTokenError, TypeError, ValueError) as error:
            raise InvalidTokenError("this is no token, or it has ended") from error


class Identity:
    """Manages principals, role bindings, and JWT authentication for a deployment.

    The backing store persists only Argon2 key hashes and role bindings—never
    plaintext keys or tokens. Role names are treated as opaque strings here;
    the gate layer validates whether a role exists.

    Tokens are stateless but verified live against the store in `claims`: a
    token becomes invalid when it expires or when its principal is removed,
    rekeyed, or unbound from the token's role.

    Args:
        store: Backing `PrincipalStore`.
        tokens: `Tokens` instance for signing and verifying JWTs.
        hasher: Optional `pwdlib.PasswordHash` (defaults to
            `PasswordHash.recommended()`).
        lifetime: Token validity period in seconds (default `LIFETIME`).
        clock: Callable returning the current Unix timestamp (seconds).
        closing: Optional teardown callback invoked by `close`.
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
        # Dummy hash verified against unknown principal names to prevent timing side channels.
        self._dummy = self.hasher.hash(self.new_key())

    # -- directory-backed identity ---------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path) -> Self:
        """Create a directory-backed identity with a new store and signing secret.

        Creates `directory` if it does not exist; otherwise it must be empty.
        Writes a newly generated signing secret to an owner-only file (`0600`).

        Raises:
            FileExistsError: If `directory` is non-empty.
        """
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
        """Open an existing identity in `directory` (created by `create` or `KnowledgeService.create`).

        Raises:
            FileNotFoundError: If `directory` lacks the secret or store file.
        """
        where = Path(directory)
        if not (where / SECRET).is_file():
            raise FileNotFoundError(f"{where} has no identity: it has no {SECRET}")
        store = SqlitePrincipalStore.open(where / PRINCIPALS)
        return cls(store, Tokens((where / SECRET).read_text().strip()), closing=store.close)

    def close(self) -> None:
        """Close the backing store if this identity opened it."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    def new_key(self) -> str:
        """Generate a URL-safe random key string (32 random bytes) for a new principal."""
        return secrets.token_urlsafe(32)

    def key_stamp(self, key_hash: str) -> str:
        """Return a 16-hex-character SHA-256 fingerprint of a stored key hash for embedding in tokens."""
        return hashlib.sha256(key_hash.encode()).hexdigest()[:16]

    # -- principals --------------------------------------------------------------------

    async def add(self, name: str, key: str | None = None) -> str:
        """Add principal `name` with `key` (or a generated key if `None`) and return the key.

        The plaintext key is returned once and never stored; only its Argon2
        hash is persisted.

        Raises:
            ValueError: If `name` is empty or padded with whitespace, or `key` is empty.
            PrincipalExistsError: If `name` already exists.
        """
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a principal")
        return await asyncio.to_thread(self._add, name, key)

    def _add(self, name: str, key: str | None) -> str:
        if self.store.key(name) is not None:
            raise PrincipalExistsError(f"there is a principal '{name}' already")
        return self._store_key(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        """Replace `name`'s key with `key` (or a generated key if `None`) and return it.

        The new key is returned once. The previous key stops working
        immediately, and all tokens issued under it become invalid.

        Raises:
            UnknownPrincipalError: If `name` does not exist.
            ValueError: If `key` is empty.
        """
        return await asyncio.to_thread(lambda: (self._require_principal(name), self._store_key(name, key))[1])

    def _store_key(self, name: str, key: str | None) -> str:
        key = key if key is not None else self.new_key()
        if key == "":
            raise ValueError("a key is not empty")
        self.store.put(name, self.hasher.hash(key))
        return key

    async def remove(self, name: str) -> None:
        """Remove principal `name` and its role bindings, invalidating its tokens.

        Raises:
            UnknownPrincipalError: If `name` does not exist.
        """
        await asyncio.to_thread(lambda: (self._require_principal(name), self.store.remove(name)))

    async def principal(self, name: str) -> Principal:
        return await asyncio.to_thread(lambda: (self._require_principal(name), Principal(name, tuple(self.store.roles(name))))[1])

    async def principals(self) -> list[Principal]:
        return await asyncio.to_thread(lambda: [Principal(name, tuple(self.store.roles(name))) for name in self.store.principals()])

    def _require_principal(self, name: str) -> None:
        if self.store.key(name) is None:
            raise UnknownPrincipalError(f"there is no principal '{name}'")

    # -- roles -------------------------------------------------------------------------

    async def bind(self, name: str, role: str) -> None:
        """Bind `name` to `role`, raising `UnknownPrincipalError` if `name` does not exist."""
        await asyncio.to_thread(lambda: (self._require_principal(name), self.store.bind(name, role)))

    async def unbind(self, name: str, role: str) -> None:
        """Unbind `role` from `name`, invalidating any tokens for that role.

        Raises:
            UnknownPrincipalError: If `name` does not exist.
        """
        await asyncio.to_thread(lambda: (self._require_principal(name), self.store.unbind(name, role)))

    # -- tokens ------------------------------------------------------------------------

    async def token(self, name: str, key: str, role: str | None = None) -> Token:
        """Authenticate `name` with `key` and issue a `Token` for `role`.

        If `role` is `None`, the principal's sole bound role is selected.

        Raises:
            InvalidCredentialsError: If `name` does not exist or `key` does not match.
            RoleNotBoundError: If `name` has no roles or is not bound to `role`.
            RoleRequiredError: If `role` is `None` and `name` is bound to multiple roles.
        """
        return await asyncio.to_thread(self._token, name, key, role)

    def _token(self, name: str, key: str, role: str | None) -> Token:
        kept = self.store.key(name)
        if kept is None:
            self.hasher.verify(key, self._dummy)
            raise InvalidCredentialsError("the name or the key is wrong")
        if not self.hasher.verify(key, kept):
            raise InvalidCredentialsError("the name or the key is wrong")
        roles = self.store.roles(name)
        if role is None:
            if len(roles) > 1:
                raise RoleRequiredError(f"'{name}' may act as {', '.join(roles)}: say which")
            if len(roles) == 0:
                raise RoleNotBoundError(f"'{name}' may not act in any role")
            role = roles[0]
        elif role == ALL_ROLES:
            if len(roles) == 0:
                raise RoleNotBoundError(f"'{name}' may not act in any role")
        elif role not in roles:
            raise RoleNotBoundError(f"'{name}' may not act as '{role}'")
        expires = float(int(self.clock() + self.lifetime))
        return Token(self.tokens.encode(name, role, self.key_stamp(kept), expires), expires)

    async def switch(self, token: str, role: str) -> Token:
        """Issue a new `Token` for the same principal acting in another bound `role`.

        Validates `token` identically to `claims`, verifies `role` is bound to
        the principal, and preserves the existing token's `expires` timestamp
        so switching roles does not extend session lifetime.

        Raises:
            InvalidTokenError: If `token` is invalid, expired, or revoked.
            RoleNotBoundError: If the principal is not bound to `role`.
        """
        return await asyncio.to_thread(self._switch, token, role)

    def _switch(self, token: str, role: str) -> Token:
        said = self._claims(token)
        kept = self.store.key(said.principal)
        if kept is None:
            raise InvalidTokenError("this is no token, or it has ended")
        bound = self.store.roles(said.principal)
        if role == ALL_ROLES:
            if len(bound) == 0:
                raise RoleNotBoundError(f"'{said.principal}' may not act in any role")
        elif role not in bound:
            raise RoleNotBoundError(f"'{said.principal}' may not act as '{role}'")
        return Token(self.tokens.encode(said.principal, role, self.key_stamp(kept), said.expires), said.expires)

    async def claims(self, token: str) -> Claims:
        """Validate `token` and return its `Claims`.

        Verifies the JWT signature, expiration against `self.clock`, principal
        existence, key stamp match, and current role binding.

        Raises:
            InvalidTokenError: If any check fails.
        """
        return await asyncio.to_thread(self._claims, token)

    def _claims(self, token: str) -> Claims:
        name, role, stamp, expires = self.tokens.decode(token)
        kept = self.store.key(name)
        if expires <= self.clock() or kept is None or self.key_stamp(kept) != stamp:
            raise InvalidTokenError("this is no token, or it has ended")
        bound = self.store.roles(name)
        if role == ALL_ROLES:
            if len(bound) == 0:
                raise InvalidTokenError("this is no token, or it has ended")
            return Claims(name, ALL_ROLES, expires, tuple(bound))
        if role not in bound:
            raise InvalidTokenError("this is no token, or it has ended")
        return Claims(name, role, expires, (role,))
