"""The host: the records of the roles that it takes, kept in a log.

flint-lang's engine is pure: it is handed a record and gives an answer.  A
host is what keeps the records.  Each message that the engine accepts is an
entry in the host's log, and a record is the entries of its role and its
enactment, taken in again.  A host that stops and starts has the same
records.

    host = Host(log, [(protocol, "customer"), (protocol, "support")])

    opening = host.openings(hash, "customer")[0]             # what begins an enactment
    host.submit("customer", Engine.fill(opening, {...}))     # the engine decides
    host.enabled(hash, "support")                            # templates, one list for each enactment
    host.receive(sent)                                       # a message from another host
    host.records(hash, "support")                            # one record for each enactment

``hop`` and ``run`` ask fillers that are functions, in turn.

What each function gives and refuses, the form of an entry, and what a host
rests on, are in ``docs/host.md``.

This piece imports flint-lang and the standard library.  It does not import
the log piece: it takes any log that has ``append`` and ``read``.
"""

from tinderbox.host.drive import Filler, Registration, hop, run
from tinderbox.host.entries import FORM, RECEIVED, SENT, Entry, LogDoesNotFit
from tinderbox.host.host import Host, Kept, Log, NotAlone, Received, Submitted, Undelivered

__all__ = [
    "FORM", "RECEIVED", "SENT",
    "Entry", "Filler", "Host", "Kept", "Log", "LogDoesNotFit", "NotAlone", "Received", "Registration", "Submitted", "Undelivered",
    "hop", "run",
]
