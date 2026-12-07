"""Decision-model-backed actor for discrete-choice protocol roles.

Unlike an LLM, a decision model does not generate free-form text. It receives
a state description and typed questions (e.g., ``/v1/systemone`` and similar
endpoints) and returns probability distributions over each question's options.

``DecisionActor`` accepts a ``Turn`` and returns a ``Transaction`` using a
single decision request that asks:

- Which message the role sends (if more than one offer is available).
- For each offer, each ``OUT`` parameter value: a choice from its enumeration
  (or nullable boolean) or a yes/no probability for a non-nullable ``Boolean``.

The actor constructs and returns the chosen message filled with its selected
values; every valid response sends a message. Roles whose outgoing messages
supply non-discrete types cannot be driven by a decision model, and
``DecisionActor`` raises ``ValueError`` at construction time.

Models are Pydantic AI ``DecisionModel`` instances, which own the endpoint and
validate answers against questions. Optional value descriptions come from a
platform-shaped ontology whose ``enumerations`` field maps each enumeration
name to a list of ``{"value", "description"}`` objects.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, cast

from charter.adapters.json_schema import message_schema
from charter.engine import Engine
from charter.engine.types import Transaction
from charter.model.models import Adornment
from charter.model.protocol import Protocol
from pydantic_ai.models.decision import ChoiceAnswer, ChoiceQuestion, DecisionAnswer, DecisionModel, DecisionModelSettings, DecisionQuestion, DecisionRequest, NoulAnswer, NoulQuestion

from tinderbox.actors.model import LowConfidenceError, ModelActor, Offer, Supply, TurnContext, UndecidedError
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, describe_schema, validate_turn

MESSAGE = "message"
"""Question key for selecting which message to send; value questions use ``<offer>.<value>``."""


def _label(value: Any) -> str:
    """Return the string option label representing ``value`` in a decision question."""
    return value if isinstance(value, str) else json.dumps(value)


def options(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a mapping of option labels to values for a discrete choice ``schema``.

    Returns ``None`` if a decision model cannot supply the schema via a
    ``ChoiceQuestion``—including non-nullable booleans, which are handled as
    yes/no questions via ``is_required_boolean``.

    Raises:
        ValueError: If two distinct values serialize to the same option label.
    """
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


def is_required_boolean(schema: Mapping[str, Any]) -> bool:
    """Return whether ``schema`` represents a non-nullable boolean (yes/no) question."""
    return schema.get("type") == "boolean"


def _confidence_kind(schema: Mapping[str, Any]) -> str | None:
    """Return ``'number'`` or ``'string'`` if ``schema`` can carry a calibrated confidence value."""
    if "enum" in schema:
        return None
    kind = schema.get("type")
    types = kind if isinstance(kind, list) else [kind]
    if "number" in types:
        return "number"
    if "string" in types:
        return "string"
    return None


def _answer_probability(question: DecisionQuestion, answer: DecisionAnswer | None) -> float | None:
    """Return the calibrated probability of the chosen option for ``answer``."""
    if isinstance(question, ChoiceQuestion) and isinstance(answer, ChoiceAnswer) and answer.choice in question.criteria:
        return float(answer.probabilities.get(answer.choice, 0.0))
    if isinstance(question, NoulQuestion) and isinstance(answer, NoulAnswer):
        return float(max(answer.noul, 1 - answer.noul))
    return None


