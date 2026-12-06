"""Identity (``docs/identity.md``, ID-1 to ID-7).  No key and no token is
printed here or put in a message of a failed test."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import jwt
import pytest
from pwdlib import PasswordHash

from tinderbox.identity import (
    AuthenticationError,
    Claims,
    Identity,
    InvalidCredentialsError,
    InvalidTokenError,
    Principal,
    PrincipalExistsError,
    RoleNotBoundError,
    RoleRequiredError,
    SqlitePrincipalStore,
    Token,
    Tokens,
    UnknownPrincipalError,
)


class Clock:
    """A clock that a test sets."""

    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlitePrincipalStore]:
    with SqlitePrincipalStore.create(tmp_path / "principals.sqlite") as made:
        yield made


@pytest.fixture
def identity(store: SqlitePrincipalStore, clock: Clock) -> Identity:
    return Identity(store, Tokens(Tokens.new_secret()), clock=clock)


def held(path: Path, secret: str) -> bool:
    """Whether *secret* is in the store's file, or in what SQLite keeps
    beside it."""
    return any(secret.encode() in file.read_bytes() for file in path.parent.iterdir() if file.name.startswith(path.name))


async def test_id_1_a_principal_has_a_key_that_comes_back_once_and_is_kept_as_its_hash(identity: Identity, store: SqlitePrincipalStore, tmp_path: Path) -> None:
    key = await identity.add("desk-agent")
    assert len(key) >= 43 and key != await identity.add("loader")
    kept = store.key("desk-agent")
    # What is kept is an Argon2 hash that the key answers to, and the key is not in the file.
    assert kept is not None and kept.startswith("$argon2id$") and PasswordHash.recommended().verify(key, kept)
    assert not held(tmp_path / "principals.sqlite", key)
    with pytest.raises(PrincipalExistsError, match="there is a principal 'desk-agent' already"):
        await identity.add("desk-agent")
    for name in ("", " x"):
        with pytest.raises(ValueError, match="is not the name of a principal"):
            await identity.add(name)
    # A key can be given; it is hashed in the same way.
    assert await identity.add("person", "correct horse battery staple") == "correct horse battery staple"
    assert not held(tmp_path / "principals.sqlite", "correct horse battery staple")
    with pytest.raises(ValueError, match="a key is not empty"):
        await identity.add("nobody", "")


async def test_id_2_a_token_is_for_a_name_its_key_and_a_role_that_it_may_act_in(identity: Identity, clock: Clock) -> None:
    key = await identity.add("desk-agent")
    await identity.bind("desk-agent", "Refund/support")
    token = await identity.token("desk-agent", key, "Refund/support")
    assert isinstance(token, Token) and token.expires == clock.now + 1800
    assert await identity.claims(token.text) == Claims("desk-agent", "Refund/support", token.expires)
    # The text of a token is not in what is printed of it.
    assert token.text not in repr(token) and "expires" in repr(token)
    # A wrong key and a name that there is not are refused in the same words.
    for name, wrong in (("desk-agent", "not the key"), ("nobody", key), ("desk-agent", "")):
        with pytest.raises(InvalidCredentialsError, match="^the name or the key is wrong$") as refused:
            await identity.token(name, wrong, "Refund/support")
        assert isinstance(refused.value, AuthenticationError)
    with pytest.raises(RoleNotBoundError, match="'desk-agent' may not act as 'Refund/customer'") as unbound:
        await identity.token("desk-agent", key, "Refund/customer")
    assert isinstance(unbound.value, PermissionError)
    # A role is not tried before the key: a wrong key learns nothing of the roles.
    with pytest.raises(InvalidCredentialsError):
        await identity.token("desk-agent", "not the key", "Refund/customer")


async def test_id_3_with_no_role_named_the_token_is_for_the_one_role(identity: Identity) -> None:
    key = await identity.add("desk-agent")
    with pytest.raises(RoleNotBoundError, match="'desk-agent' may not act in any role"):
        await identity.token("desk-agent", key)
    await identity.bind("desk-agent", "Refund/support")
    assert (await identity.claims((await identity.token("desk-agent", key)).text)).role == "Refund/support"
    await identity.bind("desk-agent", "Order/seller")
    with pytest.raises(RoleRequiredError, match="'desk-agent' may act as Order/seller, Refund/support: say which"):
        await identity.token("desk-agent", key)
    assert (await identity.claims((await identity.token("desk-agent", key, "Order/seller")).text)).role == "Order/seller"


async def test_id_4_a_token_is_a_jwt_signed_with_the_secret_and_another_is_no_token(identity: Identity, store: SqlitePrincipalStore, tmp_path: Path, clock: Clock) -> None:
    key = await identity.add("desk-agent")
    await identity.bind("desk-agent", "Refund/support")
    token = await identity.token("desk-agent", key)
    said = jwt.decode(token.text, options={"verify_signature": False})
    assert (said["sub"], said["role"], said["exp"]) == ("desk-agent", "Refund/support", int(clock.now + 1800)) and jwt.get_unverified_header(token.text)["alg"] == "HS256"
    # Neither the key nor its hash is in the token, and the token is in no store.
    assert key not in str(said) and str(store.key("desk-agent")) not in str(said) and not held(tmp_path / "principals.sqlite", token.text)
    other = Tokens(Tokens.new_secret())
    forged = other.encode("desk-agent", "Refund/support", said["key"], clock.now + 1800)
    unsigned = jwt.encode(said, "", algorithm="none")
    short = jwt.encode({"sub": "desk-agent"}, "x" * 32, algorithm="HS256")
    changed = token.text[:-3] + ("AAA" if not token.text.endswith("AAA") else "BBB")
    for text in (forged, unsigned, short, changed, "not a token", ""):
        with pytest.raises(InvalidTokenError, match="^this is no token, or it has ended$") as refused:
            await identity.claims(text)
        assert isinstance(refused.value, AuthenticationError)
    # Another identity with the same secret reads it: nothing but the secret and the store is needed.
    again = Identity(store, identity.tokens, clock=clock)
    assert (await again.claims(token.text)).principal == "desk-agent"
    # A token that is signed with the secret and does not say each thing is no token either.
    secret = Tokens.new_secret()
    mine = Identity(store, Tokens(secret), clock=clock)
    whole = {"sub": "desk-agent", "role": "Refund/support", "key": said["key"], "exp": said["exp"]}
    assert (await mine.claims(jwt.encode(whole, secret, algorithm="HS256"))).role == "Refund/support"
    for missing in ("sub", "role", "key", "exp"):
        part = {name: value for name, value in whole.items() if name != missing}
        with pytest.raises(InvalidTokenError):
            await mine.claims(jwt.encode(part, secret, algorithm="HS256"))
    with pytest.raises(ValueError, match="32 characters or more"):
        Tokens("short")


async def test_id_5_a_token_ends_at_its_time_and_when_its_principal_changes(identity: Identity, clock: Clock) -> None:
    key = await identity.add("desk-agent")
    await identity.bind("desk-agent", "Refund/support")
    await identity.bind("desk-agent", "Order/seller")

    async def ended(token: Token) -> bool:
        try:
            await identity.claims(token.text)
        except InvalidTokenError:
            return True
        return False

    # Its time: half an hour, by the clock of the identity.
    token = await identity.token("desk-agent", key, "Refund/support")
    clock.now += 1799
    assert not await ended(token)
    clock.now += 1
    assert await ended(token)
    # Its role is taken: that token ends, and one in another role does not.
    support, seller = await identity.token("desk-agent", key, "Refund/support"), await identity.token("desk-agent", key, "Order/seller")
    await identity.unbind("desk-agent", "Refund/support")
    assert await ended(support) and not await ended(seller)
    # Another key: each token of the old one ends, and the old key is no key.
    new = await identity.rekey("desk-agent")
    assert await ended(seller) and new != key
    with pytest.raises(InvalidCredentialsError):
        await identity.token("desk-agent", key, "Order/seller")
    fresh = await identity.token("desk-agent", new, "Order/seller")
    assert not await ended(fresh)
    # The principal is removed.  One of the same name, made later, does not bring the token back.
    await identity.remove("desk-agent")
    assert await ended(fresh)
    await identity.add("desk-agent", new)
    await identity.bind("desk-agent", "Order/seller")
    assert await ended(fresh)


async def test_id_6_principals_and_their_roles(identity: Identity) -> None:
    await identity.add("loader")
    await identity.add("desk-agent")
    await identity.bind("desk-agent", "Refund/support")
    await identity.bind("desk-agent", "Refund/support")
    assert await identity.principals() == [Principal("desk-agent", ("Refund/support",)), Principal("loader", ())]
    assert await identity.principal("loader") == Principal("loader", ())
    await identity.unbind("desk-agent", "Refund/support")
    assert (await identity.principal("desk-agent")).roles == ()
    for asked in (identity.principal("nobody"), identity.bind("nobody", "x"), identity.unbind("nobody", "x"), identity.rekey("nobody"), identity.remove("nobody")):
        with pytest.raises(UnknownPrincipalError, match="there is no principal 'nobody'"):
            await asked
    await identity.remove("loader")
    assert [one.name for one in await identity.principals()] == ["desk-agent"]


async def test_id_7_the_lifetime_and_the_hasher_are_the_deployments(store: SqlitePrincipalStore, clock: Clock) -> None:
    from pwdlib.hashers.argon2 import Argon2Hasher

    quick = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=64, parallelism=1),))
    identity = Identity(store, Tokens(Tokens.new_secret()), hasher=quick, lifetime=60.0, clock=clock)
    key = await identity.add("desk-agent")
    await identity.bind("desk-agent", "Refund/support")
    assert "m=64,t=1,p=1" in str(store.key("desk-agent"))
    token = await identity.token("desk-agent", key)
    assert token.expires == clock.now + 60
    clock.now += 60
    with pytest.raises(InvalidTokenError):
        await identity.claims(token.text)


async def test_id_8_switch_issues_a_token_for_another_bound_role_without_extending_expiry(identity: Identity, clock: Clock) -> None:
    key = await identity.add("olga")
    await identity.bind("olga", "Plan/lead")
    await identity.bind("olga", "Work/lead")
    first = await identity.token("olga", key, "Plan/lead")
    clock.now += 120
    switched = await identity.switch(first.text, "Work/lead")
    assert switched.expires == first.expires
    claims = await identity.claims(switched.text)
    assert (claims.principal, claims.role, claims.expires) == ("olga", "Work/lead", first.expires)
    # Switching to an unbound role is refused.
    with pytest.raises(RoleNotBoundError):
        await identity.switch(switched.text, "operator")
    # Switching with an expired or revoked token is refused.
    await identity.rekey("olga")
    with pytest.raises(InvalidTokenError):
        await identity.switch(switched.text, "Plan/lead")
