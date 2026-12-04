"""Fillers: what a role needs when a person, a language model or a decision
model fills it.

A filler is handed a **turn**: the message templates that its role can
send now in one enactment, and the record of the role.  It gives a
transaction, or nothing.  The engine decides.

A role that a **person** fills:

    html = form(protocol, turn, action="/send")       # one form for each message
    transaction(protocol, turn, posted_fields)        # what the person posted, as a transaction

A role that a **language model** fills, the agent harness, on Pydantic AI:

    support = AgentFiller(protocol, model, tools=[...], prompts=Prompts(...))
    await support(turn)                               # a transaction, or ``NoMessage``

A role that a **decision model** fills, which can only choose:

    triage = DecisionFiller(protocol, model, "triage", ontology={...}, threshold=0.6)
    await triage(turn)                                # a transaction, or ``Undecided``

``TRANSIENT`` and ``PERMANENT`` are the errors of those fillers by kind,
for the retry policy of a dispatcher.

A role that a function fills needs nothing from here: the function is the
filler.

``docs/fillers.md`` has the form of a turn, the rules and the limits.

This piece imports flint-lang, Pydantic AI, Jinja and AG-UI's events.  It does not import
the host: a turn is data.
"""

from tinderbox.fillers.agent import AgentFiller, ClosedToolset
from tinderbox.fillers.decision import DecisionFiller
from tinderbox.fillers.form import form, transaction
from tinderbox.fillers.observing import REFUSED, AgUi, Observe
from tinderbox.fillers.model import PERMANENT, TRANSIENT, ModelFiller, NoMessage, Offer, Supply, TurnContext, Undecided, Unsure
from tinderbox.fillers.prompts import Prompts
from tinderbox.fillers.turns import Turn, checked, kind, nullable, template_of

__all__ = [
    "AgUi",
    "AgentFiller",
    "ClosedToolset",
    "DecisionFiller",
    "ModelFiller",
    "NoMessage",
    "Observe",
    "Offer",
    "PERMANENT",
    "REFUSED",
    "Prompts",
    "Supply",
    "TRANSIENT",
    "Turn",
    "TurnContext",
    "Undecided",
    "Unsure",
    "checked",
    "form",
    "kind",
    "nullable",
    "template_of",
    "transaction",
]
