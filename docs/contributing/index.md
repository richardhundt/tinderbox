# Contributing to Tinderbox

What to read, how to set up your environment, and what every change must include.

## Reading order

| Document | Contents |
|---|---|
| [../../README.md](../../README.md) | Overview of Tinderbox, installation, and repository layout. |
| [project-intent.md](project-intent.md) | Project goals: what belongs in the core, what belongs in an extension, and how to classify proposals. |
| [architecture.md](architecture.md) | Package tiers, import rules, state ownership, and the two primary request/turn flows. |
| [architecture/primitives.yaml](architecture/primitives.yaml) | System primitives map: core building blocks, code roots, and governing decision records. |
| [engineering-principles.md](engineering-principles.md) | Engineering principles and rationale. |
| [code-style.md](code-style.md) | Conventions for classes, stores, errors, plugins, routes, CLI commands, and tests. |
| [decisions/](decisions/index.md) | Architecture Decision Records (ADRs) and when to write one. |
| [../../PRINCIPLES.md](../../PRINCIPLES.md) | System-level invariants and tripwire questions. |
| [../founding.md](../founding.md) | Early design discussions and dated decisions. |

Each package has its own specification under `docs/` covering its rules, design choices, and known limits: [log](../log.md), [host](../host.md), [actors](../actors.md), [knowledge](../knowledge.md), [gate](../gate.md), [identity](../identity.md), [server](../server.md), [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), [plugins](../plugins.md), [tools](../tools.md), [runtime](../runtime.md), [bridge](../bridge.md), [trajectory](../trajectory.md), [mcp](../mcp.md), [limits](../limits.md).

## Setup

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang          # protocol engine, from its local checkout
_venv/bin/pip install -e '.[test]'
_venv/bin/pip install -e ../firebox --no-deps   # plugin kernel, from its local checkout while ahead of PyPI
```

`flint-lang` is consumed as a library from its checkout; do not modify it from a Tinderbox session.

**Using unreleased `firebox`.** `pyproject.toml` pins the latest `firebox` release that Tinderbox targets. While the local `firebox` checkout is ahead of PyPI, install it in editable mode with the last line above. Releases of `firebox` are batched rather than cut for individual Tinderbox changes. Two rules keep the dependency traceable:

- Any Tinderbox commit that depends on unreleased `firebox` changes must name the tested `firebox` commit in its commit message (for example: `Tested on firebox 9f07f92.`).
- The commit following a `firebox` release bumps the minimum version in `pyproject.toml`, and local environments switch back to the published package: `_venv/bin/pip uninstall -y firebox && _venv/bin/pip install 'firebox>=X.Y'`.

## Development loop

```bash
PYDANTIC_AI_NO_BANNER=1 _venv/bin/python -m pytest -q          # full test suite (~15 seconds)
PYDANTIC_AI_NO_BANNER=1 _venv/bin/python -m pytest -q tests/gate
pyright --pythonpath _venv/bin/python src tests examples       # must report zero errors
```

- **No test calls a model endpoint or touches the network.** Manual runs against live model endpoints are documented in the relevant package doc.
- **No test prints a key or token,** or includes one in a failed assertion message.

## Before making a change

1. **Check scope and placement.** [project-intent.md](project-intent.md) defines what belongs in the core versus an extension. Reuse an existing primitive if one already covers the need.
2. **Classify primitive impact.** Using the labels in [primitives.yaml](architecture/primitives.yaml), determine whether the change *composes* existing primitives without altering them, *extends* a primitive's behavior, shape, or contract, or *adds* a new primitive.
3. **Identify the package tier.** Every package is a component, a service, or a surface ([architecture.md](architecture.md)), which determines what it may import.
4. **Check the tripwires.** Review the tripwire questions at the end of [PRINCIPLES.md](../../PRINCIPLES.md). If any answer is "yes", resolve the architectural question with maintainers before implementing.
5. **Separate decisions from implementation.** Resolve open design questions explicitly rather than deciding them implicitly in code. Record architectural rejections as ADRs in [decisions/](decisions/index.md).

## Change checklist

| Change type | Required alongside the code |
|---|---|
| Package behavior | A numbered rule in the package's doc and a test containing that rule number in its name. Modified rules keep their numbers; removed rules are deleted from both doc and tests. |
| Storage port | A contract test in the port's rules module (`log_rules.py`, `store_rules.py`, `grant_rules.py`, `principal_rules.py`, `state_rules.py`) so every backend is verified against it. |
| Store schema | Bump `FORM` in the store. Do not add migration or backward-compatibility branches: rebuild the store from scratch. |
| Package imports | Update the corresponding allowlist entry in `tests/test_components.py` intentionally. |
| New or reshaped primitive | Update [architecture/primitives.yaml](architecture/primitives.yaml) in the same change. Routine feature work does not edit this file. |
| Dependencies | Add the dependency to `pyproject.toml`, verify it is not GPL-licensed, and record the license in the change notes. |
| Open design choice | Record the rationale and trade-offs in the package's doc. |
| Unimplemented scope | Add an entry to "Known limits" in the package's doc. |

Verify test coverage by mutation-checking your change: revert each new behavior one line at a time and confirm that at least one test fails. A silent revert indicates an untested rule.

## Adding new components

**Another database backend.** Implement the target storage port (`Log`, `Store`, `GrantStore`, `PrincipalStore`, `StateStore`, or `Trajectories`). Add a test module that runs the port's contract rules against the new backend (following `test_sqlite_store.py`). Services compose over ports, so no service code needs to change.

**A component.** Create a package under `src/tinderbox/` with a single concern, a storage port if it persists state, and a specification under `docs/`. A component imports no other `tinderbox` package. Register it in `COMPONENTS` in `tests/test_components.py`.

**An HTTP route.** Add the route in `tinderbox.rest` using an authentication dependency from `tinderbox.rest.deps` (`ScopedKnowledge`, `Admin`, `Caller`, `RoleDep`, `OperatorDep`, or `Watcher`). Routes forward request data and return the service's result. Authorization and validation failures are raised in the service; add any new exception class to `STATUS` in `tinderbox.rest.errors`.

**A plugin.** Subclass `Plugin` with `needs`, `provides`, a `PluginConfig`, and `mount` inside a service, a surface, or an external package. Reference it in a deployment YAML file via a `firebox.plugins` entry point or `module:Class`. Register all resources through `Context` so they are torn down cleanly on unmount ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)). Never put a plugin inside a component; mountable packages define their plugins in an adjacent service or surface.

**A scope or authorization rule.** Enforce scopes in the service layer only: `GatedKnowledge` and `GatedAdministration` for the knowledge service, and `OperatorClient` for runtime operations.
