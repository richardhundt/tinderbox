# Code style

What a class, a store, an error, a test and a route look like in Tinderbox.

**Status, 2026-12-02:** written by Claude at Richard's word. The style is the one of `tinderbox.fillers.agent`, `decision` and `model`, and of `tinderbox.host.dispatch` and `retries`, of which he said that day: "I'm pleased with the code style now, let's keep it this way". The packages built after follow it. Why each point is so is in [engineering-principles.md](engineering-principles.md).

## Classes, with a method for each step

A thing that does several steps is a class, and each step that a deployment might change is a method of its own. No nested functions that carry the logic, and no behaviour that only an edit of the source can change.

```python
class GatedKnowledge:
    def need(self, verb: str, noun: str) -> None: ...        # refuses
    def check(self, change: Change) -> None: ...             # what a change takes
    def readable(self) -> list[str]: ...                     # which types a read with no type is of

    async def get(self, type: str, id: str) -> Entity:
        self.need(READ, type)
        return await self.knowledge.get(type, id)
```

- The docstring of the class names the steps that a subclass can change.
- What classes share goes in a small base class (`ModelFiller` under `AgentFiller` and `DecisionFiller`).
- What differs between deployments is an argument: a store, a clock, a hasher, a policy. Not a global, and not an environment variable read deep inside.
- A plain function is right for a thing with no steps and no state: `fold`, `trigrams`, `nouns`.

## A port, a store, and the rules of every store

A piece that keeps state has three things.

| Thing | What | Example |
|---|---|---|
| The port | A `typing.Protocol` with the methods of a store, each with a docstring that says what it promises | `GrantStore` in `gate/store.py` |
| The first store | A class over one SQLite file, with `create` and `open` | `SqliteGrantStore` in `gate/sqlite.py` |
| The rules | A module of functions that each take "make me an empty store" and assert one rule | `tests/gate/grant_rules.py` |

- **A store is not a coroutine.** The piece over it awaits `asyncio.to_thread(store.method, ...)`.
- **A store does not interpret.** It keeps text, numbers and JSON as it was given them. What a role, a scope or a value means is settled above it.
- **A SQLite store marks its file** with an application id and a `FORM`, and refuses a file that is not its own. A change of the tables is a higher `FORM`, with no code for the old one.
- **One write is one transaction:** the whole of it, or none.

## The library's own types

Where a well-known library has a type for a thing, our signature takes that type.

```python
class DecisionFiller(ModelFiller):
    def __init__(self, protocol: Protocol, model: DecisionModel, role: str, *, settings: DecisionModelSettings | None = None, ...) -> None: ...
```

`DecisionModel` and `DecisionModelSettings` are Pydantic AI's, as `UsageLimits` is. `PasswordHash` is pwdlib's and `OAuth2PasswordBearer` is FastAPI's. We do not wrap them in types of our own.

## Coroutines

- What a caller awaits is `async def`: the methods of a knowledge base, a gate, an identity, a service, a filler.
- A function that only computes is not a coroutine.
- A filler may be either; the dispatcher takes both.

## Errors

- **An error has a name:** `Refused`, `NotFound`, `Unfit`, `UnknownRole`, `BadToken`. A caller, a retry policy and a surface tell errors apart by their class, never by their text.
- **It inherits from the built-in that says its kind,** so that a layer above can treat a kind without importing the piece: `PermissionError` for what is not allowed, `LookupError` for what is not there, `ValueError` for what does not fit.
- **The message says what is wrong and what would be right:** `no scope lets a caller read Order: it takes Order:read`.
- **It is raised where the fault is found and caught where someone is responsible.** No `except` that turns a fault into `None` or a default.
- **What must exist is not optional.** A parameter is `X`, not `X | None` with checks further down. `None` is for a real absence ("no role was named") or for "the usual one" (`settings=None`).

## Data

- What crosses a boundary is a Pydantic model with `extra="forbid"`: a member that is not known is refused, not dropped.
- A name of a thing (`Ref`, `Link`) is frozen.
- Inside a piece, a small `@dataclass(frozen=True)` is enough.
- A secret is never in a `repr`, a log line or an error: `text: str = field(repr=False)`. A store keeps the hash.

## Imports and types

- Imports are absolute and at the top of the module. No relative import, and no import inside a function to dodge a cycle.
- Every parameter and every return has a type. pyright finds nothing in `src`, `tests` and `examples`.
- `Any` is for a value whose form is truly not ours. It is not a way round an import rule: if a layer needs another's types, it is in the wrong layer.
- A module in `tinderbox.rest` has no `from __future__ import annotations`: FastAPI reads the annotations of a route as they are.

## Words

- A module opens with a docstring that says what the thing is, in plain words, and shows it in a few lines of use.
- A docstring says what a method gives and what it refuses. A comment says why, where the code cannot.
- Names are whole words: `knowledge`, `scopes`, `refused`. A test reads as a sentence.

## Prompts

