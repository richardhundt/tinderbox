"""Log-backed protocol host and reactive actor dispatcher.

``charter``'s engine is pure: it takes a record and returns an outcome.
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
    async for result in dispatcher.run(): ...                # sequential, one turn at a time
    async for pending in dispatcher.pending(): ...           # manual scheduling of pending turns

``Dispatcher`` never spawns ``asyncio`` tasks itself: ``run()`` dispatches one
turn at a time, while callers of ``pending()`` schedule invocations however they
choose (for example, the runtime runs one task per invocation) and report each
result via ``execute()`` (or ``complete()`` / ``fail()`` / ``abort()``).

Failed turns are retried according to ``RetryPolicy``, or parked in the log
and escalated to the operator. Inspect parked turns with ``dispatcher.parked()``
and re-enable one with ``dispatcher.release(...)``.

Full API contracts, entry schemas, and invariants are documented in
``docs/host.md``.

Layer: component. Imports ``charter`` and the standard library only. Does not
import ``tinderbox.log``; accepts any log implementing ``append`` and ``read``.
"""

from tinderbox.host.dispatch import (
    Actor,
    Dispatcher,
    DispatchFailure,
    DispatchResult,
    Escalate,
    Fault,
    FollowableLog,
    PendingDispatch,
    Registration,
    TurnKey,
)
from tinderbox.host.entries import DEFINED, FORM, PARKED, PROTOCOL_FORM, RECEIVED, RELEASED, SENT, TURN_FORM, HostEntry, InvalidLogEntryError, Parked
from tinderbox.host.host import (
    ConcurrentWriterError,
    Host,
    Log,
    LogEntry,
    ReceiveResult,
    SubmitResult,
    Turn,
    UndeliveredMessage,
    record_values,
    template_values,
    turn_values,
)
from tinderbox.host.retries import PermanentError, RetryPolicy, TransientError
from tinderbox.host.sqlite import InvalidStateFileError, SqliteState
from tinderbox.host.state import Mark, MemoryState, Row, StateMismatchError, StateStore

__all__ = [
    "DEFINED", "FORM", "PARKED", "PROTOCOL_FORM", "RECEIVED", "RELEASED", "SENT", "TURN_FORM",
    "Actor", "ConcurrentWriterError", "DispatchFailure", "DispatchResult", "Dispatcher", "Escalate", "Fault",
    "FollowableLog", "Host", "HostEntry", "InvalidLogEntryError", "InvalidStateFileError", "Log", "LogEntry",
    "Mark", "MemoryState", "Parked", "PendingDispatch", "PermanentError", "ReceiveResult", "Registration", "RetryPolicy", "Row",
    "SqliteState", "StateMismatchError", "StateStore", "SubmitResult", "TransientError", "Turn", "TurnKey", "UndeliveredMessage",
    "record_values", "template_values", "turn_values",
]
