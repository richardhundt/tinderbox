# 0001: The dispatcher does not wait for the knowledge base

- **Status:** accepted
- **Date:** 2026-12-03

## Context

Two independent consumers tail the host log without knowing about each other. `Dispatcher` invokes a role's actor whenever a log entry updates that role's record and leaves a message enabled ([host.md](../../host.md), "Dispatch by the log"). The bridge (designed on this date, later built in `tinderbox.bridge`) projects facts from sent messages into the knowledge base with at-least-once delivery and persists its log offset alongside those facts.

Because the two consumers advance independently, an agent can be dispatched before the bridge has written the facts from the log entry that triggered its turn. This record makes the resulting consistency model explicit and documents a synchronization mechanism deliberately left out of the initial implementation so it can be added later if needed.

## Decision

**The dispatcher does not wait for the knowledge base.** Everything an agent must rely on for protocol correctness is already present in its role record carried by the `Turn` ([actors.md](../../actors.md), "The turn"; primitives `actors` and `dispatch` in [primitives.yaml](../architecture/primitives.yaml)).

The consistency model:

| Component | Guarantee |
|---|---|
| Host log | Source of truth; defines a single total order of entries for a host. |
| Role record in `Turn` | **Complete.** Contains every message the role sent or received up to the moment the turn is constructed. Enabled messages depend exclusively on this record. |
| Knowledge base (bridge projection) | **Eventually consistent with the log.** Facts are written after their source entry, at least once. Only bound message values are projected, and bindings are immutable, so application order does not alter the final state. |
| Agent knowledge-base reads during a turn | **As of an arbitrary offset**—before, at, or after the triggering entry. Recent entries may not be projected yet. |
| Impact of a missing fact | Never affects which messages the role is legally permitted to send; it can only affect which permitted message or parameter values the agent chooses. |

## Consequences

**What stays simple.** `tinderbox.runtime` and `tinderbox.service` remain completely decoupled. Deployments without a bridge pay no cost, and a slow or halted bridge never stalls turn dispatch.

**What gets harder.** An agent that depends on a fact from another role or another enactment can miss it if that fact is only seconds old (for example, two back-to-back returns on the same order where the second should observe the first). In addition, auditing "what did this agent know when it decided" cannot be answered from the log offset alone.

**Deferred strengthening (recorded for future reference).** Before dispatching a role, the runtime could wait until the bridge has reached the triggering entry's offset. Because the bridge already persists its offset, this would require a pre-dispatch hook in the runtime and a `reached(offset)` awaitable on the bridge. Trade-offs: every dispatch would block on the projection (so a stalled bridge would halt the deployment), and entries set aside by the bridge would need to count as reached. A further extension would record the knowledge-base offset read by the agent in the outgoing message's `envelope` as an audit receipt.

**Revisit if** an agent makes incorrect choices because facts from an immediately preceding entry have not yet been projected; if an audit requirement demands reproducing exact knowledge-base snapshots seen during a turn; or if deployment actors come to rely on seconds-old projected knowledge for correctness rather than just decision quality.
