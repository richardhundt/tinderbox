"""Shared turn representation, base class, and error taxonomy for model-driven actors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from charter.adapters.schemas import Schemas
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.exceptions import ModelAPIError, ModelQuotaExceededError, ModelRequestRejectedError, UsageLimitExceeded

from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, describe_schema


@dataclass(frozen=True)
class Supply:
    """Outgoing parameter that a message sender must supply.

    Attributes:
        name: Parameter name.
        kind: Human- and model-readable type summary.
        instruction: Optional deployment instruction for this parameter.
        schema: JSON Schema published by charter for this parameter.
    """

    name: str
    kind: str
    instruction: str | None = None
    schema: Mapping[str, Any] = field(default_factory=dict[str, Any], repr=False, compare=False)


@dataclass(frozen=True)
class Offer:
    """Message template available to a role in a turn, formatted for prompts.

    Attributes:
        label: Unique identifier among the turn's offers (message name, with
            a ``_<n>`` suffix when multiple templates share a message name).
        message: Protocol message name.
        instruction: Optional deployment instruction for this message.
        copy: Fixed fields to echo in the transaction (``protocol``, ``message``, ``keys``).
        reads: Read-only ``in`` parameter values visible to the sender.
        supplies: Outgoing parameters the sender must provide.
    """

    label: str
    """Unique identifier among the turn's offers (message name, suffixed with ``_<n>`` on duplicates)."""
    message: str
    instruction: str | None
    copy: dict[str, Any]
    """Fixed transaction header fields: ``protocol``, ``message``, and ``keys``."""
    reads: dict[str, Any]
    supplies: list[Supply]


@dataclass(frozen=True)
class TurnContext:
    """Read-only turn context passed as Pydantic AI ``deps`` to prompts and tools.

    Attributes:
        protocol: Charter protocol definition for the enactment.
        turn: Validated ``Turn`` payload.
        brief: Deployment-supplied role brief.
        offers: One ``Offer`` per turn template, in template order.
        tools: Whether the role has any tools in this turn.
        toolsets: Toolsets offered to the role for this turn.
    """

    protocol: Protocol
    turn: Turn
    brief: str
    offers: list[Offer]
    """One ``Offer`` per turn template, in the same order."""
    tools: bool
    """Whether the role has tools in this turn."""
    toolsets: tuple[Any, ...] = ()
    """Toolsets offered to the role in this turn."""
    resumed: bool = False
    """Whether prior ``message_history`` was restored into this turn (``enactment`` or ``elephant`` memory)."""
    restored_messages: int = 0
    """Number of prior ``ModelMessage`` entries restored into this turn."""

    def variables(self) -> dict[str, Any]:
        """Return the template variable mapping exposed to Jinja prompt templates."""
        return {
            "role": self.turn["role"],
            "protocol": self.protocol.name,
            "brief": self.brief,
            "record": self.turn["record"],
            "offers": self.offers,
            "tools": self.tools,
            "resumed": self.resumed,
            "restored_messages": self.restored_messages,
        }


class NoMessageError(Exception):
    """Raised when an LLM fails to produce an accepted message for its role.

    Occurs either after exhausting all decision retry attempts or on other
    invalid model behavior (``UnexpectedModelBehavior``).

    Attributes:
        role: Name of the role that failed to produce a message.
    """

    def __init__(self, role: str, why: str) -> None:
        self.role = role
        super().__init__(f"'{role}' gave no message that it can send: {why}")


class UndecidedError(Exception):
    """Raised when a decision model fails to produce an accepted message.

    Occurs when an answer does not fit its question or the engine rejects
    the assembled transaction.

    Attributes:
        role: Name of the role that remained undecided.
    """

    def __init__(self, role: str, why: str) -> None:
        self.role = role
        super().__init__(f"'{role}' is undecided: {why}")


class LowConfidenceError(UndecidedError):
    """Raised when a decision model's chosen answer falls below ``threshold``.

    Attributes:
        role: Name of the role (inherited from ``UndecidedError``).
        question: Name of the question whose confidence was too low.
        probabilities: Probability distribution returned by the model for ``question``.
    """

    def __init__(self, role: str, question: str, probability: float, threshold: float, probabilities: Mapping[str, float]) -> None:
        self.question = question
        self.probabilities = dict(probabilities)
        super().__init__(role, f"its answer to '{question}' has the probability {probability:.2f}, and {threshold:.2f} is asked for")


TRANSIENT: tuple[type[Exception], ...] = (NoMessageError, UsageLimitExceeded, ModelAPIError)
"""Model-actor exceptions where retrying the dispatch may succeed.

Covers an LLM returning no valid message, a usage limit halting the run before
any output, and transient API errors. The first two are transient because LLM
outputs are non-deterministic.
"""

PERMANENT: tuple[type[Exception], ...] = (ModelRequestRejectedError, ModelQuotaExceededError, UndecidedError)
"""Model-actor exceptions that will not succeed on retry without intervention.

Covers rejected requests (invalid credentials, model name, context length, or
schema), exhausted quotas, and an undecided decision model (deterministic for
a given state). Because ``ModelRequestRejectedError`` and
``ModelQuotaExceededError`` subclass ``ModelAPIError``, retry policies must
check ``PERMANENT`` before ``TRANSIENT``.
"""


class ModelActor:
    """Base class for model-driven actors.

    Args:
        protocol: Charter protocol definition for the enactment.
        brief: Deployment-specific description of the role shown to the model.
        instructions: Optional mapping of message names to message instructions
            (as in a protocol document header), and of ``Message.value`` or
            ``value`` names to parameter instructions.
        prompts: ``Prompts`` instance supplying the Jinja templates shown to
            the model (defaults to ``Prompts()``).
    """

    has_tools = False

    def __init__(self, protocol: Protocol, *, brief: str = "", instructions: Mapping[str, str] | None = None, prompts: Prompts | None = None) -> None:
        self.protocol = protocol
        self.brief = brief.strip()
        self.instructions = dict(instructions or {})
        self.prompts = prompts if prompts is not None else Prompts()
        self.engine = Engine(protocol)
        self.schemas = Schemas(protocol)

    def context(self, turn: Turn) -> TurnContext:
        """Build the ``TurnContext`` for ``turn`` consumed by prompts and tools."""
        names = [template["message"] for template in turn["templates"]]
        offers: list[Offer] = []
        for number, template in enumerate(turn["templates"], start=1):
            message = template["message"]
            properties = self.schemas.supply(template)["properties"]
            supplies = [
                Supply(name, describe_schema(properties[name]), self.instructions.get(f"{message}.{name}", self.instructions.get(name)), properties[name])
                for name in template["supply"]
            ]
            offers.append(
                Offer(
                    # Disambiguate multiple templates sharing the same message name across rounds.
                    label=message if names.count(message) == 1 else f"{message}_{number}",
                    message=message,
                    instruction=self.instructions.get(message),
                    copy={"protocol": template["protocol"], "message": message, "keys": template["keys"]},
                    reads=dict(template["in"]),
                    supplies=supplies,
                )
            )
        return TurnContext(protocol=self.protocol, turn=turn, brief=self.brief, offers=offers, tools=self.has_tools)
