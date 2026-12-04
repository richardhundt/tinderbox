"""The routes over the consumers of the runtime's log, for who operates
the deployment: how far each has come, a retry of what one set aside, and
a rewind.

A consumer reads the log and makes something of it; the bridge, which
writes the facts of each message to the knowledge base, is one.  Nothing
is decided here: the runtime says which scope each thing takes
(``Runtime.operating``), and the consumer does the retry and the rewind.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from tinderbox.rest.deps import AsOperator

router = APIRouter(tags=["consumers"])


class SetAsideAnswer(BaseModel):
    """An entry of the log that a consumer could not apply."""

    offset: int
    """Where the entry is in the log."""
    error: str
    """The name of the class of the error."""
    why: str
    """What the error said."""


class ConsumerAnswer(BaseModel):
    """A consumer of the log, and how far it has come."""

    name: str
    offset: int
    """The offset of the entry that it applies next."""
    end: int
    """The end of the log.  The consumer has applied everything when its
    offset is this."""
    set_aside: list[SetAsideAnswer]
    """Each entry before its offset that is not applied."""


class RetriedAnswer(BaseModel):
    """What a retry did."""

    applied: list[int]
    """The offsets of the entries that are applied now."""
    set_aside: list[SetAsideAnswer]
    """What stays set aside, with what was said this time."""


class Rewind(BaseModel):
    """Where a consumer is to begin again."""

    offset: int
    """An offset of the log: each entry from there on is applied again.
    0 is the whole log.  Whether the log has the offset is the consumer's
    to say."""


@router.get("/consumers")
async def consumers(operator: AsOperator) -> list[ConsumerAnswer]:
    """Each consumer of the log, and how far it has come.  Takes
    `runtime.consumers:read`."""
    return [ConsumerAnswer.model_validate(one) for one in await operator.consumers()]


@router.post("/consumers/{name}/retry")
async def retry(name: str, operator: AsOperator) -> RetriedAnswer:
    """Have a consumer try what it set aside again, at once.  Takes
    `runtime.consumers:write`."""
    return RetriedAnswer.model_validate(await operator.retry(name))


@router.post("/consumers/{name}/rewind", status_code=204)
async def rewind(name: str, given: Rewind, operator: AsOperator) -> None:
    """Have a consumer apply the log again from an offset.  Nothing that
    it made is taken away.  Takes `runtime.consumers:write`."""
    await operator.rewind(name, given.offset)
