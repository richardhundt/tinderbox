"""What the agents of the runtime did, by turn: the runs of one turn, and
every event as a stream of server-sent events.

    GET /trajectories?role=Refund/support&keys={"returnId":"R-1"}

    GET /trajectories/events?from=latest          Accept: text/event-stream

    data: {"place": 41, "run": 7, "at": 1764843000.2, "turn": {"protocol": "sha256:…", "role": "support",
           "keys": {"returnId": "R-1"}}, "event": {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"}}
    id: 41

A page asks for the runs of the turn that it shows, and then follows the
stream from the place after the last event that it has.  An event is one
of AG-UI's.  The ``id`` of an event of the stream is its place, and a
browser that was cut off sends the last one back as ``Last-Event-ID``.

Each route takes `trajectory.events:read`: an event has what a tool gave
the agent, read through the agent's scopes.  The recorder does the
keeping and the reading (``tinderbox.runtime.Recorder``).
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
    """The recorder, for a caller whose role may read what it keeps."""
    held.need(READ, EVENTS)
    return recorder


Reading = Annotated[Recorder, Depends(reading)]


class TurnAnswer(BaseModel):
    """What names a turn, as an entry of the log names it."""

    protocol: str
    """The hash of the protocol."""
    role: str
    keys: dict[str, JsonValue]


class EventAnswer(BaseModel):
    """One event of a run."""

    place: int
    """Where the event is among all that were kept."""
    at: float
    """When it was kept, in seconds since 1970."""
    event: dict[str, Any]
    """The event, one of AG-UI's: `type` says which."""


class RunAnswer(BaseModel):
    """One ask of a turn."""

    run: int
    turn: TurnAnswer
    began: float
    ended: float | None
    """`null` while the agent works."""
    outcome: dict[str, Any] | None
    """What came of the ask: `cause`, the offset of the entry that caused
    it, and `attempt`; then `offset` and `message` for a message that was
    sent, or `error` and `why` for an ask that failed."""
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
    """The turn that a stream is of, when one is named."""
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
    """Each ask of one turn, in order, with what the agent did in it.  A
    turn that no agent was asked for has none."""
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
"""What one event of the stream is, for the OpenAPI document."""


def start(
    recorder: Reading,
    given: Annotated[str, Query(alias="from", description="Where to start: a place, `earliest`, or `latest` for only what comes.")] = "latest",
    last: Annotated[str | None, Header(alias="Last-Event-ID", description="The `id` of the last event that the reader had. The stream goes on after it, whatever `from` says.")] = None,
) -> int:
    """The place that the stream starts at, settled before the stream
    begins, so that a place that was never kept is answered as an error."""
    return recorder.after(last) if last is not None else recorder.start(given)


def streamed(kept: Kept) -> ServerSentEvent:
    return ServerSentEvent(id=str(kept.place), data=StreamedEvent(place=kept.place, run=kept.run, at=kept.at, turn=named(kept.turn), event=kept.event))


@router.get("/trajectories/events", response_class=EventSourceResponse, responses={200: {"description": "The events, each as one event of the stream, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(recorder: Reading, place: Annotated[int, Depends(start)], turn: Annotated[TurnName | None, Depends(one_turn)]) -> AsyncIterable[ServerSentEvent]:
    """What the agents did, from a place on: what is kept, and then each
    event as it comes.  With `role` and `keys`, of that turn alone."""
    async for kept in recorder.follow(place, turn):
        yield streamed(kept)
