# Tinderbox

A minimal but extensible runtime stack for hosting the protocols of [flint-lang](../flint-lang/README.md), written in Agent Interaction Language, and useful in real applications: two-phase propose-dispose, an agent loop, a person in the loop, tools, access control, decision models, and knowledge management for the agents. What it does not have is to be added as a plugin. [docs/contributing/project-intent.md](docs/contributing/project-intent.md) has the intent in Richard's words, and what of it is built.

**Status, 2026-12-03:** the log and the host are built, with dispatch by the log; of the actors a person's form, the agent harness and the decision actor, both on Pydantic AI; the knowledge server: the knowledge base, the gate, identity, the service that combines them and its HTTP surface; tools with which an agent reads the knowledge base as its role may; the runtime, which puts the log, the host and the actors together, and which a person or another program takes part in over HTTP, as the role of its token; and the kernel, which mounts all of it as plugins from a YAML file. The bridge writes the facts of each message from the host's log to the knowledge base. Start with [docs/founding.md](docs/founding.md).

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang      # the engine, from its checkout
_venv/bin/pip install -e '.[test]'
_venv/bin/pip install -e ../firebox --no-deps   # the kernel, from its checkout, while it is ahead of PyPI
_venv/bin/python -m pytest
_venv/bin/python examples/returns-desk/desk.py desk.sqlite --returns 3

# the knowledge server
_venv/bin/python -m tinderbox.service create kb --ontology ontology.json
_venv/bin/python -m tinderbox.service grant kb owner '*:*'
_venv/bin/python -m tinderbox.service add kb owner            # prints the key, this once
_venv/bin/python -m tinderbox.service bind kb owner owner
_venv/bin/python -m tinderbox.rest kb --port 8765             # http://127.0.0.1:8765/docs

# the same as plugins, with one of the deployment's own (examples/knowledge-server)
_venv/bin/python -m firebox plan tinderbox.yml
_venv/bin/python -m firebox run tinderbox.yml --strict

# a protocol with its agents as plugins (examples/returns-desk, from that directory)
python deployment.py kb --returns 4                              # the shop's knowledge base, once
python -m firebox run tinderbox.yml --strict --patch local.yml   # local.yml: the endpoint of the model

