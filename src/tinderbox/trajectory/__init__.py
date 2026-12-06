"""Per-turn agent trajectory storage persisted alongside the durable log.

    store = SqliteTrajectories.create("trajectories.sqlite")
    turn = TurnName("sha256:8ad5…", "support", {"returnId": "R-1"})
    store.add(turn, {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"})
    store.finish(turn, {"cause": 1, "attempt": 1, "offset": 2, "message": "Approve"})
    store.runs(turn)    # [Run(run=1, ..., events=[RUN_STARTED, TOOL_CALL_START, RUN_FINISHED])]
    store.read(1, 100)  # events across all turns from sequence number 1 onward

Core concepts:
    - **Turn** (`TurnName`): identified by protocol hash, role name, and
      enactment entry keys.
    - **Run** (`Run`): one dispatch attempt of a turn; retrying a failed turn
      creates a subsequent run.
    - **Event** (`StoredEvent`): a JSON-serialized AG-UI event. The store synthesizes
      run-lifecycle events (`RUN_STARTED`, `RUN_FINISHED`, `RUN_ERROR`) and
      persists all other events verbatim.

No component makes protocol decisions from this store (decision 0002); it
behaves like an application log rather than the host log. Runs can be pruned,
and the backing file can be deleted while the deployment is stopped.

This package sits at the component layer, importing only the standard library and
AG-UI event models. `Trajectories` is the storage port and `SqliteTrajectories`
is its SQLite implementation. See `docs/trajectory.md` for storage rules.
"""

from tinderbox.trajectory.port import CUT, Run, StoredEvent, Trajectories, TurnName
from tinderbox.trajectory.sqlite import InvalidTrajectoryStoreError, SqliteTrajectories

__all__ = ["CUT", "InvalidTrajectoryStoreError", "Run", "SqliteTrajectories", "StoredEvent", "Trajectories", "TurnName"]
