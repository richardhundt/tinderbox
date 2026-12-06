"""Actors: what a role needs when a person, a language model or a decision
model acts as it.

The dispatcher calls an actor with a **turn**: the message templates
that its role can send now in one enactment, and the record of the role.
The actor returns a transaction, or nothing, and the engine decides
whether to accept the transaction.

A role that a **person** acts as:

    html = form(protocol, turn, action="/send")       # one form for each message
    transaction(protocol, turn, posted_fields)        # what the person posted, as a transaction

A role that a **language model** acts as, the agent harness, on Pydantic AI:

    support = AgentActor(protocol, model, tools=[...], prompts=Prompts(...))
    await support(turn)                               # a transaction, or ``NoMessage``

A role that a **decision model** acts as, which can only choose:

    triage = DecisionActor(protocol, model, "triage", ontology={...}, threshold=0.6)
    await triage(turn)                                # a transaction, or ``Undecided``

``TRANSIENT`` and ``PERMANENT`` sort the errors of those actors by kind,
for a dispatcher's retry policy.

A role that a function acts as does not need anything from this package,
because the function is the actor.

``docs/actors.md`` has the form of a turn, the rules and the limits.

This piece imports flint-lang, Pydantic AI, Jinja and AG-UI's events.
It does not import the host, because a turn is data.
"""

from tinderbox.actors.agent import AgentActor, ClosedToolset
from tinderbox.actors.decision import DecisionActor
from tinderbox.actors.form import form, transaction
from tinderbox.actors.observing import REFUSED, AgUi, Observe
from tinderbox.actors.model import PERMANENT, TRANSIENT, ModelActor, NoMessage, Offer, Supply, TurnContext, Undecided, Unsure
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, checked, kind, nullable, template_of

__all__ = [
    "AgUi",
    "AgentActor",
    "ClosedToolset",
    "DecisionActor",
    "ModelActor",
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
