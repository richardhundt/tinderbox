# Engineering Principles

Read this before any design discussion or behavioral change.

1. **One synchronous write.** Every stateful component has one authoritative append-only log, and appending to it is the only synchronous write. All other stores are derived projections that can be deleted and rebuilt from the log.
2. **Components couple through data, not imports.** Shared contracts are small, explicit data structures: `flint-lang`'s protocol document, record, transaction, outcome, message template, and sent message; plus Tinderbox's entry, envelope, fact, and receipt. No component imports another component; each may import `flint-lang`.
   **Three-tier package hierarchy:** A **component** owns a single concern and at most one store, importing no other Tinderbox package. A **service** composes components, owns no store, and knows nothing about HTTP. A **surface** exposes a service to external callers (HTTP, tools, MCP, bridge, limits), owns no store, and makes no domain authorization decisions. Nothing imports upward; `tests/test_components.py` enforces every boundary.
3. **Each component runs standalone.** Every component can be executed and tested in isolation with files or JSON in and out, without any other Tinderbox package.
4. **The engine is `flint-lang`.** Used strictly as a library—never forked or modified from this repository. Engine requirements are raised upstream in `flint-lang`.
5. **An actor proposes; the engine decides.** A role actor receives a `Turn` (its enabled templates and its own per-role record) and returns one transaction or `None`. Side effects in the external world happen asynchronously in log consumers after an entry is committed.
6. **The knowledge base never changes protocol enablement.** Only a role's protocol record determines which messages it may send.
7. **One access gate.** Every read and write to the knowledge base passes through `Gate`. Who may submit as a role belongs to the host/runtime; what a role knows belongs to the protocol. These three concerns are never mixed.
8. **Time is the log offset.** Knowledge base reads return a receipt recorded alongside transactions. Point-in-time queries ("as of offset N") are answered by replaying the log.
9. **No built-in multi-tenancy.** A deployment is a single directory with one file per store; running two deployments means running two directories. No table has a `tenant_id` column and no query carries a tenant filter. Deployments that want multi-tenancy compose isolated Firebox plugin groups (`isolate: true`), each with its own directory and stores.
10. **Minimal components, general kernel.** One Python implementation over SQLite. Components, services, and surfaces stay minimal—prefer omitting features unless Tinderbox actually needs them. The Firebox plugin kernel follows the opposite rule: preserve general composition mechanisms so deployments can assemble custom applications without modifying Tinderbox.
    **Familiar tools:** Prefer established libraries (Pydantic AI, Pydantic, FastAPI, Typer) over custom infrastructure. Use subclassable classes rather than closures for extension points. Keep all model prompts replaceable without editing source files. Prefer async coroutines for I/O boundaries.
11. **Cross-component checks return findings.** Validation across components is implemented as a data-returning check that a deployment may enforce, never as a hard refusal coupling two components.
12. **Fail loudly.** No mocks in tests. No backward-compatibility branches. No GPL code or dependencies.
13. **The kernel offers interception; Tinderbox abstains.** Firebox allows plugins to observe, wrap, or short-circuit operations (including protocol dispatch). Tinderbox's built-in packages may observe events, but never use interception to block or alter protocol messages—every enabled, valid message is recorded as sent. Deployment-supplied plugins that override core dispatch behavior assume responsibility for those semantics.

## Tripwires

Check every design change against these questions. A "yes" means stop and discuss before building:

1. Does it add a second synchronous write, or require two stores to commit atomically together?
2. Does it make a component import another Tinderbox package, give a service or surface its own store, or put domain refusals in a Tinderbox surface?
3. Does Tinderbox's own code allow anything other than the protocol record to change what a role may send? (Providing an interception hook for deployment plugins does not violate this—see Principle 13.)
4. Does it assume global ordering between two agents, or a single place holding an entire enactment? (`flint-lang` has neither.)
5. Does it persist state in a projection that cannot be rebuilt from the log?
6. Does it add a tenant column or tenant filter?
7. Does it require a change in `flint-lang`?
8. Does it pull in legacy platform complexity that nothing asked for?
9. Does any built-in Tinderbox component require an interception listener to function, or change behavior when no listener is attached?
