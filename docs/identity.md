# Identity

Who is asking, and in which role. A piece of its own: it knows no knowledge base and no gate.

**Status, 2026-12-02:** built on Richard's word ("Okay, build it"), as part of the knowledge server. Richard has not reviewed the rules. On 2026-12-03 an identity can live in a directory of its own, with commands from a shell, and is a service of the kernel: the routes over the runtime sign their callers in by it ([runtime.md](runtime.md)).

## What Richard said

- On the gate knowing no principal: "Yes, the gate doesn't need them. Some outer layer does". This is that layer.
- On the server: "the server can hand out tokens and use the rest of FastAPI's security machinery".
- On how: "FastAPI has building blocks for all this", with the page of its guide on OAuth2 with a password, a bearer token and JWT.

## What it is

```python
identity = Identity(SqlitePrincipalStore.create("principals.sqlite"), Tokens(secret))

key = await identity.add("desk-agent")                    # the key, shown this once
await identity.bind("desk-agent", "Refund/support")
token = await identity.token("desk-agent", key, "Refund/support")
await identity.claims(token.text)                         # Claims(principal, role, expires)
```

| Thing | What it is | Where it is kept |
|---|---|---|
| A principal | An agent, a service or a person, by a name | The store |
| Its key | Text that only the principal has. Made here, or given. | The store has its Argon2 hash, by `pwdlib`. The key itself is nowhere. |
| A binding | This principal may act as this role | The store |
| A token | A JWT, signed with HS256 by PyJWT: the principal, one role, and when it ends | Nowhere. Whoever holds it has it. |
| The secret | What tokens are signed with | Handed in when `Tokens` is made. In no store. |

The building blocks are the ones of FastAPI's guide: `PasswordHash.recommended()` with a dummy hash for a name that there is not, `jwt.encode` and `jwt.decode` with HS256, `InvalidTokenError`. The form and the bearer scheme are in the HTTP surface ([server.md](server.md)); this piece knows no HTTP.

## Rules

| Rule | |
|---|---|
| ID-1 | A principal has a key that comes back once. The store keeps its Argon2 hash, and the key is not in the file. A name is taken once. |
| ID-2 | A token is for a name, its key and a role that the principal may act in. A wrong key and a name that there is not are refused in the same words; the key is tried before the role. |
| ID-3 | With no role named, the token is for the one role of the principal. With several it is `RoleNeeded`, with none `NotBound`. |
| ID-4 | A token is a JWT signed with the secret. One signed with another secret, one that is not signed, one that was changed, and text that is none are `BadToken`. The token carries neither the key nor its hash, and is in no store. |
| ID-5 | A token ends at its time, by the identity's clock. It also ends when its role is taken from its principal, when the principal is given another key, and when the principal is removed; one of the same name, made later, does not bring it back. |
| ID-6 | Principals and their roles are listed; what names a principal that there is not is `UnknownPrincipal`. |
| ID-7 | How long a token is good for, and how a key is hashed, are the deployment's: `lifetime` and `hasher`. |
| ID-8 | An identity lives in a directory: the principal store, and a secret that only its owner can read. Opened again, it has its principals, and a token that it signed is good. A directory that is not empty is not made into one; one with no secret is no identity; another directory has another secret. |
| ID-9 | From a shell: make the directory, add a principal and print its key once, give it another key, bind and unbind a role, remove it, list them. What is wrong is said, and the command ends with 1. |

## In a directory of its own

```bash
python -m tinderbox.identity create who
python -m tinderbox.identity add who alice              # prints the key, this once
python -m tinderbox.identity bind who alice Refund/support
```

`Identity.create(directory)` and `Identity.open(directory)`: `principals.sqlite` and `token.secret`, the same two files that the directory of a knowledge service has. It is for a deployment with no knowledge server; one with a knowledge server keeps its principals there, and `python -m tinderbox.service` has the same commands.

As a service of the kernel, `Identity` is provided by `knowledge-server`, from its directory, or by the plugin `identity`, from a directory of its own. A deployment has one. The app signs in by it, whatever its routes are over.

A role is text here. Whether there is such a role is asked where the roles are, when a token for it is used: the runtime answers a token for a role that it does not have with 403.

## The store

`PrincipalStore` is a port: `put`, `key`, `remove`, `principals`, `bind`, `unbind`, `roles`. It keeps names, hashes and roles as text and reads none of it. `SqlitePrincipalStore` is the first: two tables, in a file that is its alone.

| Rule | |
|---|---|
| PRINCIPAL-1 | A principal is a name and the hash of its key. The same name again has another hash and the roles it had. One that is removed takes its roles with it. |
| PRINCIPAL-2 | A principal is bound to roles; the same again is one, and what is not there is no error to remove. |
| PRINCIPAL-3 | The SQLite store has what it had when it is opened again. It has two tables and none of tokens. A file that is not a principal store is refused. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| One role in a token; the scopes of the role are not in it. | The gate is asked at each request, so a grant that is taken is gone at once. The cost: one read of the gate's store for each request. |
| A token is checked against the store when it is read: the principal is there, has the key it had, and may still act in the role. | A JWT alone is good until its time. With this, removing a principal or a role, or another key, ends it at once. The cost: one read of the principal store for each request, so the token is not checked by its signature alone. |
| The token carries a stamp of its principal's key: sixteen characters of a hash of the Argon2 hash. | That is how "another key" and "removed and made again" end a token with no list of tokens. Nothing of the key can be got from it. |
| A key is made here by default: 32 random bytes. One can be given. | An agent needs no password that a person thought of. A person can have one, and it is hashed the same way. Nothing here asks how good a given key is. |
| The secret is handed in, and is in no store. | Whoever has it can make a token for anyone. With it outside, what is in the principal store lets nobody sign in. Where it lives is the service's: a file that only its owner reads ([server.md](server.md)). |
| The expiry is asked of the identity's own clock, not of PyJWT. | So a test moves time, and one clock decides. |
| A role is text here, and is not checked. | This piece does not import the gate. The service checks it when it binds. |

## Known limits

- **Small on purpose:** no sign-up, no token that renews another, no second factor, no lock after wrong keys. A deployment that needs those has a system for them and hands the service its tokens.
- **One secret, one algorithm.** HS256 with a shared secret: every process that reads tokens can also make them. Changing the secret ends every token; there is no changing it in steps.
- **A token is not taken back one at a time.** It ends by its time, its role, its key or its principal.
- **One store is built.** The port is held by rules as tests; no second database has run them.
