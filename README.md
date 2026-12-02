# Tinderbox

A small system that runs the protocols of [flint-lang](../flint-lang/README.md): a host with a durable log, role fillers, and a knowledge base behind one gate.

**Status, 2026-12-02:** the log and the host are built, with dispatch by the log; of the fillers a person's form, the agent harness and the decision filler, both on Pydantic AI; the knowledge base; and the gate in front of it. The bridge is not, and nothing says yet who a caller is. Start with [docs/founding.md](docs/founding.md).

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang      # the engine, from its checkout
_venv/bin/pip install -e '.[test]'
_venv/bin/python -m pytest
_venv/bin/python examples/returns-desk/desk.py desk.sqlite --returns 3
```

## What it is to be

| Piece | What |
|---|---|
| Log | A durable list of entries: append, read from an offset, subscribe. SQLite first; Kafka second. |
| Host | Keeps the record of each agent that it runs, as the log folded through flint-lang's engine. Its dispatcher asks a role's filler when an entry changes the role's record. |
| Role fillers | A function, a person at a form, a language model in the agent harness, or a decision model, both on Pydantic AI: a turn in, one transaction or nothing out. |
| Knowledge base | Given an ontology, reads and writes entities and their relationships: three tables whatever the ontology says, lists in PostgREST's syntax, a search by trigrams, and the same over HTTP. A store port, with SQLite first, in a file of its own. |
| Gate | In front of the knowledge base, with the same methods: the scopes of each role of a protocol, `noun:verb`, in a store of its own. It knows no principal. |
| Bridge | Writes the facts of accepted messages to the knowledge base. |

The pieces share data forms and import nothing of each other. Each runs alone.

## What it is not

- **Not the platform.** No second plane, no shared database, no control plane. The founding note has the list of what is left out.
- **Not flint-lang.** The language, the engine and the verifier are there. This project uses the engine as a library.

## Layout

| Path | What |
|---|---|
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
| `examples/returns-desk/` | the returns desk on one host with a log in a file (`desk.py`), with a person at a web page (`counter.py`), and with a language model at support (`agent_desk.py`); the charter and the document are flint-lang's |
| `docs/knowledge.md` | the knowledge base: its scope, its model, the ontology, the rules, the choices and the limits |
| `src/tinderbox/knowledge/` | the ontology, the knowledge base, the store port and the SQLite store, the query parser, and the HTTP surface |
| `tests/knowledge/` | the rules of the knowledge base and of every store as tests, and the HTTP surface through FastAPI's test client |
| `docs/gate.md` | the gate: scopes, the roles of protocols and their grants, the view in front of a knowledge base, the rules, the choices and the limits |
| `src/tinderbox/gate/` | scopes, the gate, the grant store port and the SQLite grant store, and the gated view |
| `tests/gate/` | the rules of the gate and of every grant store as tests, and the view in front of a real knowledge base, also over HTTP |
| `examples/triage/` | tickets sorted by a decision model: a charter that such a model can fill, and its ontology |
| `tests/test_pieces.py` | no piece imports another |
| `PRINCIPLES.md` | the rules of this project, proposed |
| `CLAUDE.md` | guidance for Claude Code in this repository |

## Licence

Not chosen yet.
