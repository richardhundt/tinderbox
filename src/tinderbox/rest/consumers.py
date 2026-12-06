"""The routes over the consumers of the runtime's log, for the operator of
the deployment: how far each consumer has come, a retry of the entries that
a consumer set aside, and a rewind.

A consumer reads the log and builds something from it.  The bridge, which
writes the facts of each message to the knowledge base, is one consumer.
This module does not decide anything.  The runtime says which scope each
route requires (``Runtime.operating``), and the consumer performs the retry
and the rewind.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from tinderbox.rest.deps import AsOperator

router = APIRouter(tags=["consumers"])


class SetAsideAnswer(BaseModel):
    """An entry of the log that a consumer could not apply."""

    offset: int
    """The entry's offset in the log."""
    error: str
    """The name of the error's class."""
    why: str
    """The error's message."""


class ConsumerAnswer(BaseModel):
    """A consumer of the log, and how far it has come."""

    name: str
    offset: int
    """The offset of the entry that the consumer applies next."""
    end: int
    """The end of the log.  The consumer has applied everything when its
    offset equals this value."""
    set_aside: list[SetAsideAnswer]
    """Each entry before the consumer's offset that is not applied."""


class RetriedAnswer(BaseModel):
    """The result of a retry."""

    applied: list[int]
    """The offsets of the entries that the retry applied."""
    set_aside: list[SetAsideAnswer]
    """The entries that stay set aside, each with the error that this
    retry raised."""


class Rewind(BaseModel):
    """The offset at which a consumer is to start again."""

    offset: int
    """An offset of the log.  The consumer applies each entry from this
    offset on again, and 0 means the whole log.  The consumer, not this
    route, checks whether the log has the offset."""


@router.get("/consumers")
async def consumers(operator: AsOperator) -> list[ConsumerAnswer]:
    """List each consumer of the log, and how far it has come.  Requires
    `runtime.consumers:read`."""
    return [ConsumerAnswer.model_validate(one) for one in await operator.consumers()]


@router.post("/consumers/{name}/retry")
async def retry(name: str, operator: AsOperator) -> RetriedAnswer:
    """Make a consumer retry the entries that it set aside, at once.
    Requires `runtime.consumers:write`."""
    return RetriedAnswer.model_validate(await operator.retry(name))


@router.post("/consumers/{name}/rewind", status_code=204)
async def rewind(name: str, given: Rewind, operator: AsOperator) -> None:
    """Make a consumer apply the log again from an offset.  The rewind
    does not remove anything that the consumer made.  Requires
    `runtime.consumers:write`."""
    await operator.rewind(name, given.offset)
