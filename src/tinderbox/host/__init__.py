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

A ``Dispatcher`` asks the fillers as the log says: a role is asked when an
entry changes its record and it has a message enabled.

    dispatcher = Dispatcher(host, log, [(protocol, "support", support), ...])
    for asked in dispatcher.run(): ...                       # to the end of the log

What each function gives and refuses, the form of an entry, and what a host
rests on, are in ``docs/host.md``.

This piece imports flint-lang and the standard library.  It does not import
the log piece: it takes any log that has ``append`` and ``read``.
"""

from tinderbox.host.dispatch import Asked, Dispatcher, Filler, Registration
from tinderbox.host.entries import FORM, RECEIVED, SENT, Entry, LogDoesNotFit
from tinderbox.host.host import Host, Kept, Log, NotAlone, Received, Submitted, Turn, Undelivered

__all__ = [
    "FORM", "RECEIVED", "SENT",
    "Asked", "Dispatcher", "Entry", "Filler", "Host", "Kept", "Log", "LogDoesNotFit", "NotAlone", "Received", "Registration", "Submitted", "Turn", "Undelivered",
]
