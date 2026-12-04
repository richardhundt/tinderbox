"""The log of the runtime as a stream of server-sent events.

    GET /events?from=latest          Accept: text/event-stream

    data: {"offset": 41, "entry": {"form": "host.entry/1", "kind": "sent", ...}}
    id: 41

A reader names where it starts and keeps its own place; nothing is kept
for it here.  The ``id`` of each event is the offset of its entry, and a
browser that was cut off sends the last one back as ``Last-Event-ID``:
the stream then goes on after it.

Nothing is decided here.  The runtime says which entries the caller sees
(``Runtime.watching``): each one with ``runtime.log:read``, and otherwise
a role of a protocol the entries of its own messages.  The feed does the reading and the waiting
(``tinderbox.runtime.Feed``), and FastAPI the format and a comment every
15 seconds on a stream with nothing to send.
"""

from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from tinderbox.rest.deps import TheFeed, Watcher

router = APIRouter(tags=["events"])


class EntryEvent(BaseModel):
    """The data of one event: an entry of the log."""

    offset: int
    """Where the entry is in the log.  It is the ``id`` of the event too."""
    entry: dict[str, Any]
    """The entry as the host wrote it: a message that a role sent or
    received (``host.entry/1``), or a turn that was parked or released
    (``host.turn/1``)."""


EVENT = {
    "type": "object",
    "required": ["id", "data"],
    "properties": {
        "id": {"type": "string", "description": "The offset of the entry in the log. A reader that comes back sends it as `Last-Event-ID`."},
        "data": {"type": "string", "contentMediaType": "application/json", "contentSchema": EntryEvent.model_json_schema()},
    },
}
"""What one event of the stream is, for the OpenAPI document: FastAPI has
no way to name the model of an event that also has an ``id``."""


def start(
    feed: TheFeed,
    given: Annotated[str, Query(alias="from", description="Where to start: an offset of the log, `earliest`, or `latest` for only what comes.")] = "latest",
    last: Annotated[str | None, Header(alias="Last-Event-ID", description="The `id` of the last event that the reader had. The stream goes on after it, whatever `from` says.")] = None,
) -> int:
    """The offset that the stream starts at.  It is settled before the
    stream begins, so that an offset which the log does not have is
    answered as an error and not as a stream."""
    return feed.after(last) if last is not None else feed.start(given)


@router.get("/events", response_class=EventSourceResponse, responses={200: {"description": "The entries, each as one event, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(watcher: Watcher, feed: TheFeed, offset: Annotated[int, Depends(start)]) -> AsyncIterable[ServerSentEvent]:
    """The entries of the log that the caller's role sees, from an offset
    on: what the log has, and then each entry as it is added.  A role
    with `runtime.log:read` sees each entry; otherwise a role of a
    protocol sees the entries of the messages that it sent or received."""
    async for kept in feed.follow(offset, watcher.shows):
        yield ServerSentEvent(id=str(kept.offset), data=EntryEvent(offset=kept.offset, entry=kept.value))
