"""The trajectories of the runtime's agents, by turn: the runs of one
turn, and every event as a stream of server-sent events.

    GET /trajectories?role=Refund/support&keys={"returnId":"R-1"}

    GET /trajectories/events?from=latest          Accept: text/event-stream

    data: {"place": 41, "run": 7, "at": 1764843000.2, "turn": {"protocol": "sha256:…", "role": "support",
           "keys": {"returnId": "R-1"}}, "event": {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"}}
    id: 41

A page asks for the runs of the turn that it shows, and then follows the
stream from the place after the last event that it has.  Each event is an
AG-UI event.  The ``id`` of an event in the stream is its place.  A browser
whose connection was cut off sends the last ``id`` back as
``Last-Event-ID``.

Each route requires `trajectory.events:read`, because an event holds what
a tool returned to the agent, which the tool read through the agent's
scopes.  The recorder keeps and reads the events
(``tinderbox.runtime.Recorder``).
"""

from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, JsonValue

from tinderbox.gate import READ
from tinderbox.rest.deps import Held, shared
from tinderbox.rest.turns import object_of
from tinderbox.runtime.trajectory import EVENTS, Recorder
from tinderbox.trajectory import Kept, TurnName

router = APIRouter(tags=["trajectories"])


def reading(held: Held, recorder: Annotated[Recorder, Depends(shared(Recorder))]) -> Recorder:
    """Return the recorder, for a caller whose role may read the events
    that the recorder keeps."""
    held.need(READ, EVENTS)
    return recorder


Reading = Annotated[Recorder, Depends(reading)]


class TurnAnswer(BaseModel):
    """The fields that name a turn, in the form that a log entry uses."""

    protocol: str
    """The hash of the protocol."""
    role: str
    keys: dict[str, JsonValue]


class EventAnswer(BaseModel):
    """One event of a run."""

    place: int
    """The event's position among all the events that were kept."""
    at: float
    """When the event was kept, in seconds since 1970."""
    event: dict[str, Any]
    """The event, an AG-UI event; `type` says which kind."""


class RunAnswer(BaseModel):
    """One ask of a turn."""

    run: int
    turn: TurnAnswer
    began: float
    ended: float | None
    """`null` while the agent is still working."""
    outcome: dict[str, Any] | None
    """The result of the ask: `cause`, the offset of the entry that caused
    the ask, and `attempt`; then `offset` and `message` for a message that
    was sent, or `error` and `why` for an ask that failed."""
    events: list[EventAnswer]


class StreamedEvent(EventAnswer):
    """The data of one event of the stream."""

    run: int
    turn: TurnAnswer


def named(turn: TurnName) -> TurnAnswer:
    return TurnAnswer(protocol=turn.protocol, role=turn.role, keys=dict(turn.keys))


def one_turn(
    recorder: Reading,
    role: Annotated[str | None, Query(description="A role, by the name of its protocol: `Refund/support`. With `keys`, only the events of that turn.")] = None,
    keys: Annotated[str | None, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')] = None,
) -> TurnName | None:
    """Return the turn that a stream is limited to, when the request names
    one."""
    if role is None and keys is None:
        return None
    if role is None or keys is None:
        raise ValueError("a turn is named by a role and the keys of an enactment: 'role' and 'keys'")
    return recorder.turn(role, object_of(keys, "the keys of an enactment") or {})


@router.get("/trajectories")
async def runs(
    recorder: Reading,
    role: Annotated[str, Query(description="The role, by the name of its protocol: `Refund/support`.")],
    keys: Annotated[str, Query(description='The enactment: a JSON object of its entry keys, such as `{"returnId": "R-1"}`.')],
) -> list[RunAnswer]:
    """List each ask of one turn, in order, with what the agent did in it.
    The list is empty for a turn for which no agent was asked."""
    return [
        RunAnswer(run=one.run, turn=named(one.turn), began=one.began, ended=one.ended, outcome=one.outcome, events=[EventAnswer(place=kept.place, at=kept.at, event=kept.event) for kept in one.events])
        for one in recorder.runs(role, object_of(keys, "the keys of an enactment") or {})
    ]


EVENT = {
    "type": "object",
    "required": ["id", "data"],
    "properties": {
        "id": {"type": "string", "description": "The place of the event. A reader that comes back sends it as `Last-Event-ID`."},
        "data": {"type": "string", "contentMediaType": "application/json", "contentSchema": StreamedEvent.model_json_schema()},
    },
}
"""The schema of one event of the stream, for the OpenAPI document."""


def start(
    recorder: Reading,
    given: Annotated[str, Query(alias="from", description="Where to start: a place, `earliest`, or `latest` for only what comes.")] = "latest",
    last: Annotated[str | None, Header(alias="Last-Event-ID", description="The `id` of the last event that the reader had. The stream goes on after it, whatever `from` says.")] = None,
) -> int:
    """Return the place at which the stream starts.  This dependency
    settles the place before the stream begins, so that the app answers a
    place that was never kept with an error."""
    return recorder.after(last) if last is not None else recorder.start(given)


def streamed(kept: Kept) -> ServerSentEvent:
    return ServerSentEvent(id=str(kept.place), data=StreamedEvent(place=kept.place, run=kept.run, at=kept.at, turn=named(kept.turn), event=kept.event))


@router.get("/trajectories/events", response_class=EventSourceResponse, responses={200: {"description": "The events, each as one event of the stream, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(recorder: Reading, place: Annotated[int, Depends(start)], turn: Annotated[TurnName | None, Depends(one_turn)]) -> AsyncIterable[ServerSentEvent]:
    """Stream what the agents did, from a place on: first the events that
    are kept, and then each event as it arrives.  With `role` and `keys`,
    stream only the events of that turn."""
    async for kept in recorder.follow(place, turn):
        yield streamed(kept)
