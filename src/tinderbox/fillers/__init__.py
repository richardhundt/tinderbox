"""Fillers: what a role needs when a person fills it.

A filler is handed a **turn**: the message templates that its role can
send now in one enactment, and the record of the role.  It gives a
transaction, or nothing.  The engine decides.

A role that a **person** fills:

    html = form(protocol, turn, action="/send")       # one form for each message
    transaction(protocol, turn, posted_fields)        # what the person posted, as a transaction

A role that a function fills needs nothing from here: the function is the
filler.  A role that a language model fills is the agent harness, which is
not built (``docs/fillers.md``).

``docs/fillers.md`` has the form of a turn, the rules and the limits.

This piece imports flint-lang and the standard library.  It does not
import the host: a turn is data.
"""

from tinderbox.fillers.form import form, transaction
from tinderbox.fillers.turns import Turn, checked, kind, nullable, template_of

__all__ = ["Turn", "checked", "form", "kind", "nullable", "template_of", "transaction"]
