# Code style

Conventions for classes, stores, errors, plugins, routes, CLI commands, and tests in Tinderbox.

Reference implementations for this style include `tinderbox.actors` (`agent`, `decision`, `model`) and `tinderbox.host` (`dispatch`, `retries`). Rationale for each convention is in [engineering-principles.md](engineering-principles.md).

## Classes with overridable step methods

Any component that performs multiple steps is a class, with each customizable step exposed as its own method. Avoid nested functions that hide core logic, and avoid behavior that can only be changed by editing source code.

```python
class GatedKnowledge:
    def require(self, verb: str, noun: str) -> None: ...      # raises PermissionDeniedError
    def authorize_change(self, change: Change) -> None: ...   # checks scopes required by a change
    def readable(self) -> list[str]: ...                      # entity types readable under current scopes

    async def get(self, type: str, id: str) -> Entity:
        self.require(READ, type)
        return await self.knowledge.get(type, id)
```

- Document subclass extension points in the class docstring under `Subclass hooks:`.
- Extract shared behavior into a small base class (such as `ModelActor` beneath `AgentActor` and `DecisionActor`).
- Inject deployment-specific dependencies as constructor arguments (store, clock, password hasher, retry policy)—never read globals or environment variables deep inside library code.
- Use plain functions for stateless, single-step operations (`fold`, `trigrams`, `nouns`).

## Storage ports, backends, and contract tests

Every stateful component defines three parts:

| Part | Purpose | Example |
|---|---|---|
| Storage port | A `typing.Protocol` specifying store methods and their contracts | `GrantStore` in `gate/store.py` |
| Built-in store | Single-file SQLite implementation with `create` and `open` classmethods | `SqliteGrantStore` in `gate/sqlite.py` |
| Contract rules | Test functions taking an empty-store factory and asserting one rule each | `tests/gate/grant_rules.py` |

- **Store methods are synchronous.** The owning component runs store calls off the event loop via `asyncio.to_thread(store.method, ...)`.
- **Stores do not interpret domain semantics.** They persist and query text, numbers, and JSON verbatim; validation and meaning belong above the store.
- **SQLite stores stamp their files** with `APPLICATION_ID` (`PRAGMA application_id`) and `FORM` (`PRAGMA user_version`), rejecting files that do not match. Schema changes increment `FORM` with no backward-compatibility code for older formats.
- **Each write is atomic:** one transaction, all or nothing.

## Library types in public signatures

When a dependency already provides a well-known type, accept and expose that type directly rather than wrapping it.

```python
class DecisionActor(ModelActor):
    def __init__(self, protocol: Protocol, model: DecisionModel, role: str, *, settings: DecisionModelSettings | None = None, ...) -> None: ...
```

`DecisionModel`, `DecisionModelSettings`, and `UsageLimits` come from Pydantic AI; `PasswordHash` comes from `pwdlib`; `OAuth2PasswordBearer` comes from FastAPI. Do not wrap them in custom mirror classes.

## Async and sync functions

- Operations awaited by callers are `async def`: methods on `KnowledgeBase`, `Gate`, `Identity`, `KnowledgeService`, and `ModelActor`.
- Pure computations are synchronous functions.
- Actors may be either sync or async callables; `Dispatcher` supports both.

## Errors

- **Custom exceptions use the `*Error` suffix:** `PermissionDeniedError`, `NotFoundError`, `SchemaViolationError`, `UnknownRoleError`, `InvalidTokenError`. Callers, retry policies, and HTTP error handlers match exception classes, never message strings.
- **Subclass the matching built-in exception** so upper layers can handle categories without importing component-specific classes: `PermissionError` for authorization failures, `LookupError` for missing resources, `ValueError` for invalid inputs or schema violations.
- **Error messages state both what failed and what is required:** `no scope lets a caller read Order: it takes Order:read`.
- **Raise at the point of detection and catch only where a layer can handle it.** Never swallow exceptions into `None` or a silent fallback.
- **Do not type required parameters as optional.** Accept `X`, not `X | None` with runtime null checks later. Reserve `None` for genuine absence (for example, no role specified) or standard defaults (`settings=None`).

## Data models

- Boundary payloads use Pydantic models with `extra="forbid"` so unknown fields are rejected rather than silently dropped.
- Identifiers and value objects (`Ref`, `Link`) are frozen.
- Internal component records use lightweight `@dataclass(frozen=True)` types (such as `TurnName`, `StoredEvent`, and `TurnKey` tuples).
- Secrets never appear in `repr`, logs, or error messages (for example, `text: str = field(repr=False)` on `Token`). Stores persist only password/key hashes.

## Imports and typing

- Use absolute imports at the top of each module. Never use relative imports or function-local imports to work around cycles.
- Annotate every parameter and return value. `pyright` must pass with zero errors across `src`, `tests`, and `examples`.
- Use `Any` only for genuinely untyped external payloads—never to bypass package import rules. If a layer needs another layer's types, reconsider which layer the code belongs in.
- Omit `from __future__ import annotations` in `tinderbox.rest`: FastAPI evaluates route and dependency annotations at runtime.

## Words

- **Use standard software engineering terminology** in docstrings, comments, and identifiers: match the identifier's own verb (`assign`, `dispatch`, `require`), use established terms (`pending`, `raises`, `no-op`, single-flight `TurnKey`, `ConcurrencyLimits`), and avoid non-standard plain-word circumlocutions.
- **Module docstrings** open with a concise summary and a brief usage snippet.
- **Class and method docstrings** state contracts clearly using Google-style `Args:`, `Returns:`, and `Raises:` sections where helpful (and `Subclass hooks:` for extensible classes). Keep quotes and design history out of docstrings and code comments—those belong in docs and decision records.
- **Comments** explain *why* when the code itself cannot.
- **Identifiers** use complete words (`knowledge`, `scopes`, `authorize_change`), and test function names read as sentences describing the rule under test.

