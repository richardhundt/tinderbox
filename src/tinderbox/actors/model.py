"""What the actors that a model drives have in common: the turn as a
prompt shows it, and the errors that such an actor raises when its turn
failed."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from flint.adapters.schemas import Schemas
from flint.engine import Engine
from flint.model.protocol import Protocol
from pydantic_ai.exceptions import ModelAPIError, ModelQuotaExceededError, ModelRequestRejectedError, UsageLimitExceeded

from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, kind


@dataclass(frozen=True)
class Supply:
    """A value that a message asks its sender to supply: its name, a few
    words on what it accepts, the deployment's instruction for it, and its
    JSON Schema as flint-lang publishes it."""

    name: str
    kind: str
    instruction: str | None = None
    schema: Mapping[str, Any] = field(default_factory=dict[str, Any], repr=False, compare=False)


@dataclass(frozen=True)
class Offer:
    """A message that the role can send now, as a prompt shows it."""

    label: str
    """A name that is unique among the turn's offers: the name of the
    message, with a number appended when two templates are of the same
    message."""
    message: str
    instruction: str | None
    copy: dict[str, Any]
    """What the answer copies: the protocol, the message and its keys."""
    reads: dict[str, Any]
    supplies: list[Supply]


@dataclass(frozen=True)
class TurnContext:
    """What a prompt and a tool can read of a turn.  It is the ``deps`` of
    each run of the turn."""

    protocol: Protocol
    turn: Turn
    brief: str
    offers: list[Offer]
    """One offer for each template of the turn, in the same order."""
    tools: bool
    """Whether the role has tools in this turn."""
    toolsets: tuple[Any, ...] = ()
    """The toolsets that the role is offered in this turn."""

    def variables(self) -> dict[str, Any]:
        """The names that a template can use, with their values."""
        return {
            "role": self.turn["role"],
            "protocol": self.protocol.name,
            "brief": self.brief,
            "record": self.turn["record"],
            "offers": self.offers,
            "tools": self.tools,
        }


class NoMessage(Exception):
    """A language model did not give a message that its role can send now.
    Either the actor refused its answers to the decision as many times as
    the actor allows, or the model did something else that a model must
    not do."""

    def __init__(self, role: str, why: str) -> None:
        self.role = role
        super().__init__(f"'{role}' gave no message that it can send: {why}")


class Undecided(Exception):
    """A decision model did not give a message that its role can send now:
    an answer does not fit its question, or the engine does not accept the
    transaction that the answers add up to."""

    def __init__(self, role: str, why: str) -> None:
        self.role = role
        super().__init__(f"'{role}' is undecided: {why}")


class Unsure(Undecided):
    """A decision model picked an answer whose probability is below the
    threshold that the deployment set.  ``question`` names the question,
    and ``probabilities`` has the probabilities that the model gave."""

    def __init__(self, role: str, question: str, probability: float, threshold: float, probabilities: Mapping[str, float]) -> None:
        self.question = question
        self.probabilities = dict(probabilities)
        super().__init__(role, f"its answer to '{question}' has the probability {probability:.2f}, and {threshold:.2f} is asked for")


TRANSIENT: tuple[type[Exception], ...] = (NoMessage, UsageLimitExceeded, ModelAPIError)
"""The errors of an actor that a model drives after which another ask can
succeed: a language model gave no message, a limit stopped the model
before it had read anything, or the endpoint did not answer as it should.
The first two are transient too, because a language model does not give
the same answer twice."""

PERMANENT: tuple[type[Exception], ...] = (ModelRequestRejectedError, ModelQuotaExceededError, Undecided)
"""The errors after which another ask cannot succeed until somebody
changes something: the endpoint refused the request (the key, the name of
the model, the size of the context, the schema), a quota is spent, or a
decision model is undecided, which it will be again for the same state.
The first two are subclasses of ``ModelAPIError``, so a policy checks the
permanent classes first."""


class ModelActor:
    """The base of an actor that a model drives.

    *brief* is the deployment's own text to the model about its role.
    *instructions* maps a message's name to the deployment's instruction
    for that message, as the head of a protocol document has them.  It maps
    ``Message.value``, or the name of the value, to the instruction for a
    value.  *prompts* holds the texts that the model is shown.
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
        """The ``TurnContext`` of *turn*, which the prompts and the tools
        read."""
        names = [template["message"] for template in turn["templates"]]
        offers: list[Offer] = []
        for number, template in enumerate(turn["templates"], start=1):
            message = template["message"]
            properties = self.schemas.supply(template)["properties"]
            supplies = [
                Supply(name, kind(properties[name]), self.instructions.get(f"{message}.{name}", self.instructions.get(name)), properties[name])
                for name in template["supply"]
            ]
            offers.append(
                Offer(
                    # Two templates of one message, of two rounds, need two names.
                    label=message if names.count(message) == 1 else f"{message}_{number}",
                    message=message,
                    instruction=self.instructions.get(message),
                    copy={"protocol": template["protocol"], "message": message, "keys": template["keys"]},
                    reads=dict(template["in"]),
                    supplies=supplies,
                )
            )
        return TurnContext(protocol=self.protocol, turn=turn, brief=self.brief, offers=offers, tools=self.has_tools)
