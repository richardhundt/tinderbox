"""The host: the records of the roles that it takes, kept in a log.

flint-lang's engine is pure: it is handed a record and gives an answer.  A
host is what keeps the records.  Each message that the engine accepts is an
entry in the host's log, and a record is the entries of its role and its
enactment, taken in again.  A host that stops and starts has the same
records.

    host = Host(log, [(protocol, "customer"), (protocol, "support")])

    opening = host.opening(hash, "customer")                 # the turn that begins an enactment
    template = opening["templates"][0]
    host.submit("customer", Engine.fill(template, {...}))    # the engine decides
    host.turns(hash, "support")                              # a turn for each enactment: templates, and the role's record
    host.receive(sent)                                       # a message from another host
    host.records(hash, "support")                            # one record for each enactment

A ``Dispatcher`` asks the actors as the log says: a role is asked when an
entry changes its record and it has a message enabled.

    dispatcher = Dispatcher(host, log, [(protocol, "support", support), ...], policy=RetryPolicy(...), escalate=tell)
    async for asked in dispatcher.run(): ...                 # to the end of the log, one ask at a time
    async for due in dispatcher.due(): ...                   # or each turn that is due, for a caller that asks by itself

The dispatcher makes no task.  ``run`` asks one turn at a time; a caller of
``due`` runs the asks as it likes and calls ``answered`` for each, as the
runtime does with a task for each ask.

A turn that failed is asked again under the policy, or parked, and then
the operator is told: ``dispatcher.parked()``, ``dispatcher.release(...)``.

What each function gives and refuses, the form of an entry, and what a host
rests on, are in ``docs/host.md``.

This piece imports flint-lang and the standard library.  It does not import
the log piece: it takes any log that has ``append`` and ``read``.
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