class DecisionActor(ModelActor):
    """Actor driven by a Pydantic AI ``DecisionModel`` for discrete-choice roles.

    Args:
        protocol: Charter protocol definition for the enactment.
        model: Pydantic AI ``DecisionModel`` instance.
        role: Name of the protocol role this actor drives. Every ``OUT``
            parameter of the role's messages must be a discrete choice or
            boolean.
        brief: Deployment-specific description of the role.
        instructions: Optional mapping of message names (or ``Message.value`` /
            value names) to instructions.
        prompts: ``Prompts`` instance supplying templates for state and questions.
        ontology: Optional ontology mapping containing ``enumerations`` to
            describe choice values. An enumeration matches a parameter if it
            has the exact same set of non-null values; if an ontology is
            provided, every enumeration used by the role must match uniquely.
        threshold: Optional minimum confidence probability in ``[0, 1]`` for
            each selected answer; picks below it raise ``LowConfidenceError``.
        confidence: Optional name of an ``OUT`` parameter (typed ``Float``,
            ``Decimal``, or ``String``) populated directly with the minimum
            calibrated probability across all selected answers of the turn
            instead of being asked as a decision question.
        settings: Optional ``DecisionModelSettings`` merged over model defaults
            on each request.

    Raises:
        ValueError: If ``threshold`` is outside ``[0, 1]``, ``role`` is not in
            ``protocol``, any outgoing parameter cannot be chosen by a decision
            model, or ``ontology`` is malformed or fails to uniquely describe
            the role's enumerations.

    Subclass hooks:
        Override individual steps via ``build_questions``, ``build_question``,
        ``parse_answers``, or ``select_answer``.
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
        confidence: str | None = None,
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
        self.confidence = confidence
        self.settings = settings
        self.descriptions = self._build_descriptions(self._extract_enumerations(ontology))

    # -- initialization and ontology validation ----------------------------------------

    @staticmethod
    def _extract_enumerations(ontology: Mapping[str, Any] | None) -> dict[str, dict[str, str | None]] | None:
        """Parse ``ontology["enumerations"]`` into ``{enum_name: {value: description}}``."""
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

    def _build_descriptions(self, enumerations: dict[str, dict[str, str | None]] | None) -> dict[str, dict[str, str | None]]:
        """Validate the role's outgoing parameters and resolve enumeration descriptions.

        Raises:
            ValueError: If any ``OUT`` parameter of ``self.role`` is not a
                supported discrete choice or boolean, or if ``enumerations``
                is given and an enum parameter has zero or multiple matching
                ontology enumerations.
        """
        wrong: list[str] = []
        described: dict[str, dict[str, str | None]] = {}
        confidence_seen = False
        for message in self.protocol.messages:
            if message.sender != self.role:
                continue
            properties = message_schema(message, self.protocol)["properties"]
            for carried in message.parameters:
                if carried.adornment is not Adornment.OUT:
                    continue
                schema = properties[carried.name]
                if self.confidence is not None and carried.name == self.confidence:
                    confidence_seen = True
                    if _confidence_kind(schema) is None:
                        wrong.append(f"'{carried.name}' ({describe_schema(schema)}) of '{message.name}' cannot carry a confidence value")
                    continue
                if is_required_boolean(schema):
                    continue
                offered = options(schema)
                if offered is None:
                    wrong.append(f"'{carried.name}' ({describe_schema(schema)}) of '{message.name}' is not a value that a decision model can choose")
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
        if self.confidence is not None and not confidence_seen:
            wrong.append(f"no outgoing message of '{self.role}' supplies confidence parameter '{self.confidence}'")
        if len(wrong) > 0:
            raise ValueError(f"a decision model cannot act as '{self.role}' of protocol '{self.protocol.name}': " + "; ".join(wrong))
        return described

    # -- turn execution ----------------------------------------------------------------

    async def __call__(self, turn: Turn) -> Transaction:
        """Execute ``turn`` via the decision model and return the accepted ``Transaction``.

        Raises:
            UndecidedError: If an answer does not match its question or the engine
                rejects the assembled transaction.
            LowConfidenceError: If a selected answer's probability falls below ``threshold``.
        """
        context = self.context(validate_turn(self.protocol, turn))
        request = DecisionRequest(state=self.prompts.state(context), questions=self.build_questions(context))
        settings = cast(DecisionModelSettings, {**(self.model.settings or {}), **(self.settings or {})})
        response = await self.model.decide(request, settings)
        given = self.parse_answers(context, request.questions, response.answers)
        outcome = self.engine.decide(turn["record"], given)
        if outcome["outcome"] != "accepted":
            raise UndecidedError(turn["role"], "the engine does not accept what it chose: " + json.dumps(outcome, ensure_ascii=False, sort_keys=True))
        return given

    def build_questions(self, context: TurnContext) -> dict[str, DecisionQuestion]:
        """Build the decision questions for ``context``: message selection (if multiple offers) plus each offer's ``OUT`` values."""
        questions: dict[str, DecisionQuestion] = {}
        if len(context.offers) > 1:
            questions[MESSAGE] = ChoiceQuestion(instructions=self.prompts.choose(context), criteria={offer.label: offer.instruction for offer in context.offers})
        for offer in context.offers:
            for supply in offer.supplies:
                if self.confidence is not None and supply.name == self.confidence:
                    continue
                questions[f"{offer.label}.{supply.name}"] = self.build_question(context, offer, supply)
        return questions

    def build_question(self, context: TurnContext, offer: Offer, supply: Supply) -> DecisionQuestion:
        """Build the ``DecisionQuestion`` (``NoulQuestion`` or ``ChoiceQuestion``) for one ``supply``."""
        instructions = self.prompts.value(context, offer, supply)
        if is_required_boolean(supply.schema):
            return NoulQuestion(instructions=instructions)
        offered = options(supply.schema)
        if offered is None:
            raise ValueError(f"'{supply.name}' ({supply.kind}) of '{offer.message}' is not a value that a decision model can choose")
        described = self.descriptions.get(supply.name, {})
        return ChoiceQuestion(instructions=instructions, criteria={option: described.get(option) for option in offered})

    def parse_answers(self, context: TurnContext, questions: Mapping[str, DecisionQuestion], answers: Mapping[str, DecisionAnswer]) -> Transaction:
        """Assemble the ``Transaction`` from ``answers`` for the chosen offer only.

        Ignores answers submitted for offers that were not selected.
        """
        offers = context.offers
        chosen = 0
        probabilities: list[float] = []
        if MESSAGE in questions:
            chosen = [offer.label for offer in offers].index(self.select_answer(context, MESSAGE, questions, answers))
            probability = _answer_probability(questions[MESSAGE], answers.get(MESSAGE))
            if probability is not None:
                probabilities.append(probability)
        offer, template = offers[chosen], context.turn["templates"][chosen]
        values: dict[str, Any] = {}
        confidence_supply: Supply | None = None
        for supply in offer.supplies:
            if self.confidence is not None and supply.name == self.confidence:
                confidence_supply = supply
                continue
            key = f"{offer.label}.{supply.name}"
            selected = self.select_answer(context, key, questions, answers)
            probability = _answer_probability(questions[key], answers.get(key))
            if probability is not None:
                probabilities.append(probability)
            values[supply.name] = selected if is_required_boolean(supply.schema) else (options(supply.schema) or {})[selected]
        if confidence_supply is not None:
            score = min(probabilities) if probabilities else 1.0
            values[confidence_supply.name] = round(score, 6) if _confidence_kind(confidence_supply.schema) == "number" else f"{score:.4f}"
        return Engine.fill(template, values)

    def select_answer(self, context: TurnContext, name: str, questions: Mapping[str, DecisionQuestion], answers: Mapping[str, DecisionAnswer]) -> Any:
        """Extract the selected option or boolean for question ``name``.

        Raises:
            UndecidedError: If the answer is missing or does not fit its question.
            LowConfidenceError: If ``threshold`` is set and the pick's probability is below it.
        """
        role, question, answer = context.turn["role"], questions[name], answers.get(name)
        if isinstance(question, ChoiceQuestion) and isinstance(answer, ChoiceAnswer) and answer.choice in question.criteria:
            selected, probability, probabilities = answer.choice, answer.probabilities.get(answer.choice, 0.0), answer.probabilities
        elif isinstance(question, NoulQuestion) and isinstance(answer, NoulAnswer):
            selected = answer.noul >= 0.5
            probability, probabilities = max(answer.noul, 1 - answer.noul), {"true": answer.noul, "false": 1 - answer.noul}
        else:
            raise UndecidedError(role, f"the answer to '{name}' does not fit its question: {answer!r}")
        if self.threshold is not None and probability < self.threshold:
            raise LowConfidenceError(role, name, probability, self.threshold, probabilities)
        return selected
