"""Role and operator facades for external callers of the runtime.

    desk = runtime.acting("Refund/support")   # caller authenticated as this role
    desk.turns()                              # actionable turns per enactment
    desk.submit(transaction, by="alice")      # validated by the engine; envelope records sender

    held = Scopes(["runtime.parked:write", "runtime.consumers:read"])  # scopes granted by the gate
    runtime.operating(held).release("Refund/support", {"returnId": "R-1"})
    await runtime.operating(held).consumers()  # consumer offsets and set-aside entries

Holding a protocol role grants authority to act as that role only: a caller
admitted as `Refund/support` can inspect that role's turns and submit its
messages, but cannot read or send on behalf of any other role. This module does
not authenticate callers; surfaces extract the caller's role from a token
(`tinderbox.identity`).

Operational actions require scopes on the runtime's own nouns:
    - `runtime.log:read`: inspect all log entries.
    - `runtime.parked:read` / `runtime.parked:write`: list and release parked turns.
    - `runtime.consumers:read` / `runtime.consumers:write`: inspect, retry, and rewind consumers.

There is no separate operator list—any role holding the required scopes can
perform the corresponding operation. The gate (`tinderbox.gate`) resolves a
role's scopes, and the caller passes them in.

Authorization rules live here in the service layer so surfaces remain thin and
forward caller identity and scopes without adding policy of their own.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypedDict

from charter.engine.types import Record
from charter.model.protocol import Protocol

from tinderbox.gate import READ, WRITE, Scopes
from tinderbox.host import Parked, SubmitResult, Turn
from tinderbox.log import Entry
from tinderbox.runtime.consuming import ConsumerStatus, RetryResult, format_set_aside

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime


class UnauthorizedRoleError(PermissionError):
    """Raised when a role does not belong to any protocol in this runtime and cannot act."""


OWNER = "runtime"
"""Namespace prefix for runtime nouns (written `<owner>.<noun>`, e.g., `runtime.log`)."""

NOUNS = frozenset({"log", "parked", "consumers"})
"""Runtime nouns in the form registered with the gate (`Gate.own`)."""

LOG = f"{OWNER}.log"
PARKED = f"{OWNER}.parked"
CONSUMERS = f"{OWNER}.consumers"


class ParkedTurn(TypedDict):
    """Operator view of a parked turn: protocol-qualified role, enactment keys, and last failure."""

    role: str
    keys: dict[str, Any]
    cause: int | None
    error: str
    why: str
    reason: str
    attempts: int


class RoleClient:
    """Facade exposing runtime operations scoped to a single protocol role across active and draining versions."""

    def __init__(
        self,
        runtime: Runtime,
        name: str,
        protocol: Protocol,
        role: str,
        *,
        versions: tuple[Protocol, ...] = (),
        active: bool = True,
    ) -> None:
        self.runtime = runtime
        self.name = name
        """Protocol-qualified role name (e.g., `Refund/support`)."""
        self.protocol = protocol
        self.protocols: tuple[Protocol, ...] = versions if versions else (protocol,)
        """All hosted versions of this protocol carrying `role` (active first, then draining)."""
        self._by_hash: dict[str, Protocol] = {proto.content_hash: proto for proto in self.protocols}
        self._active = active
        self.role = role

    def turns(self, limit: int = 50) -> list[Turn]:
        """Return actionable turns for this role across active and draining versions, up to `limit`.

        Raises:
            ValueError: If `limit` is less than 1.
        """
        if limit < 1:
            raise ValueError("a limit is 1 or more")
        collected: list[Turn] = []
        for proto in self.protocols:
            remaining = limit - len(collected)
            if remaining <= 0:
                break
            collected.extend(self.runtime.host.turns(proto.content_hash, self.role)[:remaining])
        return collected

    def opening(self, seed: Mapping[str, Any] | None = None) -> Turn | None:
        """Return the opening turn that starts a new enactment on the active protocol version, or `None`."""
        if not self._active:
            return None
        return self.runtime.host.opening(self.protocol.content_hash, self.role, seed)

    def record(self, keys: Mapping[str, Any], *, protocol: str | None = None) -> Record | None:
        """Return this role's record for the enactment identified by `keys`, or `None` if absent."""
        if protocol is not None:
            if protocol not in self._by_hash:
                return None
            return self.runtime.host.record(protocol, self.role, keys)
        for proto in self.protocols:
            found = self.runtime.host.record(proto.content_hash, self.role, keys)
            if found is not None:
                return found
        return None

    def keys(self, turn: Turn) -> dict[str, Any]:
        """Return the enactment-identifying entry keys present in `turn`'s record."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        proto = self._by_hash.get(turn["protocol"], self.protocol)
        return {key: held[key] for key in sorted(proto.entry_keys()) if key in held}

    def submit(self, transaction: object, *, by: str, seed: Mapping[str, Any] | None = None) -> SubmitResult:
        """Submit a filled transaction template as this role and return the engine's decision.

        If accepted, the appended log entry records `{"by": by}` in its envelope.

        Raises:
            ValueError: If `transaction` does not match any hosted version of this role's protocol.
        """
        if not isinstance(transaction, Mapping) or transaction.get("protocol") not in self._by_hash:
            raise ValueError(f"a message of '{self.name}' is of protocol '{self.protocol.name}': its 'protocol' is {self.protocol.content_hash}")
        return self.runtime.host.submit(self.role, transaction, seed=seed, envelope={"by": by})

    def can_see(self, entry: Entry) -> bool:
        """Return whether this role may see log entry `entry`.

        Admits entries for messages sent or received by this role in any hosted
        version of its protocol. Excludes other roles, protocol definition
        entries, and parked-turn entries.
        """
        value = entry.value
        if not isinstance(value, Mapping) or value.get("role") != self.role:
            return False
        message = value.get("message")
        return isinstance(message, Mapping) and message.get("protocol") in self._by_hash


class MultiRoleWatcher:
    """Log-watching facade exposing the union of entries visible to multiple protocol roles."""

    def __init__(self, clients: tuple[RoleClient, ...]) -> None:
        self.clients = clients

    def can_see(self, entry: Entry) -> bool:
        """Return whether any bound role may see log entry `entry`."""
        return any(client.can_see(entry) for client in self.clients)


class OperatorClient:
    """Scope-checked operator facade over a `Runtime`.

    Every operational method raises the gate's `PermissionDeniedError` unless `scopes` grants
    permission. `OperatorClient` captures the `scopes` passed at construction; create
    a fresh instance per request so revoked grants take effect immediately.
    """

    def __init__(self, runtime: Runtime, scopes: Scopes) -> None:
        self.runtime = runtime
        self.scopes = scopes

    def can_see(self, entry: Entry) -> bool:
        """Return whether the operator may see log entry `entry`.

        Grants visibility to all entries if `runtime.log:read` is held, and to
        no entries otherwise.
        """
        return self.scopes.allows(READ, LOG)

    def parked(self) -> list[ParkedTurn]:
        """Return currently parked turns in the order they were parked.

        Requires `runtime.parked:read`.
        """
        self.scopes.require(READ, PARKED)
        return [self.format_parked(parked) for parked in self.runtime.parked()]

    def format_parked(self, parked: Parked) -> ParkedTurn:
        """Convert a host `Parked` record to an operator `ParkedTurn` with its protocol-qualified role."""
        return {
            "role": self.runtime.name(parked["protocol"], parked["role"]),
            "keys": parked["keys"],
            "cause": parked["cause"],
            "error": parked["error"],
            "why": parked["why"],
            "reason": parked["reason"],
            "attempts": parked["attempts"],
        }

    def release(self, role: str, keys: Mapping[str, Any], *, protocol: str | None = None) -> bool:
        """Release the parked turn for `role` in enactment `keys` for re-dispatch.

        If the runtime is running, the turn is dispatched immediately. Requires
        `runtime.parked:write`. Pass a protocol content hash in `protocol` to
        restrict the release to one version of `role`.

        Returns:
            `True` if a matching parked turn was released, `False` otherwise.

        Raises:
            UnknownRoleError: If `role` is not registered on the runtime.
        """
        self.scopes.require(WRITE, PARKED)
        return self.runtime.release(role, keys, protocol=protocol)

    async def consumers(self) -> list[ConsumerStatus]:
        """Return all attached consumers in attachment order with their progress and set-aside entries.

        Each entry reports the consumer's next offset, the current log end, and
        any entries the consumer failed to apply. Requires
        `runtime.consumers:read`.
        """
        self.scopes.require(READ, CONSUMERS)
        positions = [(name, await consumer.position()) for name, consumer in self.runtime.consumers().items()]
        # Read log end last so no consumer offset is ever reported ahead of it.
        end = self.runtime.log.end()
        return [{"name": name, "offset": position.offset, "end": end, "set_aside": format_set_aside(position)} for name, position in positions]

    async def retry(self, name: str) -> RetryResult:
        """Retry all set-aside entries for consumer `name`.

        Requires `runtime.consumers:write`.

        Returns:
            A `RetryResult` dict with newly applied offsets and any entries still
            set aside.

        Raises:
            UnknownConsumerError: If no consumer named `name` is attached.
        """
        self.scopes.require(WRITE, CONSUMERS)
        consumer = self.runtime.consumer(name)
        applied = await consumer.retry()
        return {"applied": applied, "set_aside": format_set_aside(await consumer.position())}

    async def rewind(self, name: str, offset: int = 0) -> None:
        """Rewind consumer `name` to replay the log starting from `offset`.

        Rewinding does not delete previously written output; the consumer
        re-applies each entry and overwrites its derived results. Requires
        `runtime.consumers:write`.

        Raises:
            UnknownConsumerError: If no consumer named `name` is attached.
            ValueError: If `offset` is out of range for the log (raised by the consumer).
        """
        self.scopes.require(WRITE, CONSUMERS)
        await self.runtime.consumer(name).rewind(offset)
