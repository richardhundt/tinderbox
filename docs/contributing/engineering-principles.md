# Engineering principles

How code is built in Tinderbox, and why. Each principle says whose it is: Richard's, with his words and the date, or Claude's proposal.

**Status, 2026-12-02:** written by Claude at Richard's word, from what he said while the first packages were built.

**Beside this:** [PRINCIPLES.md](../../PRINCIPLES.md) says what the *system* is held to (one synchronous write, an actor proposes and the engine decides, one gate) and has the tripwires. It is proposed and not accepted. Where a principle below is also there, its number is given.

## 1. One concern for each piece

A piece knows its own concern and nothing else.

> "given an ontology, let me read and write entities and their relationships without having to project the ontology into DDL statements and a fixed table-per-type schema. That's really all it should know." (Richard, 2026-12-02, of the knowledge base)

When a design loads a second concern into a piece, the second concern is a piece of its own, or belongs to whoever combines them. The knowledge base lost a log, receipts and a gate that way before it was built, and its HTTP module after.

## 2. Loosely coupled, in three kinds of package

> "My goal is to build this up in loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before." (Richard, 2026-12-02)

A piece imports no other package of Tinderbox. A service combines pieces and keeps no store. A surface carries a service to its callers and decides nothing. Nothing imports upward ([architecture.md](architecture.md); principle 2).

What two pieces need of each other is a form of data that is written down, not an import.

**A combination is a concern too, and needs a home.** Claude first put the gated view of the knowledge base inside the gate, reading the knowledge base's data by the names of its members. That kept the import rule in letter only. Richard: "`GatedKnowledge` must combine `Gate` and `Knowledge` somehow, so a fourth thing". When two pieces must meet, they meet in a service.

## 3. Storage behind a port

> "I don't want to assume that SQLite will be running in production for all users." (Richard, 2026-12-02)

> "Even if we build the log, the RBAC and the knowledge base on the same underlying physical SQLite database, each storage layer should be cleanly replaceable by a different store without interfering with the other two." (Richard, 2026-12-02)

- Each piece that keeps state has a port, and SQLite is its first store.
- Each store has a file of its own. No join, no foreign key and no transaction reaches across two stores (tripwire 1).
- What a port promises is written as rules that run against any store.
- What a value means is settled before a store sees it. A store keeps and compares; it does not interpret.

## 4. Two layers for anything that is served

> "we'd have the knowledge server be a service component which does the combining but knows nothing about HTTP, and we have a thin HTTP layer which uses FastAPI's DI to get a handle on that service object, handles all the HTTP input/output with a Pydantic typed self-documenting API, and dispatches to the service object. Again, two layers. Separate concerns. Wiring it all together can happen in `lifespan`" (Richard, 2026-12-02)

- The service is usable with no HTTP at all: from an actor's tools, from a shell, from a test.
- **Every refusal is in the service** (Claude's wording, in the design that Richard confirmed). A surface turns a named error into a status. A second surface is then held to the same rules without copying them.
- Nothing is wired at import. `lifespan` opens the service and closes it.

## 5. Nothing is served that is not secure

> "I would move it out completely. It is insufficient as an HTTP layer because it is insecure" (Richard, 2026-12-02, of the knowledge piece's own app)

A surface has no route that reads or writes without saying who is asking. A part that would need its user to add the security is not shipped as if it were whole.

## 6. Familiar tools before our own

> "FastAPI, Pydantic, Pydantic AI are all on the table." and "using familiar tools where appropriate (including not inventing our own OpenAI compatible provider, unless absolutely required)" (Richard, 2026-12-02)

> "FastAPI has building blocks for all this" (Richard, 2026-12-02, of signing in)

- A well-known library comes before a thing of our own (principle 10). When a framework that is in use has a guide for the job, the guide's building blocks are the first choice.
- The library's own types are in our signatures (`UsageLimits`, `ModelSettings`, `PasswordHash`, `OAuth2PasswordBearer`), so that what a reader knows of the library holds here.
- No GPL code or dependency (principle 12).

Claude twice built its own instead: a model provider, and tokens kept in a store. Both were built again on the library.

## 7. A deployment changes behaviour without editing a source

> "Our `agent.py` makes too many assumptions about the prompts which are assembled inline, I can no control over that without editing the sources. It's all nested functions and not really OO" (Richard, 2026-12-02)

- Classes, with one method for each step that a deployment might change.
- Every text that a model is shown is a template that can be replaced.
- What differs between deployments is handed in: a store, a clock, a hasher, a policy, a lifetime.

## 8. Coroutines first

> "I would also lean toward async as first class (it's easier to call synchronous functions from coroutines, but the reverse isn't true)" (Richard, 2026-12-02)

What a caller awaits is a coroutine. A store is not one: its calls are short, and the piece over it gives each a thread.

## 9. A minimal core, extended from outside

> "Tinderbox is an minimal but extensible runtime stack [...] If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek). Extensions could include A2A, MCP, AG-UI, transaction signing and more." (Richard, 2026-12-02)

> "multi-tenancy is not a requirement for Tinderbox. This is the 'lite' version, after all." (Richard, 2026-12-02)

> "the RBAC system for our purposes is not general. It's designed to load and work with protocols. Otherwise go use Keycloak or something else." (Richard, 2026-12-02)

- The core has what hosting a protocol usefully needs: [project-intent.md](project-intent.md) has the list. What is beyond that is an extension, and the core gets the seam for it, not the extension.
- A seam is built so that an extension needs no edit of the core: a port, an actor, a surface, a method that a subclass replaces, a service that a plugin adds to.
- An extension is a plugin that the [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md) mounts from a deployment file. No piece imports the kernel: a package is made mountable by a plugin beside it.
- Prefer leaving out to adding (principle 10). A thing is built for what Tinderbox does with it, not to be general. The kernel is the one part that is to be general: its question is whether a deployment could build what it wants with no change to Tinderbox.
- When a general system exists for a job, a deployment that needs the general case uses that system, and Tinderbox has the seam for it.
- A convenience is allowed, "so that you don't *have to* run another auth system", and stays small.
- Nothing comes over from the platform because the platform had it.

## 10. Fail loud

From the platform, kept as principle 12.

- What must exist is demanded, not typed as optional and checked for later.
- An error travels to whoever is responsible. It is not caught where it is found and turned into a quiet default.
- No branch reads an old form of data. The form changes and the data is made again.
- No mocks: a test runs the real thing over a real store in a temporary directory.

## 11. A rule is written down, numbered and tested

Claude's practice; Richard, 2026-12-02, of the code that follows it: "I'm pleased with the code style now, let's keep it this way".

- What a package does is a list of rules in its document, each with a number (`GATE-3`).
- Each rule has a test with the number in its name.
- A choice that was open is written down with what it costs, and what is not done is a known limit.
- A claim says what it rests on: decided by Richard, with his words; proposed; run; or argued.

## 12. The semantics are flint-lang's

The language, the engine and the verifier are used as a library (principle 4). What Tinderbox needs of them is asked for there, not copied or changed here. A question about what the engine does is answered from flint-lang's specification, with the rule cited.

## 13. A question is not a build

From `CLAUDE.md`. What is open is Richard's to settle and is not settled by building. What is agreed is built with its small choices made and listed. A decision that says no to something is kept as a record: [decisions/](decisions/index.md).
