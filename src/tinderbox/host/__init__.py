"""Log-backed protocol host and reactive actor dispatcher.

``flint-lang``'s engine is pure: it takes a record and returns an outcome.
``Host`` persists every accepted message as a log entry and reconstructs each
role's per-enactment record from those entries, preserving state across
restarts.

Example::

    host = Host(log, [(protocol, "customer"), (protocol, "support")])

    opening = host.opening(hash, "customer")                 # turn that begins an enactment
    template = opening["templates"][0]
    host.submit("customer", Engine.fill(template, {...}))    # engine evaluates and persists
    host.turns(hash, "support")                              # enabled turns with role records
    host.receive(sent)                                       # message from another host
    host.records(hash, "support")                            # one record per enactment

``Dispatcher`` drives actors reactively from the log, invoking a role whenever
a log entry updates its record and leaves at least one message enabled::

    dispatcher = Dispatcher(host, log, [(protocol, "support", support), ...], policy=RetryPolicy(...), escalate=tell)
    async for asked in dispatcher.run(): ...                 # sequential, one turn at a time
    async for due in dispatcher.due(): ...                   # manual scheduling of due turns

``Dispatcher`` never spawns ``asyncio`` tasks itself: ``run()`` dispatches one
turn at a time, while callers of ``due()`` schedule invocations however they
choose (for example, the runtime runs one task per invocation) and report each
result via ``answered()`` (or ``ended()`` / ``failed()`` / ``dropped()``).

Failed turns are retried according to ``RetryPolicy``, or parked in the log
and escalated to the operator. Inspect parked turns with ``dispatcher.parked()``
and re-enable one with ``dispatcher.release(...)``.

Full API contracts, entry schemas, and invariants are documented in
``docs/host.md``.

Layer: piece. Imports ``flint-lang`` and the standard library only. Does not
import ``tinderbox.log``; accepts any log implementing ``append`` and ``read``.
"""

from tinderbox.host.dispatch import Actor, Asked, Dispatcher, Due, Escalate, Failed, Fault, Registration
from tinderbox.host.entries import FORM, PARKED, RECEIVED, RELEASED, SENT, TURN_FORM, Entry, LogDoesNotFit, Parked
from tinderbox.host.host import Host, Kept, Log, NotAlone, Received, Submitted, Turn, Undelivered
from tinderbox.host.retries import RetryPolicy
from tinderbox.host.sqlite import NotAState, SqliteState
from tinderbox.host.state import Mark, MemoryState, Row, StateDoesNotFit, StateStore

__all__ = [
    "FORM", "PARKED", "RECEIVED", "RELEASED", "SENT", "TURN_FORM",
    "Asked", "Dispatcher", "Entry", "Escalate", "Failed", "Fault", "Actor", "Host", "Kept", "Log", "LogDoesNotFit", "Mark", "MemoryState", "NotAState", "NotAlone", "Parked",
    "Received", "Registration", "RetryPolicy", "Row", "SqliteState", "StateDoesNotFit", "StateStore", "Submitted", "Turn", "Undelivered",
]
