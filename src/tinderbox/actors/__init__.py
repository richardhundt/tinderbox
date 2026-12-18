"""Actors for human-, LLM-, and decision-model-driven protocol roles.

A dispatcher invokes an actor with a ``Turn`` containing the message templates
its role can currently send in an enactment together with the role's record.
The actor returns a transaction (or nothing), and the engine decides whether
to accept it. Plain function-backed roles need nothing from this package
because the function itself is the actor.

Human-driven roles (HTML forms)::

    html = form(protocol, turn, action="/send")       # one form per available message
    transaction(protocol, turn, posted_fields)        # convert posted fields to a transaction

LLM-backed roles (Pydantic AI agent harness)::

    support = AgentActor(protocol, model, tools=[...], prompts=Prompts(...))
    await support(turn)                               # returns a Transaction or raises NoMessageError

Decision-model-backed roles (discrete choice only)::

    triage = DecisionActor(protocol, model, "triage", ontology={...}, threshold=0.6)
    await triage(turn)                                # returns a Transaction or raises UndecidedError

``TRANSIENT`` and ``PERMANENT`` classify model-actor exception types for
dispatcher retry policies.

Layer boundary:
    Standalone component. Imports ``charter``, Pydantic AI, Jinja2, and AG-UI
    events. Does not import the host because a ``Turn`` is plain data.

See ``docs/actors.md`` for the ``Turn`` schema, rules, and limits.
"""

from tinderbox.actors.agent import AgentActor, ClosedToolset
from tinderbox.actors.decision import DecisionActor
from tinderbox.actors.form import form, transaction
from tinderbox.actors.memory import (
    Compactor,
    MemoryMode,
    MemoryStore,
    can_continue_enactment,
    enactment_keys,
    expects_reply,
    trim_history_window,
)
from tinderbox.actors.observing import HARNESS, REFUSED, USAGE, AgUi, Observe
from tinderbox.actors.model import PERMANENT, TRANSIENT, LowConfidenceError, ModelActor, NoMessageError, Offer, Supply, TurnContext, UndecidedError
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.roles import PeerDirectoryCapability, RoleCard, RoleDirectory, coerce_role_card
from tinderbox.actors.turns import Turn, describe_schema, is_nullable, record_values, template_of, template_values, turn_values, validate_turn

__all__ = [
    "AgUi",
    "AgentActor",
    "ClosedToolset",
    "Compactor",
    "DecisionActor",
    "HARNESS",
    "LowConfidenceError",
    "MemoryMode",
    "MemoryStore",
    "ModelActor",
    "NoMessageError",
    "Observe",
    "Offer",
    "PERMANENT",
    "PeerDirectoryCapability",
    "REFUSED",
    "Prompts",
    "RoleCard",
    "RoleDirectory",
    "Supply",
    "TRANSIENT",
    "Turn",
    "TurnContext",
    "USAGE",
    "UndecidedError",
    "can_continue_enactment",
    "coerce_role_card",
    "describe_schema",
    "enactment_keys",
    "expects_reply",
    "form",
    "is_nullable",
    "record_values",
    "template_of",
    "template_values",
    "transaction",
    "trim_history_window",
    "turn_values",
    "validate_turn",
]
