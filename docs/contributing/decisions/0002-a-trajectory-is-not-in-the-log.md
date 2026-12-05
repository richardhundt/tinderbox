# 0002: A trajectory is not in the log

- **Status:** accepted
- **Date:** 2026-12-04

*Correction, 2026-12-05:* what this document calls a filler is called an **actor** since that day. `fillers.md` is [actors.md](../../actors.md), the package `tinderbox.fillers` is `tinderbox.actors`, and the rules FILL-1 to FILL-6 are ACTOR-1 to ACTOR-6. The text below keeps the words of its time.

## Context

Kindling's page shows what happened to a task. Its builder found that one task's messages are had only by reading the whole log (its note 012), and Claude took "what happened" to be the messages of the protocol. Richard, 2026-12-04: "First, what defines a task's history? The `knap` project used the AG-UI features baked into `flint-platform` to get detailed trajectories (tool call, intermediate outputs, etc.)."

So a task's history has two parts. The **record** is what the roles said to each other: each message, and each turn that was parked or released. It is the host's log ([host.md](../../host.md)). The **trajectory** is what an agent did inside one turn before it sent its message: each request to the model, each tool call with its arguments and its result, what the model wrote on the way, each decision that the engine refused. Today it is in Pydantic AI while the turn runs, and then it is gone ([fillers.md](../../fillers.md), "The agent harness"): a first pass of eleven requests and four minutes was "with the worker" on the page.

A parked turn is an entry of the log, by Richard's word of 2026-12-02 ("Write it to the log"). A trajectory could be entries too: one stream, one order.

## Decision

**A trajectory is not in the log.** Richard, 2026-12-04, to "as entries in the log, or beside it": "Beside it, as a plugin keyed by the turn."

The log stays the record of what was said, and the primitive `log` in [primitives.yaml](../architecture/primitives.yaml) stays what every other store is made from. A trajectory is kept by a plugin of its own, in a store of its own, under the name of the turn that it belongs to: the protocol, the role, the value of each entry key, and which ask it was.

## Consequences

**What stays simple.** The log holds only what changes a record or what an operator must act on, and it stays small: a tool's result can be long, and one turn can have dozens. No consumer of the log has to pass over what it does not want. A deployment that does not name the plugin keeps nothing and pays nothing. A turn has a name already, so a trajectory is joined to its message exactly; on the platform the events had no such name, and `knap` joined them by guessing.

**What gets harder.**

- **It is a store that the log cannot build again.** Principle 1 says that every store but the log is a projection, and tripwire 5 asks whether something is kept that the log cannot build again. A trajectory is kept so. It is not a projection: it is a second thing that is written down, of another kind. What makes that bearable: nothing is decided from it. No record, no turn, no fact and no scope reads it; deleting it loses how a message came to be, and never what was said. Richard, on reading this, 2026-12-04: "I agree. This is really closer to telemetry or logging than event sourcing."
- **Two orders.** The log has one order, and the trajectories have their own. A page that shows both joins them by the turn, not by time.
- **Loss is allowed, and must not cost a turn.** A trajectory that could not be kept does not fail the turn that it is of, and does not hold it up.
- **Who reads a trajectory reads what the agent read,** through the agent's scopes: the results of its tools. That is one more question beside principle 7's three, and it has a noun of its own.

**Revisit if** something must be decided from a trajectory: a turn that is asked again from where it stopped, a tool call that must not run twice, a bill; or if an audit must hold a trajectory as firmly as the record ([0001](0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) names "what did this agent know when it decided"). Either makes it state, and state belongs in the log.
