# 0002: A trajectory is not in the log

- **Status:** accepted
- **Date:** 2026-12-04

## Context

Displaying a task's full history in a UI requires more than protocol messages alone. Prior work (such as `knap` on `flint-platform`) used AG-UI events to surface detailed per-turn trajectories—tool calls, arguments, results, and intermediate model outputs.

A task's history therefore has two distinct layers. The **protocol record** is what roles communicated—every sent/received message plus parked and released turns—stored in the host log ([host.md](../../host.md)). The **trajectory** is what an agent did inside a single turn before sending a message: LLM requests, tool calls with arguments and results, intermediate model output, and engine-rejected attempts. Previously, those details lived transiently inside Pydantic AI during execution and were discarded once the turn finished ([actors.md](../../actors.md), "The agent harness"), leaving a four-minute, eleven-request pass opaque in the UI.

Parked turns are stored as log entries. Trajectories could similarly have been appended to the log in a single unified stream.

## Decision

**A trajectory is not in the log.** Trajectories are stored beside the log by an optional plugin, keyed by turn.

The log remains exclusively the authoritative protocol record (primitive `log` in [primitives.yaml](../architecture/primitives.yaml)). Trajectories are persisted by an optional plugin (`trajectory`) in a separate `Trajectories` store as AG-UI `StoredEvent` records keyed by `TurnName` (protocol hash, role, and enactment entry keys) with a `Run` per dispatch attempt.

## Consequences

**What stays simple.** The host log stays compact and holds only state-changing protocol events and operator-actionable parked turns, rather than bulky tool outputs that can run dozens of events per turn. Log consumers never need to filter out trajectory noise, and deployments that do not mount the `trajectory` plugin store nothing and pay no overhead. Because turns already have a canonical `TurnName`, trajectories correlate deterministically with log messages instead of relying on heuristic joins as `knap` had to do on `flint-platform`.

**What gets harder.**

- **Not rebuildable from the log.** Principle 1 states that every store other than the log is a projection, and tripwire 5 flags any durable state that cannot be rebuilt from the log. Trajectory storage is an explicit exception: it is closer to telemetry or logging than event-sourced state. Because no protocol record, turn, projected fact, or authorization scope reads from it, deleting or pruning trajectories loses only diagnostic history and never alters protocol state.
- **Two independent orderings.** The host log and trajectory store maintain separate sequence numbers; UIs displaying both correlate them by turn identity rather than timestamps.
- **Best-effort persistence.** A trajectory storage failure must never fail or block the turn it observes.
- **Access control surface.** Reading trajectories exposes tool results fetched under an agent's scopes, requiring a dedicated gate noun (`trajectory.events:read`) alongside principle 7's other access boundaries.

**Revisit if** any system behavior must be decided from a trajectory—such as resuming an interrupted turn from mid-flight, deduplicating side-effecting tool calls, or billing—or if an audit requirement demands holding trajectories to the same durability and consistency guarantees as the protocol log ([ADR 0001](0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) notes "what did this agent know when it decided"). Any of those turns a trajectory into authoritative state that belongs in the log.
