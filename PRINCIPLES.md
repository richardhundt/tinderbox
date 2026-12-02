# Principles

**Status: proposed by Claude on 2026-12-02. Richard has not accepted them.** They are drawn from the conversation that the founding note records. Until he accepts them, a principle is a proposal, and a tripwire is a reason to ask.

Read this before any design discussion and before changing behaviour.

1. **One synchronous write.** A component that keeps state has one log, and the append to it is its only synchronous write. Every other store is a projection: it can be deleted and built again from the log.
2. **Pieces couple through data, not imports.** The forms are few and written down: flint-lang's protocol document, record, transaction, outcome, message template and sent message; and this project's entry, envelope, fact and receipt. No piece imports another piece. Each may import flint-lang.
   **Three kinds of package** (Richard, 2026-12-02: "loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before"; "Again, two layers. Separate concerns."). A **piece** has one concern and a store of its own, and imports no other package of Tinderbox. A **service** combines pieces: it imports them, keeps no store, and knows no HTTP. A **surface** carries a service to its callers: it imports services and pieces, and decides nothing. Nothing imports upward. `tests/test_pieces.py` holds each row.
3. **Each piece runs alone.** A piece is run and tested with files or JSON in and out, and with none of the other pieces.
4. **The engine is flint-lang's.** It is used as a library. It is not copied and not changed from here. What this project needs of it is asked for there.
5. **A filler proposes, the engine decides.** A role filler is handed a turn, the templates of its role and its role's record (Richard, 2026-12-02), and returns one transaction or nothing. What happens in the world happens after the entry is in the log, in a consumer of the log.
6. **The knowledge base never changes what a role may send.** Only the record does.
7. **One gate.** Each read and each write of the knowledge base goes through it. Who may submit as a role is the host's question, and what a role knows is the protocol's. The three are not mixed.
8. **Time is the offset in the log.** A read of the knowledge base returns a receipt, and the host keeps it beside the transaction. "As of an offset" is answered by applying the log again.
9. **No tenants.** A deployment is one directory, with a file for each store; whoever wants two runs two (Richard, 2026-12-02: "multi-tenancy is not a requirement for Tinderbox"). No row has a tenant column, and no query a tenant filter.
10. **Lite.** One implementation, in Python. SQLite. Prefer leaving out to adding. Nothing comes over from the platform because the platform had it.
    **Familiar tools** (Richard, 2026-12-02; this replaces "the standard library where it does the work", which was Claude's and which he did not want): a well-known library comes before a thing of our own. Pydantic AI, Pydantic and FastAPI are named. Classes that a deployment can subclass, not nested functions. Every text that a model is shown can be replaced without editing a source. Coroutines first.
11. **A check across pieces is a finding.** It is a function that returns data, and a deployment can require it. It is not a refusal that welds two pieces.
12. **Fail loud.** No mocks. No GPL code or dependency.

## Tripwires

Ask these before a design change. A "yes" means stop and talk first.

1. Does it add a second synchronous write, or need two stores to commit together?
2. Does it make one piece import another package of Tinderbox, give a service or a surface a store of its own, or put a refusal in a surface?
3. Does it let anything but the record change what a role may send?
4. Does it need an order between two agents, or one place that holds a whole enactment? flint-lang has neither.
5. Does it keep something in a projection that the log cannot build again?
6. Does it add a tenant column or a tenant filter?
7. Does it need a change in flint-lang?
8. Does it bring over a part of the platform that nobody asked for?
