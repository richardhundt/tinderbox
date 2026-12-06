"""The routes over the runtime: what a role can send now, sending a filled
template as that role, and, for the operator of the deployment, the parked
turns.

A caller acts as the role of its token, and not as any other role: a token
for ``Refund/support`` reads that role's turns and sends that role's
messages.  The engine decides each message, and the engine's outcome sets
the status of the response.  This module does not decide anything.  The
runtime says whether a role may act (``Runtime.acting``) and whether it may
operate (``Runtime.operating``).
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
"""The status for each outcome of the engine.  ``duplicate`` is the same
message again, and is not an error.  ``refused`` and ``conflict`` are a
message that cannot be sent as the record is now, because somebody else was
faster."""


class TurnAnswer(BaseModel):
    """What a role can send now in one enactment."""

    role: str
    """The role, by the name of its protocol."""
    protocol: str
    """The hash of the protocol, which a transaction names."""
    keys: dict[str, JsonValue]
    """The enactment: the value of each entry key that the record has.
    It is empty for the turn that begins an enactment."""
    templates: list[dict[str, JsonValue]]
    """A flint-lang message template for each message that the role can
    send: what the message copies, what it reads, and what it supplies."""
    record: dict[str, JsonValue]
    """The role's record: the messages that it has sent and received."""


class Message(BaseModel):
    """A filled template to send."""

    transaction: dict[str, JsonValue]
    """A flint-lang transaction: `protocol`, `message` and `keys` as the
    template has them, and under `out` a value for each name that the
    template supplies."""
    seed: dict[str, JsonValue] | None = None
    """The seed, for a message that begins an enactment of a protocol with
    external parameters."""


class SentAnswer(BaseModel):
    """The result of sending a message."""

    outcome: dict[str, JsonValue]
    """The engine's outcome: `accepted`, `duplicate`, `refused`,
    `conflict` or `malformed`, with its reasons."""
    offset: int | None
    """The offset of the message's entry in the log, when the engine
    accepted the message."""
    delivery: dict[str, JsonValue] | None
    """The engine's outcome for the receiver, when the receiver is a role
    of this deployment."""


class ParkedAnswer(BaseModel):
    """A turn whose actor is not asked again until an operator releases
    the turn."""

    role: str
    keys: dict[str, JsonValue]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class Release(BaseModel):
    """The parked turn whose actor is to be asked again."""

    role: str
    """The role, by the name of its protocol."""
    keys: dict[str, JsonValue]
    """The enactment: the value of each entry key."""


def answer(role: Acting, turn: Turn) -> TurnAnswer:
    shown: Any = turn
    return TurnAnswer(role=role.name, protocol=turn["protocol"], keys=role.keys(turn), templates=shown["templates"], record=shown["record"])


def object_of(text: str | None, what: str) -> dict[str, Any] | None:
    """Return the JSON object that a query parameter holds as text."""
    if text is None:
        return None
    given = json.loads(text)
    if not isinstance(given, dict):
        raise ValueError(f"{what} is a JSON object")
    return given


@router.get("/turns")
async def turns(role: AsRole, limit: Annotated[int, Query(ge=1, le=500, description="How many turns at most.")] = 50) -> list[TurnAnswer]:
    """List what the caller's role can send now: a turn for each enactment
    in which the role can send, with the enactment that began first here
    listed first."""
    return [answer(role, turn) for turn in role.turns(limit)]


@router.get("/opening")
async def opening(role: AsRole, seed: Annotated[str | None, Query(description="The seed of the enactment, a JSON object, for a protocol with external parameters.")] = None) -> TurnAnswer:
    """Return the turn by which the caller's role can begin an
    enactment."""
    turn = role.opening(object_of(seed, "a seed"))
    if turn is None:
        raise NotThere(f"'{role.name}' can begin no enactment")
    return answer(role, turn)


@router.get("/record")
async def record(role: AsRole, keys: Annotated[str, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')]) -> dict[str, JsonValue]:
    """Return the record of the caller's role in one enactment."""
    found: Any = role.record(object_of(keys, "the keys of an enactment") or {})
    if found is None:
        raise NotThere(f"'{role.name}' has no record of {keys}")
    return found


@router.post("/messages", status_code=201, responses={200: {"model": SentAnswer}, 409: {"model": SentAnswer}, 422: {"model": SentAnswer}})
async def send(message: Message, caller: Caller, role: AsRole, response: Response) -> SentAnswer:
    """Send a filled template as the caller's role.  The engine's outcome
    decides the status: 201 when the engine accepts the message, 200 for
    the same message again, 409 when the message cannot be sent as the
    record is now, and 422 when it is not a message of the role."""
    sent: Any = role.submit(message.transaction, by=caller.principal, seed=message.seed)
    response.status_code = STATUS[sent["outcome"]["outcome"]]
    return SentAnswer(outcome=sent["outcome"], offset=sent["offset"], delivery=sent["delivery"])


@router.get("/parked")
async def parked(operator: AsOperator) -> list[ParkedAnswer]:
    """List the turns that are parked now, in the order in which they were
    parked.  Requires `runtime.parked:read`."""
    return [ParkedAnswer(**one) for one in operator.parked()]


@router.post("/parked/release", status_code=204)
async def release(given: Release, operator: AsOperator) -> None:
    """Release a parked turn, so that its actor is asked again at once.
    Requires `runtime.parked:write`."""
    if not operator.release(given.role, given.keys):
        raise NotThere(f"no turn of '{given.role}' is parked for {json.dumps(given.keys, ensure_ascii=False)}")
