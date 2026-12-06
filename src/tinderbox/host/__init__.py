"""The host: the records of the roles that it takes, kept in a log.

flint-lang's engine is pure: it takes a record as an argument and returns
an answer.  A host keeps the records.  Each message that the engine
accepts is an entry in the host's log, and a record is rebuilt from the
entries of its role and its enactment.  A host that stops and starts has
the same records.

    host = Host(log, [(protocol, "customer"), (protocol, "support")])

    opening = host.opening(hash, "customer")                 # the turn that begins an enactment
    template = opening["templates"][0]
    host.submit("customer", Engine.fill(template, {...}))    # the engine decides
    host.turns(hash, "support")                              # a turn for each enactment: templates, and the role's record
    host.receive(sent)                                       # a message from another host
    host.records(hash, "support")                            # one record for each enactment

A ``Dispatcher`` asks the actors as the log says: it asks a role when an
entry changes the role's record and the role has a message enabled.

    dispatcher = Dispatcher(host, log, [(protocol, "support", support), ...], policy=RetryPolicy(...), escalate=tell)
    async for asked in dispatcher.run(): ...                 # to the end of the log, one ask at a time
    async for due in dispatcher.due(): ...                   # or each turn that is due, for a caller that asks by itself

The dispatcher does not start an ``asyncio`` task.  ``run`` asks one turn
at a time.  A caller of ``due`` runs the asks as it likes and calls
``answered`` for each; the runtime does so, with a task for each ask.

The dispatcher asks a turn that failed again under the policy, or it
parks the turn and then tells the operator.  The operator reads the
parked turns with ``dispatcher.parked()`` and releases one with
``dispatcher.release(...)``.

What each function returns and refuses, the form of an entry, and what a
host rests on are in ``docs/host.md``.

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