## Prompts

Every prompt sent to a model lives in a Jinja template under `actors/templates/`, exposed via a corresponding method on `Prompts`. Deployments override templates by string, template directory, or subclass—never assemble prompts inline inside actor functions.

## Plugins

```python
class WebServer(Plugin[WebServerConfig]):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        self.rest = rest = ctx.get(RestApp)
        self.events = ctx.events
        grace = ctx.grace
        ctx.spawn(lambda: self.serve(rest, grace), stop=self.stop)
```

- Declare every dependency in `needs` and every exported service in `provides`. Never fetch undeclared services.
- Define a dedicated `PluginConfig` subclass for plugin settings. Never place secrets directly in config values; configure paths or environment variable names instead.
- Register every resource with an undo hook via `ctx.enter`, `ctx.defer`, `ctx.provide`, or `ctx.spawn`.
- Services that accept dynamic registrations expose context managers (`RestApp.include`, `Runtime.assign`, `Runtime.attach`) so unregistration is automatic on unmount.
- Never place a plugin inside a component package.

## Routes

```python
@router.get("/entities/{type}/{id:path}")
async def get(type: str, id: str, knowledge: ScopedKnowledge) -> Entity:
    """Fetch a single entity by type and ID."""
    return await knowledge.get(type, id)
```

- Every protected route declares an authentication dependency from `tinderbox.rest.deps` (`ScopedKnowledge`, `Admin`, `Caller`, `RoleDep`, `OperatorDep`, or `Watcher`).
- Request and response bodies use named Pydantic models, and route docstrings populate the OpenAPI documentation.
- Handlers stay thin: forward inputs and return service results. Move authorization and domain validation into the service layer.
- Map exceptions to HTTP status codes in one central table: `STATUS` in `tinderbox.rest.errors`.

## Commands

Packages with a shell CLI use Typer, matching Tinderbox's modern Python and Pydantic typing conventions. Each CLI defines a Typer app in `__main__.py`: one function per command, `Annotated` parameters for arguments and options, and docstrings for help text.

```python
app = typer.Typer(help="A durable list of JSON values.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Where = Annotated[Path, typer.Argument(help="The SQLite file of the log.")]
From = Annotated[int, typer.Option("--from", help="The offset of the first entry to print.")]

@app.command()
def read(path: Where, start: From = 0) -> None:
    """Print entries starting at an offset."""
```

- **`main(arguments)` returns the process exit code:** `0` on success; `1` with a single-line error on stderr (`FileNotFoundError: no log at x`) for expected domain errors listed in `ERRORS`; `2` (from Typer) for CLI usage errors. Commands raise package exceptions directly, and tests call `main([...])`.
- **Always set `pretty_exceptions_show_locals=False`.** Unhandled exception tracebacks with local variables can leak keys or tokens.
- **Only `__main__.py` imports Typer,** and no other module imports `__main__`. Library users of a package—especially a component—never depend on Typer. `tests/test_components.py` enforces this rule.
- **Package CLIs operate on local deployment files without a token.** A remote operations CLI talking over HTTP is separate (see "Not settled" below).

## Tests

```python
async def test_gate_3_a_role_that_no_loaded_protocol_has_is_refused(gate: Gate) -> None:
    with pytest.raises(UnknownRoleError, match="'clerk' is not a role of protocol 'Refund': customer, support"):
        await gate.grant("Refund/clerk", "Order:read")
```

- **Name tests after their rules:** include the rule number from the package doc and a sentence describing the invariant.
- **Test real behavior, never mocks.** Use real stores in `tmp_path`, real compiled protocols, and FastAPI's real test client—no mocks or canned stand-ins.
- **Test components in isolation.** `knowledge`, `gate`, and `identity` tests import no other components; `host` tests run over a real `SqliteLog`; cross-component interactions are tested in the owning service's test suite.
- **Put shared test fixtures/data in named modules** (`shop_data.py`), not imported directly from `conftest.py`.
- **Stay offline and deterministic:** no live model endpoints, no network access, and injected clocks for time-sensitive behavior.
- **Never expose secrets:** assert on keys and tokens without printing them.
- **Mutation-check new tests:** remove each line of new behavior in turn and verify that a test catches the regression.

## Not settled

- **Formatter and line length.** No formatter is configured yet; statements stay on one line when that reads more clearly.
- **`from conftest import` in `tests/actors`.** `test_form.py` and `test_counter.py` still import helpers from `conftest`; newer test directories use dedicated `*_data.py` modules.
- **`tb` operations CLI and SDK.** Planned but not yet built: an extensible `tb` operations CLI (`tb serve`, `tb auth login` with stored tokens, and related remote operations) talking to the REST surface as a control plane. Implementation order is to build an HTTP client SDK first and implement the CLI on top of it. `tinderbox.sdk` will live in its own installable distribution inside this repository so callers can install it without pulling in server dependencies; it will depend only on `httpx` and Pydantic and import no other `tinderbox` package (making it a component under the import rules). Open questions: whether `tinderbox.sdk` maintains its own models verified against the server's OpenAPI schema or shares server models, and how the server distribution will register `tb serve` via an entry point since it requires `firebox`.
