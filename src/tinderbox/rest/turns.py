"""Runtime HTTP routes for protocol turns, message submission, and parked turns.

Callers act strictly as the role bound to their token (for example,
``Refund/support``): they read that role's turns and submit that role's
messages. Message validation and state transitions are decided by the protocol
engine, whose outcome determines the HTTP status code. Authorization is
delegated to ``Runtime.acting`` and ``Runtime.operating``.
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, JsonValue

from tinderbox.host import Turn
from tinderbox.identity import ALL_ROLES
from tinderbox.rest.deps import Caller, OperatorDep, TheRuntime
from tinderbox.rest.errors import ResourceNotFoundError
from tinderbox.runtime import RoleClient, Runtime, UnauthorizedRoleError

router = APIRouter(tags=["turns"])

STATUS = {"accepted": 201, "duplicate": 200, "refused": 409, "conflict": 409, "malformed": 422}
"""HTTP status codes mapped from protocol engine outcomes.

``duplicate`` indicates an idempotent replay (200), while ``refused`` and
``conflict`` indicate state conflicts (409), such as a concurrent update.
"""


class TurnResponse(BaseModel):
    """Actionable messages available to a role in a single enactment."""

    role: str
    """Protocol-qualified role name (for example, ``Refund/support``)."""
    protocol: str
    """Content hash of the protocol, referenced in submitted transactions."""
    keys: dict[str, JsonValue]
    """Enactment entry keys present in the record (empty for an opening turn)."""
    templates: list[dict[str, JsonValue]]
    """Charter message templates available to send, describing copied, read,
    and supplied fields."""
    record: dict[str, JsonValue]
    """The role's local record of messages sent and received."""


class Message(BaseModel):
    """Filled message template submitted to the runtime."""

    transaction: dict[str, JsonValue]
    """Charter transaction with `protocol`, `message`, and `keys` from the
    template, plus values under `out` for every field the template supplies."""
    seed: dict[str, JsonValue] | None = None
    """Initial seed values when opening an enactment of a protocol with
    external parameters."""


class SendResponse(BaseModel):
    """Result returned after submitting a message to the runtime."""

    outcome: dict[str, JsonValue]
    """Engine outcome (`accepted`, `duplicate`, `refused`, `conflict`, or
    `malformed`) along with any diagnostic reasons."""
    offset: int | None
    """Log offset of the recorded message entry, if the engine accepted it."""
    delivery: dict[str, JsonValue] | None
    """Receiver-side engine outcome, if the receiver role runs in this deployment."""


class ParkedTurnResponse(BaseModel):
    """A parked turn whose actor will not be dispatched again until an operator
    releases it."""

    role: str
    keys: dict[str, JsonValue]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class Release(BaseModel):
    """Identifier of a parked turn to release for immediate re-dispatch."""

    role: str
    """Protocol-qualified role name (for example, ``Refund/support``)."""
    keys: dict[str, JsonValue]
    """Enactment entry keys."""
    protocol: str | None = None
    """Optional protocol content hash restricting the release to one version of `role`."""


def to_turn_response(role: RoleClient, turn: Turn) -> TurnResponse:
    shown: Any = turn
    return TurnResponse(role=role.name, protocol=turn["protocol"], keys=role.keys(turn), templates=shown["templates"], record=shown["record"])


def parse_json_object(text: str | None, param_name: str) -> dict[str, Any] | None:
    """Parse a JSON-encoded object from a query parameter.

    Args:
        text: Raw JSON string, or ``None``.
        param_name: Label used in the error message if the decoded value is not a
            JSON object.

    Returns:
        Parsed dictionary, or ``None`` if ``text`` is ``None``.

    Raises:
        ValueError: If the decoded JSON value is not an object.
    """
    if text is None:
        return None
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError(f"{param_name} is a JSON object")
    return parsed


def _resolve_role_client(runtime: Runtime, caller: Caller, requested: str | None) -> RoleClient:
    if requested is not None:
        if requested not in caller.roles:
            raise PermissionError(f"caller '{caller.principal}' is not authorized to act as '{requested}'")
        return runtime.acting(requested)
    if caller.role == ALL_ROLES:
        raise ValueError("specify '?role=<Protocol/role>' when using an all-roles session")
    return runtime.acting(caller.role)


