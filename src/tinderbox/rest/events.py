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

import json
from collections.abc import AsyncIterable, Callable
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
    """Raw host log entry: a protocol definition (``host.protocol/1``), a
    sent/received message (``host.entry/1``), or a parked/released turn
    (``host.turn/1``)."""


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


def _entry_protocol(entry: dict[str, Any]) -> str | None:
    """Return the protocol content hash carried by a log entry (`host.turn/1` or `host.entry/1`)."""
    protocol = entry.get("protocol")
    if isinstance(protocol, str):
        return protocol
    message = entry.get("message")
    if isinstance(message, dict) and isinstance(message.get("protocol"), str):
        return message["protocol"]
    return None


def _entry_keys(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the enactment keys carried by a log entry (`host.turn/1` or `host.entry/1`)."""
    if isinstance(entry.get("keys"), dict):
        return entry["keys"]
    message = entry.get("message")
    if isinstance(message, dict) and isinstance(message.get("keys"), dict):
        return message["keys"]
    return {}


def event_filter(
    feed: TheFeed,
    protocol: Annotated[str | None, Query(description="Filter to entries of one protocol, by protocol name (all hosted versions) or content hash.")] = None,
    keys: Annotated[str | None, Query(description="Filter to entries whose enactment keys match every member of this JSON object.")] = None,
) -> Callable[[dict[str, Any]], bool]:
    """Validate optional stream filters before opening the SSE stream."""
    target_hashes: set[str] | None = None
    if protocol is not None:
        matched = {p.content_hash for p in feed.runtime.all_protocols().values() if p.name == protocol or p.content_hash == protocol}
        if not matched:
            raise ValueError(f"unknown protocol '{protocol}'")
        target_hashes = matched

    wanted_keys: dict[str, Any] | None = None
    if keys is not None:
        try:
            parsed = json.loads(keys)
        except json.JSONDecodeError as error:
            raise ValueError(f"keys must be a JSON object: {error}") from None
        if not isinstance(parsed, dict):
            raise ValueError("keys must be a JSON object")
        wanted_keys = parsed

    def matches(entry: dict[str, Any]) -> bool:
        if target_hashes is not None and _entry_protocol(entry) not in target_hashes:
            return False
        if wanted_keys is not None:
            held = _entry_keys(entry)
            if any(held.get(k) != v for k, v in wanted_keys.items()):
                return False
        return True

    return matches


@router.get("/events", response_class=EventSourceResponse, responses={200: {"description": "The entries, each as one event, until the deployment stops.", "content": {"text/event-stream": {"itemSchema": EVENT}}}})
async def events(
    watcher: Watcher,
    feed: TheFeed,
    offset: Annotated[int, Depends(start)],
    matches: Annotated[Callable[[dict[str, Any]], bool], Depends(event_filter)],
) -> AsyncIterable[ServerSentEvent]:
    """Stream runtime log entries visible to the caller's role starting from
    the requested offset, replaying existing entries before tailing new ones.
    Optional `protocol` and `keys` query parameters narrow the stream server-side
    without bypassing role visibility."""
    async for kept in feed.follow(offset, lambda entry: watcher.can_see(entry) and matches(entry.value)):
        yield ServerSentEvent(id=str(kept.offset), data=EntryEvent(offset=kept.offset, entry=kept.value))