# the same with a person at support, over HTTP (examples/returns-desk/person.yml says how)
python -m firebox run tinderbox.yml --strict --patch person.yml  # then http://127.0.0.1:8765/docs
```

## What it is to be

| Piece | What |
|---|---|
| Log | A durable list of entries: append, read from an offset, subscribe. SQLite first; Kafka second. |
| Host | Keeps the record of each role that it runs, as the log folded through flint-lang's engine: a row in a state store beside the log, read by its key, so a start reads from the log only what it has got since. Its dispatcher asks a role's actor when an entry changes the role's record. |
| Actors | A function, a person at a form, a language model in the agent harness, or a decision model, both on Pydantic AI: a turn in, one transaction or nothing out. |
| Knowledge base | Given an ontology, reads and writes entities and their relationships: three tables whatever the ontology says, lists in PostgREST's syntax, a search by trigrams. It keeps its ontology. A store port, with SQLite first, in a file of its own. |
| Gate | The scopes of each role of a protocol, `noun:verb`, in a store of its own. It knows no principal and no entity. |
| Identity | Who is asking, in which role: principals with a key, kept as its Argon2 hash, and tokens as JWTs. A store of its own. |
| Kernel | Plugins, the services that they need and provide, and a deployment as a YAML list of entries with patches over it. What a plugin registered is undone when it is unmounted, and its task has ended by then. |
| Bridge | Follows the host's log and writes the facts of each message to the knowledge base, through the gate: which facts, the deployment says. Its place is a mark in the knowledge store, written with the facts. |

The pieces share data forms and import nothing of each other. Each runs alone.

Over the pieces, two more kinds of package, and nothing imports upward:

| Kind | Package | What |
|---|---|---|
| Service | `tinderbox.service` | The knowledge base, the gate and identity together: what a read and a write take of a role's scopes, and who administers. It keeps no store and knows no HTTP. |
| Surface | `tinderbox.rest` | Both services over HTTP, on FastAPI: OAuth2's password form to sign in, a bearer token on every other route, Pydantic models in and out. The knowledge base as a role may read and write it; the runtime as a role acts in it, and as an operator releases a parked turn. It decides nothing. |
| Service | `tinderbox.runtime` | The log, the host and the actors together: the protocols of a deployment, running. An actor for each role, the dispatcher that asks them, and the tools that are offered to roles. It keeps no store and knows no HTTP. |
| Surface | `tinderbox.tools` | The knowledge service as tools of the agent harness: five tools that read, each answered through the scopes of the role whose turn it is. As a plugin they are offered to roles of the runtime. |
| Surface | `tinderbox.mcp` | The tools of an MCP server, offered to roles: tools that act outside the knowledge base, on a workspace's files for one. Each call tells the server which turn makes it. An optional extra: `pip install 'tinderbox[mcp]'`. |
| Surface | `tinderbox.limits` | A limit on how many actors work at the same time, for one role and for all roles together: the plugin `ask-limits`. The runtime runs each ask as a task of its own and has no limit; this plugin holds an ask until a slot is free. |
| Surface | `tinderbox.bridge` | The log's messages as facts in the knowledge base: for each message that was sent, the entities and links that the deployment names. At least once, with its place beside the facts; an entry that cannot be applied is set aside and tried again. |

## What it is not

- **Not the platform.** No second plane, no shared database, no control plane. The founding note has the list of what is left out.
- **Not flint-lang.** The language, the engine and the verifier are there. This project uses the engine as a library.

## Layout

| Path | What |
|---|---|
| `docs/contributing/` | for whoever changes the code: where to start, the architecture, the engineering principles, the code style |
| `docs/contributing/decisions/` | the decision records, their template, and when to write one |
| `docs/founding.md` | what was said and decided, what is proposed, what is open, and the order of work |
| `docs/log.md` | the log: its port, its rules, and what "durable" rests on |
| `src/tinderbox/log/` | the log: the port, a log in a SQLite file, and the same from a shell |
| `tests/log/` | the rules of every log as tests, and the tests of the SQLite log and of the shell |
| `docs/host.md` | the host: its functions, the form of an entry, the state store and what a start reads, its rules, the choices and the limits |
| `src/tinderbox/host/` | the host: the records of the roles that it takes, kept in a log, with the state store beside it, in memory and in a SQLite file |
| `tests/host/` | the rules of the host and of every state store as tests, each rule of the host on both stores, a run that is killed at each of its points, and the test that kills a process and starts another |
| `docs/actors.md` | the turn that an actor is handed, a person's form, the agent harness, the decision actor, and their prompts |
| `src/tinderbox/actors/` | a turn as an HTML form and what a person posts as a transaction; the agent harness for a language model, the actor for a decision model, and the templates of their prompts |
| `tests/actors/` | the rules of the form and of the harness as tests, and the example with a person, over HTTP |
| `examples/returns-desk/` | the returns desk on one host with a log in a file (`desk.py`), with a person at a web page (`counter.py`), with a language model at support (`agent_desk.py`), which with `--knowledge` reads the shop's knowledge base, and the same as a deployment file (`tinderbox.yml`, with `deployment.py` for what is the deployment's own, and `person.yml`, a patch that puts a person at support over HTTP); the charter and the document are flint-lang's |
| `docs/runtime.md` | the runtime: the service, when each thing happens, stopping, the plugins, the operator's commands, the rules, what differs from the shape that was shown, the choices and the limits |
| `src/tinderbox/runtime/` | the runtime, the tools offered to roles, the plugins for the log, the runtime and the actors, and the operator's commands |
| `tests/runtime/` | the rules of the runtime and of its plugins as tests, under the kernel |
| `docs/knowledge.md` | the knowledge base: its scope, its model, the ontology, the rules, the choices and the limits |
| `src/tinderbox/knowledge/` | the ontology, the knowledge base, the store port and the SQLite store, and the query parser |
| `tests/knowledge/` | the rules of the knowledge base and of every store as tests |
| `docs/gate.md` | the gate: scopes, the roles of protocols and their grants, the rules, the choices and the limits |
| `src/tinderbox/gate/` | scopes, the gate, the grant store port and the SQLite grant store |
| `tests/gate/` | the rules of the gate and of every grant store as tests |
| `docs/identity.md` | identity: principals, keys, roles and tokens, the rules, the choices and the limits |
| `src/tinderbox/identity/` | identity on PyJWT and pwdlib, the principal store port and the SQLite principal store, and an identity in a directory of its own with its commands |
| `tests/identity/` | the rules of identity and of every principal store as tests |
| `docs/bridge.md` | the bridge: which facts a message makes, what it does with the log, the mark, what is set aside, the consistency model, the rules, the choices and the limits |
| `src/tinderbox/bridge/` | the facts of a message, the bridge, and its plugin |
| `tests/bridge/` | the rules of the bridge as tests, alone and under the kernel |
| `docs/trajectory.md` | trajectories: what an agent did inside a turn, kept beside the log as events of AG-UI; the plugins, the routes, the rules, the choices and the limits |
| `src/tinderbox/trajectory/` | the port and the SQLite store of trajectories |
| `tests/trajectory/` | the rules of the store as tests; the recorder's are in `tests/runtime/test_recorder.py`, the routes' in `tests/rest/test_trajectories.py` |
| `docs/contributing/decisions/` | the decision records: one so far, on what an agent can rely on of the knowledge base |
| `docs/tools.md` | the knowledge tools of an agent: what each gives, whose scopes answer, what the model is told, the rules, the choices and the limits |
| `src/tinderbox/tools/` | the knowledge service as a toolset of Pydantic AI, and the plugin that offers it to roles |
| `tests/tools/` | the rules of the tools as tests, alone and in the agent harness, and the example deployment of the returns desk |
| `docs/mcp.md` | the plugin `mcp`: what it is for, what a call tells the server, the rules, the choices and the limits |
| `src/tinderbox/mcp/` | the plugin that offers an MCP server's tools to roles |
| `tests/mcp/` | its rules as tests, against a real server that the plugin starts |
| `docs/limits.md` | the plugin `ask-limits`: its settings, how it holds an ask, how an application writes a limit of its own, the rules and the choices |
| `src/tinderbox/limits/` | the listener that holds an ask until a slot is free, and its plugin |
| `tests/limits/` | its rules as tests, on a runtime and in a deployment under the kernel |
| `docs/dispatch-concurrency.md` | the shape of asks at the same time, with Richard's words on it, and what was built differently |
| [firebox](https://github.com/richardhundt/firebox) | the kernel, a package of its own on PyPI (`firebox`): plugins, services, groups, events, changes to a running deployment, a supervisor for failed plugins, the YAML deployment file, and the commands `plan` and `run`. Tinderbox depends on it and it knows nothing of Tinderbox. Its reference is [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md); its rules and tests are in its own repository. |
| `docs/plugins.md` | Tinderbox's plugins on firebox: each by name, the plugins of the knowledge server with their rules, Tinderbox's events, and the choices and limits that are Tinderbox's |
| `examples/knowledge-server/` | a knowledge server as a deployment file with a patch, and a plugin of its own that adds a route |
| `docs/server.md` | the knowledge server: the layers, the service, what a read and a write take, the administration, the routes, the rules, the choices and the limits |
| `src/tinderbox/service/` | the service: `GatedKnowledge`, the administration, a deployment in a directory, and the operator's commands |
| `src/tinderbox/rest/` | the HTTP surface: the dependencies, the routes over the knowledge service and over the runtime, the errors, the app, its plugins, and the command that serves |
| `tests/service/`, `tests/rest/` | the rules of the service and of the surface as tests, through FastAPI's test client |
| `examples/triage/` | tickets sorted by a decision model: a charter whose role such a model can act as, and its ontology |
| `tests/test_pieces.py` | three kinds of package, and nothing imports upward |
| `PRINCIPLES.md` | the rules of this project, proposed |
| `CLAUDE.md` | guidance for Claude Code in this repository |

## Licence

Not chosen yet.
