# Contributing to Tinderbox

What to read, how to run things, and what a change has to bring with it.

**Status, 2026-12-02:** written by Claude at Richard's word. It describes the repository as it is on that day. Where a sentence is Richard's, his words are quoted; the rest is Claude's and his to change.

## Read, in this order

| Document | What it tells you |
|---|---|
| [../../README.md](../../README.md) | What Tinderbox is, how to install it, the layout. |
| [project-intent.md](project-intent.md) | What the project is for, in Richard's words: what belongs in the core, what is an extension, and how to tell which a proposal is. |
| [architecture.md](architecture.md) | The packages, what each may import, where state lives, and the two flows through the system. |
| [architecture/primitives.yaml](architecture/primitives.yaml) | The map of the system's primitives: what there is to build with, and which decision records shape each. |
| [engineering-principles.md](engineering-principles.md) | How code is built here, and why. |
| [code-style.md](code-style.md) | What a class, a store, an error, a test and a route look like. |
| [decisions/](decisions/index.md) | The decision records, and when to write one. |
| [../../PRINCIPLES.md](../../PRINCIPLES.md) | What the system is held to, and the tripwires. Proposed; Richard has not accepted them. |
| [../founding.md](../founding.md) | What was said and decided in the first days, with dates. |

Each package has a document of its own under `docs/`, with its rules, its choices and its limits: [log](../log.md), [host](../host.md), [fillers](../fillers.md), [knowledge](../knowledge.md), [gate](../gate.md), [identity](../identity.md), [server](../server.md), [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), [plugins](../plugins.md), [tools](../tools.md), [runtime](../runtime.md), [bridge](../bridge.md), [trajectory](../trajectory.md).

## Set up

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang      # the engine, from its checkout
_venv/bin/pip install -e '.[test]'
_venv/bin/pip install -e ../firebox --no-deps   # the kernel, from its checkout, while it is ahead of PyPI
```

flint-lang is used as a library from its checkout. Nothing in it is changed from here.

**firebox between releases.** `pyproject.toml` names the last firebox release that Tinderbox ran on. While firebox's checkout is ahead of that release, Tinderbox uses the checkout, installed by the last line above. A firebox release is not made to move code into Tinderbox: firebox's work is collected and released together. Two rules keep the link traceable:

- A Tinderbox commit that needs unreleased firebox must name the firebox commit that it was tested on, in its message: `Tested on firebox 9f07f92.`
- The commit that follows a firebox release raises the floor in `pyproject.toml`, and the environment goes back to the released package: `_venv/bin/pip uninstall -y firebox && _venv/bin/pip install 'firebox>=X.Y'`.

## The loop

```bash
PYDANTIC_AI_NO_BANNER=1 _venv/bin/python -m pytest -q          # every test, about 15 seconds
PYDANTIC_AI_NO_BANNER=1 _venv/bin/python -m pytest -q tests/gate
pyright --pythonpath _venv/bin/python src tests examples       # finds nothing, and stays that way
```

- **No test reaches a model or a network.** A run against a model endpoint is done by hand and written down in the package's document.
- **No test prints a key or a token,** and none puts one in the message of a failed assertion.

## Before a change

1. **Does it belong, and where?** [project-intent.md](project-intent.md) says what is core and what is an extension. A need that a primitive already covers is answered with that primitive.
2. **Which primitives does it touch, and how?** By the labels of [primitives.yaml](architecture/primitives.yaml): it *composes* existing primitives without changing them, it *extends* one (its behaviour, shape or contract), or it *adds* one.
3. **Which kind of package is it in?** A piece, a service or a surface: [architecture.md](architecture.md). What it may import follows from that.
4. **Does it trip a wire?** The tripwires are at the end of [PRINCIPLES.md](../../PRINCIPLES.md). A "yes" means talk first.
5. **Is it a decision or a build?** A question that is Richard's is put to him and not settled by building. A decision that says no to something gets a record: [decisions/](decisions/index.md).

## What a change brings with it

| A change to | Brings |
|---|---|
| What a package does | A rule in its document, with a number, and a test with that number in its name. A rule that changes keeps its number; one that goes away is taken out of both. |
| A port | The rule in the port's rules module (`log_rules.py`, `store_rules.py`, `grant_rules.py`, `principal_rules.py`), so that every store is held to it. |
| The form of what a store keeps | A higher `FORM` in the store. No branch reads the old form: the data is made again. |
| The imports of a package | Its line in `tests/test_pieces.py`, on purpose. |
| A new primitive, or one that is reshaped | Its entry in `architecture/primitives.yaml`, in the same change. Ordinary work on a primitive does not touch that file. |
| The dependencies | Its line in `pyproject.toml`, with a licence that is not GPL, and the licence named where the change is written down. |
| A choice that was open | A row in "Choices that Claude made" (or whose it is) in the package's document: why, and what it costs. |
| What is not done | A line in "Known limits" in the package's document. |

A change is checked by breaking it: take the new behaviour out, one line at a time, and see that a test fails for each. A break that no test catches means a rule has no test.

## Adding things

**A store for another database.** Write a class with the methods of the port (`Log`, `Store`, `GrantStore`, `PrincipalStore`). Add a test module that runs the port's rules against it, as `test_sqlite_store.py` does. Nothing else changes: a service is made from pieces over any store.

**A piece.** A package under `src/tinderbox/` with one concern, a port if it keeps state, and a document under `docs/`. It imports no other package of Tinderbox. Add it to `PIECES` in `tests/test_pieces.py`.

**A route.** In `tinderbox.rest`, with one of the dependencies `Seen`, `Admin` or `Caller`, so that it is behind a token. The route hands over what was sent and returns what came back. What it refuses is refused in the service; add the error to `errors.STATUS` if it is a new one.

**A plugin.** A class with `needs`, `provides`, settings and `mount`, in a service, a surface, or a package of your own; named in a deployment file by an entry point of `firebox.plugins` or by `module:Class`. Everything it registers goes through its context, so that it is undone at unmount ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)). A package of Tinderbox that should be mountable gets its plugin beside it, never inside a piece.

**A scope or a rule of access.** In the service: what a read or a write takes is said in `GatedKnowledge` and `GatedAdministration`, and nowhere else.
