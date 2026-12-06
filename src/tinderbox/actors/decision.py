"""A role that a decision model acts as.

A decision model does not write text.  It receives a state and typed
questions about the state, and it answers each question with
probabilities (``/v1/systemone`` and similar endpoints).  So it can only
choose (Richard,
2026-12-02: "The decision model can only choose as far as I know. It can't
generate text, so its choices would have to be defined as enumerations").

``DecisionActor`` is an actor like any other: it takes a turn and returns
a transaction.  It sends the model one request, which asks:

- which message the role sends, when it can send more than one;
- for each message, each value that the message supplies: a choice among
  the values of its enumeration, or yes or no for a ``Boolean``.

The actor returns the message that the model picks, with the values that
the model picked for that message.  Every possible answer sends a
message.  A decision model cannot act as a role whose messages supply a
value of any other type, and ``DecisionActor`` raises ``ValueError`` when
it is made for such a role.

The model is a Pydantic AI ``DecisionModel``, which holds the endpoint and
checks each answer against its question.  The descriptions of the values
come from an ontology in the platform's shape, whose ``enumerations`` maps
a name to a list of ``{"value", "description"}``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, cast

from flint.adapters.json_schema import message_schema
from flint.engine import Engine
from flint.engine.types import Transaction
from flint.model.models import Adornment
from flint.model.protocol import Protocol
from pydantic_ai.models.decision import ChoiceAnswer, ChoiceQuestion, DecisionAnswer, DecisionModel, DecisionModelSettings, DecisionQuestion, DecisionRequest, NoulAnswer, NoulQuestion

from tinderbox.actors.model import ModelActor, Offer, Supply, TurnContext, Undecided, Unsure
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, checked, kind

MESSAGE = "message"
"""The name of the question that asks which message the role sends.  The
question for a value is named ``<offer>.<value>``."""


def _label(value: Any) -> str:
    """The option that stands for *value* in a question."""
    return value if isinstance(value, str) else json.dumps(value)


def options(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """The values that a decision model can choose among for a value of
    *schema*, keyed by option; ``None`` when a decision model cannot supply
    a value of that schema.  The function also returns ``None`` for a
    ``Boolean`` that cannot be null, because such a value is a question of
    yes or no (``yes_or_no``)."""
    if "enum" in schema:
        values = list(schema["enum"])
    elif schema.get("type") == ["boolean", "null"]:
        values = [True, False, None]
    else:
        return None
    found = {_label(value): value for value in values}
    if len(found) != len(values):
        raise ValueError(f"two values of {values} have the same option")
    return found


def yes_or_no(schema: Mapping[str, Any]) -> bool:
    """Whether a value of *schema* is a question of yes or no."""
    return schema.get("type") == "boolean"


class DecisionActor(ModelActor):
    """An actor that a decision model drives: it chooses.

    *model* is a Pydantic AI decision model.  *role* is the role that the
    actor acts as.  Each value that a message of the role supplies must be
    one that a decision model can choose.  *ontology* has the
    ``enumerations`` that describe the values.  An enumeration describes a
    value of the protocol when it has exactly the same values.  With an
    ontology, each enumeration of the role must be described.
    *threshold* is the lowest probability that a picked answer may have;
    for an answer below it, the actor raises ``Unsure``.  *settings* are
    sent with each request.

    A subclass can override one step: ``questions``, ``question``,
    ``read`` and ``picked`` each do one thing.
    """

    def __init__(
        self,
        protocol: Protocol,
        model: DecisionModel,
        role: str,
        *,
        brief: str = "",
        instructions: Mapping[str, str] | None = None,
        prompts: Prompts | None = None,
        ontology: Mapping[str, Any] | None = None,
        threshold: float | None = None,
        settings: DecisionModelSettings | None = None,
    ) -> None:
        super().__init__(protocol, brief=brief, instructions=instructions, prompts=prompts)
        if threshold is not None and not 0 <= threshold <= 1:
            raise ValueError("the threshold is a probability, from 0 to 1")
        if role not in {declared.name for declared in protocol.roles}:
            raise ValueError(f"{role!r} is not a role of protocol '{protocol.name}'")
        self.model = model
        self.role = role
        self.threshold = threshold
        self.settings = settings
        self.descriptions = self._described(self._enumerations(ontology))

    # -- when the actor is made -------------------------------------------------------

    @staticmethod
    def _enumerations(ontology: Mapping[str, Any] | None) -> dict[str, dict[str, str | None]] | None:
        """The enumerations of *ontology*: for each name, the description
        of each value."""
        if ontology is None:
            return None
        given = ontology.get("enumerations", {})
        if not isinstance(given, Mapping):
            raise ValueError("an ontology: its 'enumerations' is an object from a name to a list of values")
        found: dict[str, dict[str, str | None]] = {}
        for name, values in given.items():
            fits = isinstance(values, list) and all(isinstance(one, Mapping) and isinstance(one.get("value"), str) for one in values)
            if not fits:
                raise ValueError(f"an ontology: the enumeration {name!r} is a list of objects, each with a 'value' and a 'description'")
            found[name] = {one["value"]: one.get("description") for one in values}
        return found

    def _described(self, enumerations: dict[str, dict[str, str | None]] | None) -> dict[str, dict[str, str | None]]:
        """For each value that a message of the role supplies and that has
        an enumeration in *enumerations*, the description of each option.
        The method also checks the role, and raises ``ValueError`` unless
        each value that the role supplies is one that a decision model can
        choose and, with an ontology, each enumeration has its
        description."""
        wrong: list[str] = []
        described: dict[str, dict[str, str | None]] = {}
        for message in self.protocol.messages:
            if message.sender != self.role:
                continue
            properties = message_schema(message, self.protocol)["properties"]
            for carried in message.parameters:
                if carried.adornment is not Adornment.OUT:
                    continue
                schema = properties[carried.name]
                if yes_or_no(schema):
                    continue
                offered = options(schema)
                if offered is None:
                    wrong.append(f"'{carried.name}' ({kind(schema)}) of '{message.name}' is not a value that a decision model can choose")
                    continue
                if enumerations is None or "enum" not in schema:
                    continue
                values = {value for value in schema["enum"] if value is not None}
                names = [name for name, known in enumerations.items() if set(known) == values]
                if len(names) == 0:
                    wrong.append(f"no enumeration of the ontology has exactly the values {sorted(values)} of '{carried.name}'")
                elif len(names) > 1:
                    wrong.append(f"the enumerations {sorted(names)} of the ontology both have the values of '{carried.name}'")
                else:
                    described[carried.name] = enumerations[names[0]]
        if len(wrong) > 0:
            raise ValueError(f"a decision model cannot act as '{self.role}' of protocol '{self.protocol.name}': " + "; ".join(wrong))
        return described

    # -- a turn ------------------------------------------------------------------------

    async def __call__(self, turn: Turn) -> Transaction:
        """Return the transaction for *turn*, or raise ``Undecided``."""
        context = self.context(checked(self.protocol, turn))
        request = DecisionRequest(state=self.prompts.state(context), questions=self.questions(context))
        settings = cast(DecisionModelSettings, {**(self.model.settings or {}), **(self.settings or {})})
        response = await self.model.decide(request, settings)
        given = self.read(context, request.questions, response.answers)
        outcome = self.engine.decide(turn["record"], given)
        if outcome["outcome"] != "accepted":
            raise Undecided(turn["role"], "the engine does not accept what it chose: " + json.dumps(outcome, ensure_ascii=False, sort_keys=True))
        return given

    def questions(self, context: TurnContext) -> dict[str, DecisionQuestion]:
        """The questions for a turn: which message to send, when the role
        can send more than one, and each value of each message."""
        asked: dict[str, DecisionQuestion] = {}
        if len(context.offers) > 1:
            asked[MESSAGE] = ChoiceQuestion(instructions=self.prompts.choose(context), criteria={offer.label: offer.instruction for offer in context.offers})
        for offer in context.offers:
            for supply in offer.supplies:
                asked[f"{offer.label}.{supply.name}"] = self.question(context, offer, supply)
        return asked

    def question(self, context: TurnContext, offer: Offer, supply: Supply) -> DecisionQuestion:
        """The question of one value."""
        instructions = self.prompts.value(context, offer, supply)
        if yes_or_no(supply.schema):
            return NoulQuestion(instructions=instructions)
        offered = options(supply.schema)
        if offered is None:
            raise ValueError(f"'{supply.name}' ({supply.kind}) of '{offer.message}' is not a value that a decision model can choose")
        described = self.descriptions.get(supply.name, {})
        return ChoiceQuestion(instructions=instructions, criteria={option: described.get(option) for option in offered})

    def read(self, context: TurnContext, questions: Mapping[str, DecisionQuestion], answers: Mapping[str, DecisionAnswer]) -> Transaction:
        """The transaction that *answers* add up to: the message that the
        model picked, with the values that it picked for that message.  The
        method does not read what the model answered for another
        message."""
        offers = context.offers
        chosen = 0
        if MESSAGE in questions:
            chosen = [offer.label for offer in offers].index(self.picked(context, MESSAGE, questions, answers))
        offer, template = offers[chosen], context.turn["templates"][chosen]
        values: dict[str, Any] = {}
        for supply in offer.supplies:
            picked = self.picked(context, f"{offer.label}.{supply.name}", questions, answers)
            values[supply.name] = picked if yes_or_no(supply.schema) else (options(supply.schema) or {})[picked]
        return Engine.fill(template, values)

    def picked(self, context: TurnContext, name: str, questions: Mapping[str, DecisionQuestion], answers: Mapping[str, DecisionAnswer]) -> Any:
        """What the model picked for the question *name*: an option, or
        ``True`` or ``False``.  Raises ``Unsure`` when the pick's
        probability is below the threshold that the deployment set."""
        role, question, answer = context.turn["role"], questions[name], answers.get(name)
        if isinstance(question, ChoiceQuestion) and isinstance(answer, ChoiceAnswer) and answer.choice in question.criteria:
            picked, probability, probabilities = answer.choice, answer.probabilities.get(answer.choice, 0.0), answer.probabilities
        elif isinstance(question, NoulQuestion) and isinstance(answer, NoulAnswer):
            picked = answer.noul >= 0.5
            probability, probabilities = max(answer.noul, 1 - answer.noul), {"true": answer.noul, "false": 1 - answer.noul}
        else:
            raise Undecided(role, f"the answer to '{name}' does not fit its question: {answer!r}")
        if self.threshold is not None and probability < self.threshold:
            raise Unsure(role, name, probability, self.threshold, probabilities)
        return picked
