# Engineering principles

How code is structured and built in Tinderbox, and why.

**Related:** [PRINCIPLES.md](../../PRINCIPLES.md) defines system-level invariants (single synchronous write, actors propose while the engine decides, single gate) and tripwire questions. Cross-references below cite their numbers where they overlap.

## 1. One concern per component

Each component owns one responsibility and nothing else. For example, the knowledge base reads and writes ontology-validated entities and relationships without projecting the ontology into per-type DDL tables—and owns nothing beyond that concern.

If a design pulls a second concern into a component, split that concern into its own component or move it to the service that composes them. By this rule, the knowledge base dropped its log, receipts, and gate before implementation, and moved its HTTP layer out afterward.

## 2. Loose coupling across three package tiers

Tinderbox is built from loosely coupled packages with a clear separation of concerns so unrelated subsystems do not tangle together.

A component imports no other `tinderbox` package. A service composes components and owns no persistent store. A surface exposes a service to callers and makes no domain policy decisions. Imports never point upward ([architecture.md](architecture.md); principle 2).

When two components need to interoperate, they share a documented data contract rather than importing each other.

**Composition is its own concern.** Combining components—such as gating knowledge-base operations with role scopes in `GatedKnowledge`—belongs in a dedicated service layer rather than inside one of the components via duck-typed attribute access.

## 3. Storage behind a port

SQLite is the built-in default, not a production assumption. Each storage layer—log, authorization grants, principals, host state, knowledge base, trajectories—must be cleanly replaceable with another backend without interfering with the others.

- Every stateful component defines a storage port (`typing.Protocol`), with SQLite as its built-in implementation.
- Each store owns a dedicated file. No join, foreign key, or transaction spans two stores (tripwire 1).
- Every port's contract is verified by backend-agnostic test rules that run against any implementation.
- Domain validation happens above the store. A store persists and queries data without interpreting it.

## 4. Two layers for every served API

Every served subsystem is split into two layers with distinct concerns: a transport-agnostic service that composes components and knows nothing about HTTP, and a thin HTTP surface that uses FastAPI dependency injection to access the service, validates Pydantic-typed self-documenting inputs and outputs, and delegates to the service.

- Services work without HTTP: in-process from agent tools, from shell CLIs, and in tests.
- **All authorization and domain rejections live in the service.** Surfaces only translate typed exceptions into transport status codes, so additional surfaces inherit identical rules without duplicating checks.
- Nothing is wired at import time. Application `lifespan` (or plugin `mount`) opens and closes services.

## 5. Never ship an unsecured surface

No surface exposes read or write endpoints without authenticating the caller. Do not ship a partial transport layer (such as an unauthenticated built-in HTTP app on a component) that relies on users bolting on security themselves.

## 6. Familiar libraries before custom code

Use established Python libraries—such as FastAPI, Pydantic, and Pydantic AI—rather than building bespoke wrappers or custom provider and authentication layers when standard building blocks already exist.

- Prefer established libraries over bespoke implementations (principle 10). When a framework in use provides standard building blocks, start there.
- Expose library types directly in signatures (`UsageLimits`, `ModelSettings`, `PasswordHash`, `OAuth2PasswordBearer`) so familiarity with the library transfers directly to Tinderbox.
- Do not include GPL-licensed code or dependencies (principle 12).

## 7. Configurable deployments without source edits

Deployments must be able to customize prompts, policies, and actor steps without editing library source code or working around nested closures.

- Structure multi-step components as classes with an overridable method for each customizable step.
- Store all model prompts as replaceable Jinja templates rather than assembling them inline.
- Pass deployment-varying collaborators explicitly (stores, clocks, password hashers, retry policies, token lifetimes).

## 8. Async first

Async is first-class across Tinderbox because calling synchronous functions from coroutines is straightforward, whereas the reverse is not.

Public service and component operations are coroutines (`async def`). Storage ports remain synchronous because individual store calls are brief and the owning component delegates them via `asyncio.to_thread`.

## 9. Minimal core, extensible from outside

Tinderbox is a minimal, extensible runtime stack: features outside the core (such as A2A, MCP, AG-UI, or transaction signing) are added via plugins rather than baked into core packages. Multi-tenancy and general-purpose RBAC are explicitly out of scope for the core; the built-in RBAC system is scoped specifically to loaded protocols, and deployments needing a general identity or access system can integrate an external one (such as Keycloak).

- Keep the core focused on what is needed to host protocols effectively ([project-intent.md](project-intent.md)). Features beyond that belong in extensions, and the core provides clean seams rather than baking the extensions in.
- Design extension seams so extensions never modify core source code: storage ports, role actors, surfaces, overridable methods, runtime events, and services that accept dynamic plugin registrations.
- Package extensions as plugins mounted by [firebox](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md) from a deployment YAML file. Components never import the kernel; plugins live in services, surfaces, or external packages.
- Prefer omission over speculation (principle 10). Build each component for Tinderbox's concrete needs rather than general-purpose frameworks. The one intentionally general part is the plugin kernel, whose goal is letting deployments compose arbitrary extensions without changing Tinderbox.
- When a mature external system already solves the general problem, provide a seam for integrating it rather than rebuilding it.
- Small built-in conveniences (such as local auth) are acceptable so deployments are not forced to run a separate auth system, provided they remain small.
- Never port features from `flint-platform` merely because the platform had them.

## 10. Fail loudly

Carried over from the platform as principle 12.

- Require mandatory arguments up front instead of typing them as optional and checking them later.
- Let exceptions propagate to the layer responsible for handling them; do not catch and convert errors into silent defaults.
- Do not add backward-compatibility branches for obsolete store formats; bump `FORM` and rebuild the store.
- Do not mock in tests: exercise real implementations against real stores in temporary directories.

## 11. Numbered, documented, and tested rules

- Specify each package's behavior as numbered rules in its doc (for example, `GATE-3`).
- Cover every rule with a test that includes the rule number in its name.
- Document open design choices with their trade-offs and maintain a "Known limits" list in each package doc.
- Distinguish settled decisions, open proposals, and verified behavior clearly in docs and ADRs.

## 12. Protocol semantics belong to `flint-lang`

`flint-lang` provides the language, engine, and verifier as an external library (principle 4). Request needed changes in `flint-lang` rather than copying or re-implementing protocol semantics in Tinderbox. Answer questions about engine behavior by citing the relevant rule in `flint-lang`'s specification.

## 13. Decisions precede implementation

Open architectural and design questions must be resolved explicitly rather than settled implicitly by writing code. Implement agreed work while documenting minor trade-offs made along the way, and record architectural rejections as ADRs in [decisions/](decisions/index.md).
