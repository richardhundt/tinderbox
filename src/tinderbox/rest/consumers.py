"""Operator HTTP routes for runtime log consumers: progress, retries, and rewinds.

Consumers tail the runtime log to maintain downstream state (for example, the
bridge projecting message facts into the knowledge base). Authorization is
enforced by ``Runtime.operating``, and retry/rewind operations are delegated
directly to each consumer.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from tinderbox.rest.deps import OperatorDep

router = APIRouter(tags=["consumers"])


class SetAsideResponse(BaseModel):
    """A log entry that a consumer failed to apply and set aside."""

    offset: int
    """Log offset of the set-aside entry."""
    error: str
    """Exception class name."""
    why: str
    """Exception message."""


class ConsumerResponse(BaseModel):
    """Status and progress snapshot for a runtime log consumer."""

    name: str
    offset: int
    """Offset of the next log entry the consumer will process."""
    end: int
    """Current end offset of the log; the consumer is caught up if ``offset == end``."""
    set_aside: list[SetAsideResponse]
    """Entries prior to ``offset`` that were skipped due to errors."""


class RetryResponse(BaseModel):
    """Outcome of retrying a consumer's set-aside entries."""

    applied: list[int]
    """Offsets of entries successfully applied during the retry."""
    set_aside: list[SetAsideResponse]
    """Entries that remain set aside, with the error raised by this retry."""


class Rewind(BaseModel):
    """Target log offset from which to rewind a consumer."""

    offset: int
    """Log offset to replay from (``0`` replays the entire log). Validated by the consumer."""


@router.get("/consumers")
async def consumers(operator: OperatorDep) -> list[ConsumerResponse]:
    """List all runtime log consumers and their current progress.
    Requires `runtime.consumers:read`."""
    return [ConsumerResponse.model_validate(one) for one in await operator.consumers()]


@router.post("/consumers/{name}/retry")
async def retry(name: str, operator: OperatorDep) -> RetryResponse:
    """Immediately retry all entries set aside by a consumer.
    Requires `runtime.consumers:write`."""
    return RetryResponse.model_validate(await operator.retry(name))


@router.post("/consumers/{name}/rewind", status_code=204)
async def rewind(name: str, body: Rewind, operator: OperatorDep) -> None:
    """Rewind a consumer so it replays log entries starting from the given
    offset. Does not roll back side effects previously produced by the
    consumer. Requires `runtime.consumers:write`."""
    await operator.rewind(name, body.offset)
