"""The routes over the runtime: what a role can send now, sending a filled
template as that role, and the parked turns for who operates the deployment.

A caller acts as the role of its token, and as no other: a token for
``Refund/support`` reads that role's turns and sends its messages.  The
engine decides each message, and its word is the status of the answer.
Nothing is decided here: the runtime says whether a role acts
(``Runtime.acting``) and whether it operates (``Runtime.operating``).
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, JsonValue

from tinderbox.host import Turn
from tinderbox.rest.deps import AsOperator, AsRole, Caller
from tinderbox.rest.errors import NotThere
from tinderbox.runtime import Acting

router = APIRouter(tags=["turns"])

STATUS = {"accepted": 201, "duplicate": 200, "refused": 409, "conflict": 409, "malformed": 422}
"""The status of each word of the engine.  ``duplicate`` is the same
message again, and is no error; ``refused`` and ``conflict`` are a message
that cannot be sent as the record now is: somebody was faster."""


class TurnAnswer(BaseModel):
    """What a role can send now in one enactment."""

    role: str
    """The role, by the name of its protocol."""
    protocol: str
    """The hash of the protocol, which a transaction names."""
    keys: dict[str, JsonValue]
    """The enactment: the value of each entry key that the record has.
    Empty for the turn that begins one."""
    templates: list[dict[str, JsonValue]]
    """A message template of flint-lang for each message that the role
    can send: what it copies, what it reads, and what it supplies."""
    record: dict[str, JsonValue]
    """The role's record: what it has sent and received."""


class Message(BaseModel):
    """A filled template to send."""

    transaction: dict[str, JsonValue]
    """A transaction of flint-lang: `protocol`, `message` and `keys` as the
    template has them, and under `out` a value for each name that it
    supplies."""
    seed: dict[str, JsonValue] | None = None
    """The seed, for a message that begins an enactment of a protocol with
    external parameters."""


class SentAnswer(BaseModel):
    """What became of a message."""

    outcome: dict[str, JsonValue]
    """The engine's outcome: `accepted`, `duplicate`, `refused`,
    `conflict` or `malformed`, with its reasons."""
    offset: int | None
    """Where the entry of the message is in the log, when it was
    accepted."""
    delivery: dict[str, JsonValue] | None
    """The engine's outcome for the receiver, when that is a role of this
    deployment."""


class ParkedAnswer(BaseModel):
    """A turn that is not asked again until an operator acts."""

    role: str
    keys: dict[str, JsonValue]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class Release(BaseModel):
    """A parked turn to have asked again."""

    role: str
    """The role, by the name of its protocol."""
    keys: dict[str, JsonValue]
    """The enactment: the value of each entry key."""


def answer(role: Acting, turn: Turn) -> TurnAnswer:
    shown: Any = turn
    return TurnAnswer(role=role.name, protocol=turn["protocol"], keys=role.keys(turn), templates=shown["templates"], record=shown["record"])


def object_of(text: str | None, what: str) -> dict[str, Any] | None:
    """The JSON object that a query has as text."""
    if text is None:
        return None
    given = json.loads(text)
    if not isinstance(given, dict):
        raise ValueError(f"{what} is a JSON object")
    return given


@router.get("/turns")
async def turns(role: AsRole, limit: Annotated[int, Query(ge=1, le=500, description="How many turns at most.")] = 50) -> list[TurnAnswer]:
    """What the caller's role can send now: a turn for each enactment that
    it can send in, the one that began first here first."""
    return [answer(role, turn) for turn in role.turns(limit)]


@router.get("/opening")
async def opening(role: AsRole, seed: Annotated[str | None, Query(description="The seed of the enactment, a JSON object, for a protocol with external parameters.")] = None) -> TurnAnswer:
    """The turn by which the caller's role can begin an enactment."""
    turn = role.opening(object_of(seed, "a seed"))
    if turn is None:
        raise NotThere(f"'{role.name}' can begin no enactment")
    return answer(role, turn)


@router.get("/record")
async def record(role: AsRole, keys: Annotated[str, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')]) -> dict[str, JsonValue]:
    """The record of the caller's role in one enactment."""
    found: Any = role.record(object_of(keys, "the keys of an enactment") or {})
    if found is None:
        raise NotThere(f"'{role.name}' has no record of {keys}")
    return found


@router.post("/messages", status_code=201, responses={200: {"model": SentAnswer}, 409: {"model": SentAnswer}, 422: {"model": SentAnswer}})
async def send(message: Message, caller: Caller, role: AsRole, response: Response) -> SentAnswer:
    """Send a filled template as the caller's role.  The engine decides:
    201 when it accepts the message, 200 for the same message again, 409
    when the message cannot be sent as the record now is, 422 when it is
    not a message of the role."""
    sent: Any = role.submit(message.transaction, by=caller.principal, seed=message.seed)
    response.status_code = STATUS[sent["outcome"]["outcome"]]
    return SentAnswer(outcome=sent["outcome"], offset=sent["offset"], delivery=sent["delivery"])


@router.get("/parked")
async def parked(operator: AsOperator) -> list[ParkedAnswer]:
    """The turns that are parked now, in the order in which they were
    parked.  Takes `runtime.parked:read`."""
    return [ParkedAnswer(**one) for one in operator.parked()]


@router.post("/parked/release", status_code=204)
async def release(given: Release, operator: AsOperator) -> None:
    """Have a parked turn asked again, at once.  Takes
    `runtime.parked:write`."""
    if not operator.release(given.role, given.keys):
        raise NotThere(f"no turn of '{given.role}' is parked for {json.dumps(given.keys, ensure_ascii=False)}")
