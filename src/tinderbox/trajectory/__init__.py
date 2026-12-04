"""Trajectories: what an agent did inside a turn, kept beside the log.

    store = SqliteTrajectories.create("trajectories.sqlite")
    turn = TurnName("sha256:8ad5…", "support", {"returnId": "R-1"})
    store.add(turn, {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"})
    store.finish(turn, {"cause": 1, "attempt": 1, "offset": 2, "message": "Approve"})
    store.runs(turn)                    # [Run(run=1, ..., events=[RUN_STARTED, TOOL_CALL_START, RUN_FINISHED])]
    store.read(1, 100)                  # each event from a place on, of every turn

A **turn** is named by the hash of its protocol, its role and the value
of each entry key.  A **run** is one ask of a turn: a turn that failed
and is asked again has a second run.  An **event** is one of AG-UI's, as
JSON; the store makes the three that begin and end a run, and keeps the
others as they are handed to it.

Nothing is decided from what is kept here (decision 0002): it is nearer
to a program's log than to the log of the host.  It can be pruned, and
the file can be deleted while the deployment does not run.

The port is ``Trajectories``; ``SqliteTrajectories`` is the store there
is.  The rules are in ``docs/trajectory.md``.  This piece imports the
standard library and AG-UI's events.
"""

from tinderbox.trajectory.port import CUT, Kept, Run, Trajectories, TurnName
from tinderbox.trajectory.sqlite import NotTrajectories, SqliteTrajectories

__all__ = ["CUT", "Kept", "NotTrajectories", "Run", "SqliteTrajectories", "Trajectories", "TurnName"]
