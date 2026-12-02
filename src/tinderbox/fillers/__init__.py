"""Fillers: what a role needs when a person or a language model fills it.

A filler is handed a **turn**: the message templates that its role can
send now in one enactment, and the record of the role.  It gives a
transaction, or nothing.  The engine decides.

A role that a **person** fills:

    html = form(protocol, turn, action="/send")       # one form for each message
    transaction(protocol, turn, posted_fields)        # what the person posted, as a transaction

A role that a **language model** fills, the agent harness, on Pydantic AI:

    support = AgentFiller(protocol, model, tools=[...], prompts=Prompts(...))
    await support(turn)                               # a transaction, or ``NoMessage``

``TRANSIENT`` and ``PERMANENT`` are the errors of that filler by kind, for
the retry policy of a dispatcher.

A role that a function fills needs nothing from here: the function is the
filler.

``docs/fillers.md`` has the form of a turn, the rules and the limits.

This piece imports flint-lang, Pydantic AI and Jinja.  It does not import
the host: a turn is data.
"""

from tinderbox.fillers.agent import PERMANENT, TRANSIENT, AgentFiller, ClosedToolset, NoMessage, Offer, Supply, TurnContext
from tinderbox.fillers.form import form, transaction
from tinderbox.fillers.prompts import Prompts
from tinderbox.fillers.turns import Turn, checked, kind, nullable, template_of

__all__ = [
    "AgentFiller",
    "ClosedToolset",
    "NoMessage",
    "Offer",
    "PERMANENT",
    "Prompts",
    "Supply",
    "TRANSIENT",
    "Turn",
    "TurnContext",
    "checked",
    "form",
    "kind",
    "nullable",
    "template_of",
    "transaction",
]