def _sender_role_of(runtime: Runtime, transaction: dict[str, Any]) -> str:
    protocol_hash = transaction.get("protocol")
    message_name = transaction.get("message")
    if not isinstance(protocol_hash, str) or not isinstance(message_name, str):
        raise ValueError("transaction must include 'protocol' and 'message'")
    proto = runtime.all_protocols().get(protocol_hash)
    if proto is None:
        raise ValueError(f"unknown protocol '{protocol_hash}'")
    for msg in proto.messages:
        if msg.name == message_name:
            return f"{proto.name}/{msg.sender}"
    raise ValueError(f"'{message_name}' is not a message of protocol '{proto.name}'")


@router.get("/turns")
async def turns(
    caller: Caller,
    runtime: TheRuntime,
    limit: Annotated[int, Query(ge=1, le=500, description="How many turns at most.")] = 50,
    role: Annotated[str | None, Query(description="Optional single role filter when using an all-roles session.")] = None,
) -> list[TurnResponse]:
    """List actionable turns for the caller's active role(s) across active
    enactments, ordered by oldest enactment first."""
    if role is not None or caller.role != ALL_ROLES:
        client = _resolve_role_client(runtime, caller, role)
        return [to_turn_response(client, turn) for turn in client.turns(limit)]
    collected: list[TurnResponse] = []
    matched = 0
    for bound in caller.roles:
        try:
            client = runtime.acting(bound)
        except UnauthorizedRoleError:
            continue
        matched += 1
        for turn in client.turns(limit):
            collected.append(to_turn_response(client, turn))
            if len(collected) >= limit:
                return collected
    if matched == 0:
        raise UnauthorizedRoleError(f"none of {list(caller.roles)} is a role of a protocol here, so nobody acts as it")
    return collected


@router.get("/opening")
async def opening(
    caller: Caller,
    runtime: TheRuntime,
    seed: Annotated[str | None, Query(description="The seed of the enactment, a JSON object, for a protocol with external parameters.")] = None,
    role: Annotated[str | None, Query(description="Protocol role to open an enactment as (required for an all-roles session).")] = None,
) -> TurnResponse:
    """Return the opening turn allowing the caller's role to start a new
    enactment."""
    client = _resolve_role_client(runtime, caller, role)
    turn = client.opening(parse_json_object(seed, "a seed"))
    if turn is None:
        raise ResourceNotFoundError(f"'{client.name}' can begin no enactment")
    return to_turn_response(client, turn)


@router.get("/record")
async def record(
    caller: Caller,
    runtime: TheRuntime,
    keys: Annotated[str, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')],
    role: Annotated[str | None, Query(description="Protocol role whose record to read (required for an all-roles session).")] = None,
    protocol: Annotated[str | None, Query(description="Optional protocol content hash to disambiguate across versions.")] = None,
) -> dict[str, JsonValue]:
    """Return the message record of the caller's role for a specific enactment."""
    client = _resolve_role_client(runtime, caller, role)
    found: Any = client.record(parse_json_object(keys, "the keys of an enactment") or {}, protocol=protocol)
    if found is None:
        raise ResourceNotFoundError(f"'{client.name}' has no record of {keys}")
    return found


@router.post("/messages", status_code=201, responses={200: {"model": SendResponse}, 409: {"model": SendResponse}, 422: {"model": SendResponse}})
async def send(message: Message, caller: Caller, runtime: TheRuntime, response: Response) -> SendResponse:
    """Submit a filled message template. For single-role tokens, submits as the
    token's role; for all-roles (``*``) tokens, resolves the declared sender
    role of the message and verifies it is bound to the caller."""
    if caller.role == ALL_ROLES:
        sender = _sender_role_of(runtime, message.transaction)
        if sender not in caller.roles:
            raise PermissionError(f"caller '{caller.principal}' is not authorized to send as '{sender}'")
        client = runtime.acting(sender)
    else:
        client = runtime.acting(caller.role)
    sent: Any = client.submit(message.transaction, by=caller.principal, seed=message.seed)
    response.status_code = STATUS[sent["outcome"]["outcome"]]
    return SendResponse(outcome=sent["outcome"], offset=sent["offset"], delivery=sent["delivery"])


@router.get("/parked")
async def parked(operator: OperatorDep) -> list[ParkedTurnResponse]:
    """List currently parked turns in the order they were parked.
    Requires `runtime.parked:read`."""
    return [ParkedTurnResponse(**one) for one in operator.parked()]


@router.post("/parked/release", status_code=204)
async def release(body: Release, operator: OperatorDep) -> None:
    """Release a parked turn so its actor is immediately eligible for dispatch
    again. Requires `runtime.parked:write`."""
    if not operator.release(body.role, body.keys, protocol=body.protocol):
        raise ResourceNotFoundError(f"no turn of '{body.role}' is parked for {json.dumps(body.keys, ensure_ascii=False)}")
