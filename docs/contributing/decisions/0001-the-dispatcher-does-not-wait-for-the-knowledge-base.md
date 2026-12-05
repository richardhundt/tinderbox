# 0001: The dispatcher does not wait for the knowledge base

- **Status:** accepted
- **Date:** 2026-12-03

*Correction, 2026-12-05:* what this document calls a filler is called an **actor** since that day. `fillers.md` is [actors.md](../../actors.md), the package `tinderbox.fillers` is `tinderbox.actors`, and the rules FILL-1 to FILL-6 are ACTOR-1 to ACTOR-6. The text below keeps the words of its time.

## Context

Two things follow the host's log, and neither knows the other. The dispatcher asks a role when an entry changes that role's record ([host.md](../../host.md), "Dispatch by the log"). The bridge, which was shaped on this day and is not built yet, writes the facts of each message to the knowledge base, at least once, and keeps the offset that it has reached beside those facts.

So an agent can be asked before the facts of the entry that caused its turn are written. Claude named this when the bridge was shaped, with a remedy that it left out of the build. Richard, 2026-12-03: "I want a record of this. It's important to make the consistency model explicit and I might want to strengthen it later and not forget your suggestion."

## Decision

**The dispatcher does not wait for the knowledge base.** What an agent must be able to rely on is covered by the record of its role, which its turn carries ([fillers.md](../../fillers.md), "The turn"; the primitives `fillers` and `dispatch` in [primitives.yaml](../architecture/primitives.yaml)).

The consistency model, stated once:

| What | Is |
|---|---|
| The log | The source of truth. One order of entries for a host. |
| The record of a role, in its turn | **Complete.** It has each message that the role sent or received, up to the moment the turn is made. What a role may send depends on it and on nothing else. |
| The knowledge base, as the bridge writes it | **Eventually what the log says.** A fact is written after its entry, at least once. Only values that a message binds are written, and a value is bound once, so the order in which entries are applied does not change the result. |
| What an agent reads from the knowledge base in a turn | **As of some offset at or before the entry that caused the turn, or after it.** It may lack the facts of that entry and of the ones just before it. |
| The effect of a missing fact | It never changes what the role may send. It can change which of its messages an agent picks. |

## Consequences

**What stays simple.** The runtime and the knowledge service do not know each other. A deployment with no bridge is not affected. A slow or stopped projection delays nobody's turn.

**What gets harder.** An agent that needs a fact from another role or another enactment can miss it when that fact is seconds old: two returns of one order that arrive back to back, where the second should see the first. And "what did this agent know when it decided" cannot be answered by an offset alone.

**The strengthening that was left out,** recorded so that it is not forgotten. Before the dispatcher asks a role, it waits until the bridge has reached the offset of the entry that caused the turn. The bridge's position is already kept; the build needs a step in the runtime before an ask, and a `reached(offset)` on the bridge. Its costs: every ask then waits on the projection, so a stuck one stops the deployment, and an entry that was set aside must count as reached. A second step beyond it is the receipt: the offset that the knowledge was as of, kept in the envelope of the message that the agent then sends.

**Revisit if** an agent is seen to pick wrongly because a fact of an earlier entry was not there yet; or an audit must reproduce what an agent read; or a deployment's fillers come to depend on knowledge that is seconds old for more than a better choice.
