"""The recorder: what the agents of a runtime did, kept by turn, and
followed by many readers.

    recorder = Recorder(runtime, SqliteTrajectories.create("trajectories.sqlite"))
    with recorder.listening(runtime.events):
        await runtime.run()
    recorder.runs("Refund/support", {"returnId": "R-1"})     # each ask of that turn, with its events
    async for kept in recorder.follow(recorder.start("latest")): ...

It listens to two events of the runtime (``signals``).  ``AgentEvent`` is
each thing that the model of an agent was sent and answered, as an event
of AG-UI; the first of a turn opens a run.  ``AskEnded`` is what came of
an ask, and that ends the run: with the entry that caused
the ask, which ask it was, and the offset of the message that was sent or
why the ask failed.  So a trajectory is joined to the log by what both
have, and not by time.

It is telemetry (decision 0002).  Nothing is decided from what it keeps,
a failure to keep something fails no turn (the runtime fires both
events so), and
what is older than ``keep`` is removed; with no ``keep`` everything
stays.

Who reads it holds ``trajectory.events:read``: an event has what a tool
gave the agent, read through the agent's scopes.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from tinderbox.host import Asked
from tinderbox.kernel import Events
from tinderbox.runtime.signals import AgentEvent, AskEnded
from tinderbox.trajectory import Kept, Run, Trajectories, TurnName

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime

OWNER = "trajectory"
"""Who owns the noun below: it is written ``trajectory.events``."""
NOUNS = frozenset({"events"})
EVENTS = f"{OWNER}.events"
"""The noun of what the recorder keeps.  ``trajectory.events:read`` reads
it."""

BATCH = 100
"""How many events a reader reads at a time."""

EARLIEST = "earliest"
LATEST = "latest"

RESULT = "TOOL_CALL_RESULT"


class Recorder:
    """Keeps what the agents of *runtime* did in *store*.

    *roles* are the roles whose turns are kept, each by the name of its
    protocol; with none, every role.  *longest* is the most characters
    that are kept of what a tool gave; with none, all of it.  *keep* is
    how long a run is kept after it ended; with none, for ever.

    A subclass can change a step: ``kept`` says whether a turn is kept,
    ``fitted`` what is kept of an event, and ``outcome`` what is kept of
    an ask.
    """

    def __init__(
        self,
        runtime: Runtime,
        store: Trajectories,
        *,
        roles: Collection[str] | None = None,
        longest: int | None = None,
        keep: timedelta | None = None,
        clock: Callable[[], float] = time.time,
        batch: int = BATCH,
    ) -> None:
        if longest is not None and longest < 1:
            raise ValueError("the most that is kept of a tool's result is 1 character or more")
        if keep is not None and keep <= timedelta(0):
            raise ValueError("a run is kept for some time, or for ever")
        self.runtime = runtime
        self.store = store
        for name in roles or ():
            runtime.role(name)
        self.roles = None if roles is None else set(roles)
        self.longest = longest
        self.keep = keep
        self.clock = clock
        self.batch = batch
        self._stopped = False
        # Set, and replaced by a new one, each time something is kept and when the recorder is stopped.
        self._pulse = asyncio.Event()

    # -- a listener of the runtime's events ---------------------------------------------

    @contextmanager
    def listening(self, events: Events) -> Iterator[None]:
        """Listen to *events* until the block is left: to what the agents
        do, and to what came of each ask."""
        offs = [events.on(AgentEvent, self.heard), events.on(AskEnded, self.ended)]
        try:
            yield
        finally:
            for off in offs:
                off()

    def heard(self, did: AgentEvent) -> None:
        """Something that an agent did in a turn."""
        turn = did.turn
        if not self.kept(turn["protocol"], turn["role"]):
            return
        self.store.add(self.runtime.turn_name(turn), self.fitted(did.event), at=self.clock())
        self.wake()

    def ended(self, ended: AskEnded) -> None:
        """What came of an ask.  It ends the run of the turn, when the
        turn has one: a function at a role tells of nothing, and has no
        run."""
        asked = ended.asked
        if not self.kept(asked["protocol"], asked["role"]):
            return
        if self.store.finish(TurnName(asked["protocol"], asked["role"], asked["keys"]), self.outcome(asked), at=self.clock()) is not None:
            self.prune()
            self.wake()

    def kept(self, protocol: str, role: str) -> bool:
        """Whether the turns of *role* of the protocol with the hash
        *protocol* are kept."""
        return self.roles is None or self.runtime.name(protocol, role) in self.roles

    def fitted(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """*event* as it is kept: what a tool gave is cut to ``longest``
        characters, and says how many are left out."""
        content = event.get("content")
        if self.longest is None or event.get("type") != RESULT or not isinstance(content, str) or len(content) <= self.longest:
            return dict(event)
        return {**event, "content": f"{content[: self.longest]}… ({len(content) - self.longest} more characters are not kept)"}

    def outcome(self, asked: Asked) -> dict[str, Any]:
        """What is kept of an ask: the entry that caused it and which ask
        it was; then why it failed, or the offset of the message that was
        sent, or what the engine said of an answer that it did not
        accept."""
        outcome: dict[str, Any] = {"cause": asked["cause"], "attempt": asked["attempt"]}
        failed, submitted = asked["failed"], asked["submitted"]
        if failed is not None:
            return {**outcome, "error": failed["error"], "why": failed["why"], "again": failed["again"]}
        if submitted is not None:
            judged = submitted["outcome"]
            outcome["offset"] = submitted["offset"]
            if judged["outcome"] == "accepted":
                outcome["message"] = judged.get("message")
            else:
                outcome["refused"] = dict(judged)
        return outcome

    def prune(self) -> int:
        """Remove each run that ended longer ago than ``keep``.  How many
        were removed; none when everything is kept."""
        if self.keep is None:
            return 0
        return self.store.prune(self.clock() - self.keep.total_seconds())

    # -- reading -----------------------------------------------------------------------

    def turn(self, role: str, keys: Mapping[str, Any]) -> TurnName:
        """The name of the turn of *role*, by the name of its protocol, in
        the enactment that *keys* names."""
        protocol, name = self.runtime.role(role)
        return TurnName(protocol.content_hash, name, keys)

    def runs(self, role: str, keys: Mapping[str, Any]) -> list[Run]:
        """Each ask of the turn of *role* in the enactment that *keys*
        names, in order, with its events."""
        return self.store.runs(self.turn(role, keys))

    def start(self, given: str | int) -> int:
        """The place that *given* names: a place, as a number or its
        digits; ``earliest``; or ``latest``, the end now, so that only
        what comes is read.  A place after the end is a ``ValueError``.
        One before the first event that is still kept is not: what was
        pruned is passed over."""
        if given == EARLIEST:
            return 0
        end = self.store.end()
        if given == LATEST:
            return end
        if isinstance(given, str) and given.isascii() and given.isdigit():
            given = int(given)
        if isinstance(given, bool) or not isinstance(given, int):
            raise ValueError(f"a reader starts at a place, at '{EARLIEST}' or at '{LATEST}', not at {given!r}")
        if given < 0 or given > end:
            raise ValueError(f"no event was kept at place {given}")
        return given

    def after(self, last: str) -> int:
        """The place after *last*, the place of the last event that a
        reader had, as text."""
        if not (last.isascii() and last.isdigit()) or int(last) >= self.store.end():
            raise ValueError(f"no event was kept at place {last!r}")
        return int(last) + 1

    async def follow(self, start: int, turn: TurnName | None = None) -> AsyncGenerator[Kept]:
        """Each event from the place *start* on, once and in order: what
        is kept, and then each as it comes; of *turn* alone when one is
        given.  It ends when the recorder is stopped."""
        place = start
        while not self._stopped:
            # The pulse is taken before the read, with nothing awaited between.
            pulse = self._pulse
            events = self.store.read(place, self.batch, turn)
            if len(events) == 0:
                await pulse.wait()
                continue
            for kept in events:
                if self._stopped:
                    return
                yield kept
            place = events[-1].place + 1
            await asyncio.sleep(0)

    def stop(self) -> None:
        """End each reader at once."""
        self._stopped = True
        self.wake()

    def wake(self) -> None:
        """Have each reader that waits look again."""
        pulse, self._pulse = self._pulse, asyncio.Event()
        pulse.set()
