"""Trajectories: what an agent did inside a turn, kept beside the log.

    store = SqliteTrajectories.create("trajectories.sqlite")
    turn = TurnName("sha256:8ad5…", "support", {"returnId": "R-1"})
    store.add(turn, {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"})
    store.finish(turn, {"cause": 1, "attempt": 1, "offset": 2, "message": "Approve"})
    store.runs(turn)                    # [Run(run=1, ..., events=[RUN_STARTED, TOOL_CALL_START, RUN_FINISHED])]
    store.read(1, 100)                  # each event from a place on, of every turn

A **turn** is named by the hash of its protocol, its role and the value
of each entry key.  A **run** is one ask of a turn, so a turn that failed
and is asked again has a second run.  An **event** is one of AG-UI's
events, as JSON.  The store creates the three events that begin and end a
run (``RUN_STARTED``, ``RUN_FINISHED`` and ``RUN_ERROR``), and keeps every
other event as the caller passes it.

No component makes a decision from what this store keeps (decision 0002),
so the store is closer to a program's log than to the host's log.  The
store can be pruned, and its file can be deleted while the deployment is
not running.

The port is ``Trajectories``, and ``SqliteTrajectories`` is the only store
so far.  The rules are in ``docs/trajectory.md``.  This piece imports the
standard library and AG-UI's events.
"""

from tinderbox.trajectory.port import CUT, Kept, Run, Trajectories, TurnName
from tinderbox.trajectory.sqlite import NotTrajectories, SqliteTrajectories

__all__ = ["CUT", "Kept", "NotTrajectories", "Run", "SqliteTrajectories", "Trajectories", "TurnName"]
