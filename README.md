# Tinderbox

A minimal but extensible runtime stack for hosting the protocols of [flint-lang](../flint-lang/README.md), written in Agent Interaction Language, and useful in real applications: two-phase propose-dispose, an agent loop, a person in the loop, tools, access control, decision models, and knowledge management for the agents. What it does not have is to be added as a plugin. [docs/contributing/project-intent.md](docs/contributing/project-intent.md) has the intent in Richard's words, and what of it is built.

**Status, 2026-12-02:** the log and the host are built, with dispatch by the log; of the fillers a person's form, the agent harness and the decision filler, both on Pydantic AI; and the knowledge server: the knowledge base, the gate, identity, the service that combines them and its HTTP surface; the kernel, which mounts plugins from a YAML file, for the knowledge server so far; and tools with which an agent reads the knowledge base as its role may. The bridge from the host's log is not built. Start with [docs/founding.md](docs/founding.md).

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang      # the engine, from its checkout
_venv/bin/pip install -e '.[test]'
_venv/bin/python -m pytest
_venv/bin/python examples/returns-desk/desk.py desk.sqlite --returns 3

# the knowledge server
_venv/bin/python -m tinderbox.service create kb --ontology ontology.json
_venv/bin/python -m tinderbox.service grant kb owner '*:*'
_venv/bin/python -m tinderbox.service add kb owner            # prints the key, this once
_venv/bin/python -m tinderbox.service bind kb owner owner
_venv/bin/python -m tinderbox.rest kb --port 8765             # http://127.0.0.1:8765/docs

# the same as plugins, with one of the deployment's own (examples/knowledge-server)
_venv/bin/python -m tinderbox.kernel plan tinderbox.yml
_venv/bin/python -m tinderbox.kernel run tinderbox.yml
```

## What it is to be

| Piece | What |
|---|---|
| Log | A durable list of entries: append, read from an offset, subscribe. SQLite first; Kafka second. |
| Host | Keeps the record of each agent that it runs, as the log folded through flint-lang's engine. Its dispatcher asks a role's filler when an entry changes the role's record. |
| Role fillers | A function, a person at a form, a language model in the agent harness, or a decision model, both on Pydantic AI: a turn in, one transaction or nothing out. |
| Knowledge base | Given an ontology, reads and writes entities and their relationships: three tables whatever the ontology says, lists in PostgREST's syntax, a search by trigrams. It keeps its ontology. A store port, with SQLite first, in a file of its own. |
| Gate | The scopes of each role of a protocol, `noun:verb`, in a store of its own. It knows no principal and no entity. |
| Identity | Who is asking, in which role: principals with a key, kept as its Argon2 hash, and tokens as JWTs. A store of its own. |
| Kernel | Plugins, the services that they need and provide, and a deployment as a YAML list of entries with patches over it. What a plugin registered is undone when it is unmounted. |
| Bridge | Writes the facts of accepted messages to the knowledge base. |

The pieces share data forms and import nothing of each other. Each runs alone.

Over the pieces, two more kinds of package, and nothing imports upward:

| Kind | Package | What |
|---|---|---|
| Service | `tinderbox.service` | The knowledge base, the gate and identity together: what a read and a write take of a role's scopes, and who administers. It keeps no store and knows no HTTP. |
| Surface | `tinderbox.rest` | The service over HTTP, on FastAPI: OAuth2's password form to sign in, a bearer token on every other route, Pydantic models in and out. It decides nothing. |
| Surface | `tinderbox.tools` | The service as tools of the agent harness: five tools that read, each answered through the scopes of the role whose turn it is. |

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
| `docs/host.md` | the host: its functions, the form of an entry, its rules, the choices and the limits |
| `src/tinderbox/host/` | the host: the records of the roles that it takes, kept in a log |
| `tests/host/` | the rules of the host as tests, and the test that kills a process and starts another |
| `docs/fillers.md` | the turn that a filler is handed, a person's form, the agent harness, the decision filler, and their prompts |
| `src/tinderbox/fillers/` | a turn as an HTML form and what a person posts as a transaction; the agent harness for a language model, the filler for a decision model, and the templates of their prompts |
| `tests/fillers/` | the rules of the form and of the harness as tests, and the example with a person, over HTTP |
| `examples/returns-desk/` | the returns desk on one host with a log in a file (`desk.py`), with a person at a web page (`counter.py`), and with a language model at support (`agent_desk.py`), which with `--knowledge` reads the shop's knowledge base; the charter and the document are flint-lang's |
| `docs/knowledge.md` | the knowledge base: its scope, its model, the ontology, the rules, the choices and the limits |
| `src/tinderbox/knowledge/` | the ontology, the knowledge base, the store port and the SQLite store, and the query parser |
| `tests/knowledge/` | the rules of the knowledge base and of every store as tests |
| `docs/gate.md` | the gate: scopes, the roles of protocols and their grants, the rules, the choices and the limits |
| `src/tinderbox/gate/` | scopes, the gate, the grant store port and the SQLite grant store |
| `tests/gate/` | the rules of the gate and of every grant store as tests |
| `docs/identity.md` | identity: principals, keys, roles and tokens, the rules, the choices and the limits |
| `src/tinderbox/identity/` | identity on PyJWT and pwdlib, the principal store port and the SQLite principal store |
| `tests/identity/` | the rules of identity and of every principal store as tests |
| `docs/tools.md` | the knowledge tools of an agent: what each gives, whose scopes answer, what the model is told, the rules, the choices and the limits |
| `src/tinderbox/tools/` | the knowledge service as a toolset of Pydantic AI |
| `tests/tools/` | the rules of the tools as tests, alone and in the agent harness |
| `docs/kernel.md` | the kernel: plugins and their context, the deployment file and its patches, the plugins of the knowledge server, the rules, the choices and the limits |
| `src/tinderbox/kernel/` | the plugin and its context, the kernel, the YAML deployment file, and the commands `plan` and `run` |
| `tests/kernel/` | the rules of the kernel and of the deployment file as tests |
| `examples/knowledge-server/` | a knowledge server as a deployment file with a patch, and a plugin of its own that adds a route |
| `docs/server.md` | the knowledge server: the layers, the service, what a read and a write take, the administration, the routes, the rules, the choices and the limits |
| `src/tinderbox/service/` | the service: `GatedKnowledge`, the administration, a deployment in a directory, and the operator's commands |
| `src/tinderbox/rest/` | the HTTP surface: the dependencies, the routes, the errors, the app with its lifespan, and the command that serves |
| `tests/service/`, `tests/rest/` | the rules of the service and of the surface as tests, through FastAPI's test client |
| `examples/triage/` | tickets sorted by a decision model: a charter that such a model can fill, and its ontology |
| `tests/test_pieces.py` | three kinds of package, and nothing imports upward |
| `PRINCIPLES.md` | the rules of this project, proposed |
| `CLAUDE.md` | guidance for Claude Code in this repository |

## Licence

Not chosen yet.
