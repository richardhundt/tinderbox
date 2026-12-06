"""HTTP and SSE routes for agent execution trajectories.

Example requests and stream frame::

    GET /trajectories?role=Refund/support&keys={"returnId":"R-1"}

    GET /trajectories/events?from=latest          Accept: text/event-stream

    data: {"place": 41, "run": 7, "at": 1764843000.2, "turn": {"protocol": "sha256:…", "role": "support",
           "keys": {"returnId": "R-1"}}, "event": {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"}}
    id: 41

A browser frontend typically fetches historical runs for a turn via
``GET /trajectories`` and then subscribes to ``GET /trajectories/events``
starting after the last sequence number (``place``) it received. Events follow
the AG-UI format, with each SSE ``id`` set to ``place`` so reconnecting
clients resume automatically via ``Last-Event-ID``.

Every route requires ``trajectory.events:read`` because recorded events include
tool outputs retrieved under an agent's scopes. Storage and streaming are
backed by ``tinderbox.runtime.Recorder``.
"""

from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, JsonValue

from tinderbox.gate import READ
from tinderbox.rest.deps import Held, shared
from tinderbox.rest.turns import parse_json_object
from tinderbox.runtime.trajectory import EVENTS, Recorder
from tinderbox.trajectory import StoredEvent, TurnName

router = APIRouter(tags=["trajectories"])


def require_trajectory_read(scopes: Held, recorder: Annotated[Recorder, Depends(shared(Recorder))]) -> Recorder:
    """Verify ``trajectory.events:read`` permission and return the shared ``Recorder``."""
    scopes.require(READ, EVENTS)
    return recorder


Reading = Annotated[Recorder, Depends(require_trajectory_read)]


class TurnIdentifierResponse(BaseModel):
    """Canonical turn identifier matching the structure used in log entries."""

    protocol: str
    """Content hash of the protocol."""
    role: str
    keys: dict[str, JsonValue]


class EventResponse(BaseModel):
    """A single recorded AG-UI event within a dispatch."""

    place: int
    """Monotonic sequence number across all recorded trajectory events."""
    at: float
    """Unix timestamp (seconds since epoch) when the event was recorded."""
    event: dict[str, Any]
    """AG-UI event payload; ``type`` identifies the event kind."""


class RunResponse(BaseModel):
    """A single agent dispatch for a turn."""

    run: int
    turn: TurnIdentifierResponse
    began: float
    ended: float | None
    """Completion timestamp, or ``None`` if the agent is still running."""
    outcome: dict[str, Any] | None
    """Dispatch outcome containing `cause` (triggering log offset) and
    `attempt`, plus either `offset` and `message` on success or `error` and
    `why` on failure."""
    events: list[EventResponse]


class StreamedEvent(EventResponse):
    """JSON payload for one event in the trajectory SSE stream."""

    run: int
    turn: TurnIdentifierResponse


def to_turn_identifier(turn: TurnName) -> TurnIdentifierResponse:
    return TurnIdentifierResponse(protocol=turn.protocol, role=turn.role, keys=dict(turn.keys))


def resolve_turn_filter(
    recorder: Reading,
    role: Annotated[str | None, Query(description="A role, by the name of its protocol: `Refund/support`. With `keys`, only the events of that turn.")] = None,
    keys: Annotated[str | None, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')] = None,
) -> TurnName | None:
    """Resolve the optional turn filter for trajectory streaming.

    Returns ``None`` if neither ``role`` nor ``keys`` is supplied, or the
    resolved ``TurnName`` if both are provided.

    Raises:
        ValueError: If only one of ``role`` or ``keys`` is provided.
    """
    if role is None and keys is None:
        return None
    if role is None or keys is None:
        raise ValueError("a turn is named by a role and the keys of an enactment: 'role' and 'keys'")
    return recorder.turn(role, parse_json_object(keys, "the keys of an enactment") or {})


@router.get("/trajectories")
async def runs(
    recorder: Reading,
    role: Annotated[str, Query(description="The role, by the name of its protocol: `Refund/support`.")],
    keys: Annotated[str, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')],
) -> list[RunResponse]:
    """List all agent dispatches for a turn in chronological order, along with
    their recorded events. Returns an empty list if no agent has been
    dispatched for the turn. Requires `trajectory.events:read`."""
    return [
        RunResponse(run=one.run, turn=to_turn_identifier(one.turn), began=one.began, ended=one.ended, outcome=one.outcome, events=[EventResponse(place=kept.place, at=kept.at, event=kept.event) for kept in one.events])
        for one in recorder.runs(role, parse_json_object(keys, "the keys of an enactment") or {})
    ]


EVENT = {
    "type": "object",
    "required": ["id", "data"],
    "properties": {
        "id": {"type": "string", "description": "The place of the event. A reader that comes back sends it as `Last-Event-ID`."},
        "data": {"type": "string", "contentMediaType": "application/json", "contentSchema": StreamedEvent.model_json_schema()},
    },
}
"""OpenAPI item schema for one SSE event in the trajectory stream."""


def start(
    recorder: Reading,
    start_param: Annotated[str, Query(alias="from", description="Where to start: a place, `earliest`, or `latest` for only what comes.")] = "latest",
    last: Annotated[str | None, Header(alias="Last-Event-ID", description="The `id` of the last event that the reader had. The stream goes on after it, whatever `from` says.")] = None,
) -> int:
    """Resolve the starting sequence number (``place``) before opening the SSE stream.

    Evaluating the cursor in a dependency ensures unknown sequence numbers
    return an HTTP error response rather than failing mid-stream.
    """
    return recorder.after(last) if last is not None else recorder.start(start_param)


def to_streamed_event(event: StoredEvent) -> ServerSentEvent:
    return ServerSentEvent(id=str(event.place), data=StreamedEvent(place=event.place, run=event.run, at=event.at, turn=to_turn_identifier(event.turn), event=event.event))


@router.get("/trajectories/events", response_class=EventSourceResponse, responses={200: {"description": "The events, each as one event of the stream, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(recorder: Reading, place: Annotated[int, Depends(start)], turn: Annotated[TurnName | None, Depends(resolve_turn_filter)]) -> AsyncIterable[ServerSentEvent]:
    """Stream recorded and live agent trajectory events starting from the
    requested sequence number (`place`). If `role` and `keys` are provided,
    streams only events belonging to that turn.
    Requires `trajectory.events:read`."""
    async for kept in recorder.follow(place, turn):
        yield to_streamed_event(kept)