Every text that a model is shown is a Jinja template in `fillers/templates/`, with a method of the same name on `Prompts`. A deployment replaces one by text, by a directory, or by a subclass. No prompt is put together inside a function.

## Plugins

```python
class WebServer(Plugin[WebServerConfig]):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        ctx.spawn(lambda: self.serve(rest), stop=self.stop)
```

- `needs` and `provides` say everything that the plugin takes and gives. Nothing is reached for that is not named there.
- Its settings are a `PluginConfig` of its own. No secret is a setting; a setting names where the secret is.
- Whatever it registers has an undo, and goes through `ctx.enter`, `ctx.defer`, `ctx.provide` or `ctx.spawn`.
- A service that others add to gives a context manager for the adding (`RestApp.include`), so that the undo comes with it.
- It is not inside a piece.

## Routes

```python
@router.get("/entities/{type}/{id}")
async def get(type: str, id: str, seen: Seen) -> Entity:
    """One entity."""
    return await seen.get(type, id)
```

- A route takes one of the dependencies `Seen`, `Admin` or `Caller` (`rest/deps.py`), so it is behind a token.
- Its body and its answer are Pydantic models with names, and its docstring is the text of the API page.
- It hands over and returns. An `if` that refuses belongs in the service.
- An error becomes a status in one table, `rest/errors.py`.

## Commands

Richard, 2026-12-03: "For the CLI commands, let's use `Typer`. We're going modern Python, are all in on Pydantic, so we might as well be kool kids compliant there too. It reads nicer too."

A package that is run from a shell has its commands in `__main__.py`, as a Typer app: one function for each command, its arguments and options as `Annotated` parameters, its docstring as the help.

```python
app = typer.Typer(help="A durable list of JSON values.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Where = Annotated[Path, typer.Argument(help="The SQLite file of the log.")]

@app.command()
def read(path: Where, start: Annotated[int, typer.Option("--from", help="The offset of the first entry to print.")] = 0) -> None:
    """Print the entries from an offset."""
```

- **`main(arguments)` gives the code that the shell gets.** 0; 1, with what was wrong in one line on the standard error, `FileNotFoundError: no log at x`; 2, in Typer's own words, for a command that is written wrong. A command raises the error of the package; `main` names the classes that are said in one line. A test calls `main([...])`.
- **`pretty_exceptions_show_locals=False`, always.** Typer's trace of an error that nobody caught can show the local variables, and a command has keys among them.
- **Only `__main__.py` imports Typer,** and no other module imports `__main__`. A package that is used as a library needs no Typer, a piece above all. `tests/test_pieces.py` holds it.
- **These commands work on the files of a deployment and ask for no token.** They are the operator's, on the machine. A command that talks to a running deployment over HTTP is another thing; see "Not settled".

## Tests

```python
async def test_gate_3_a_role_that_no_loaded_protocol_has_is_refused(gate: Gate) -> None:
    with pytest.raises(UnknownRole, match="'clerk' is not a role of protocol 'Refund': customer, support"):
        await gate.grant("Refund/clerk", "Order:read")
```

- **The name is the rule:** its number in the package's document, and its sentence.
- **Real things only.** A real store in `tmp_path`, a real protocol compiled from a charter, the real app through FastAPI's test client. No mock, and no stand-in class with canned answers.
- **A piece is tested without the pieces that it does not need.** The knowledge base, the gate and identity are tested with no other piece. The host runs over a real log, since it has none of its own. What needs the knowledge base and the gate together is a test of the service.
- **Data that tests share** is in a module with a name of its own (`shop_data.py`), not imported from `conftest`.
- **Nothing outside:** no model endpoint, no network. Time is a clock that the test sets.
- **No secret shown:** a key or a token is asserted on, never printed.
- **Then break it.** Each new behaviour is taken out, one line at a time, to see a test fail.

## Not settled

- **A formatter and a line length.** None is configured. Lines run long where a statement reads as one.
- **`from conftest import` in `tests/fillers`.** It is the pattern that the other test folders dropped.
- **`tb`, a command for operations.** Named by Richard on 2026-12-03 and not built: "I'd like to have a `tb` CLI eventually too for operations that we can extend easily. This would talk to the REST endpoint though, so the REST surface starts shaping into a control plane. So `tb serve` and `tb auth login` which stores a token. The usual kubernetes style patterns." And how he has built such a thing before: "first build an SDK which wraps the HTTP surface and then implement the CLI in terms of the SDK". So the order is an SDK over the HTTP surface, then `tb` as Typer commands over the SDK. **Where the SDK lives is decided** (Richard, the same day: "Anything speak against `tinderbox.sdk`? I guess you may want to install it without any dependency on the rest of the package."; to Claude's recommendation: "Agreed."): the import package `tinderbox.sdk`, in a distribution of its own in this repository, so that it installs with `httpx` and Pydantic and nothing else; a piece by the import rule, since it imports no other package of Tinderbox. Still open: whether its models are its own, held to the server's OpenAPI document by a test, or the server's; and `tb serve`, which needs the kernel and would be added to `tb` by the server's distribution through an entry point.
