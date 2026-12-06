"""Server-Sent Events (SSE) stream for the runtime log.

Example request and event frame::

    GET /events?from=latest          Accept: text/event-stream

    data: {"offset": 41, "entry": {"form": "host.entry/1", "kind": "sent", ...}}
    id: 41

Clients specify their starting offset and track their own cursor; this module
stores no per-client state. Each event's SSE ``id`` is the entry's log offset,
allowing reconnecting browsers to resume automatically via ``Last-Event-ID``.

Visibility is enforced by ``Runtime.watching``: roles holding
``runtime.log:read`` receive every entry, while other protocol roles receive
only entries for their own messages. ``tinderbox.runtime.Feed`` tails the log,
and FastAPI handles SSE framing with a 15-second keepalive comment when idle.
"""

from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from tinderbox.rest.deps import TheFeed, Watcher

router = APIRouter(tags=["events"])


class EntryEvent(BaseModel):
    """JSON payload for a single streamed log entry."""

    offset: int
    """Entry offset in the log (also emitted as the SSE ``id``)."""
    entry: dict[str, Any]
    """Raw host log entry: a sent/received message (``host.entry/1``) or a
    parked/released turn (``host.turn/1``)."""


EVENT = {
    "type": "object",
    "required": ["id", "data"],
    "properties": {
        "id": {"type": "string", "description": "The offset of the entry in the log. A reader that comes back sends it as `Last-Event-ID`."},
        "data": {"type": "string", "contentMediaType": "application/json", "contentSchema": EntryEvent.model_json_schema()},
    },
}
"""OpenAPI schema for a single SSE item, declared explicitly because FastAPI
cannot infer a Pydantic model that includes an ``id`` field."""


def start(
    feed: TheFeed,
    start_param: Annotated[str, Query(alias="from", description="Where to start: an offset of the log, `earliest`, or `latest` for only what comes.")] = "latest",
    last: Annotated[str | None, Header(alias="Last-Event-ID", description="The `id` of the last event that the reader had. The stream goes on after it, whatever `from` says.")] = None,
) -> int:
    """Resolve the starting log offset before opening the SSE stream.

    Evaluating the cursor in a dependency ensures invalid offsets return an
    HTTP error response rather than failing mid-stream.
    """
    return feed.after(last) if last is not None else feed.start(start_param)


@router.get("/events", response_class=EventSourceResponse, responses={200: {"description": "The entries, each as one event, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(watcher: Watcher, feed: TheFeed, offset: Annotated[int, Depends(start)]) -> AsyncIterable[ServerSentEvent]:
    """Stream runtime log entries visible to the caller's role starting from
    the requested offset, replaying existing entries before tailing new ones.
    Roles with `runtime.log:read` receive every entry; other protocol roles
    receive only entries for messages they sent or received."""
    async for kept in feed.follow(offset, watcher.can_see):
        yield ServerSentEvent(id=str(kept.offset), data=EntryEvent(offset=kept.offset, entry=kept.value))
