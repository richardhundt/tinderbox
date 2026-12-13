"""Per-role memory continuity for ``AgentActor`` (``goldfish`` | ``enactment`` | ``elephant``).

Supports three explicit memory policies configured per role:

- ``goldfish`` (default): stateless fresh context on every protocol turn, built
  solely from ``turn["record"]``.
- ``enactment``: persists Pydantic AI ``message_history`` keyed by
  ``(protocol_hash, role, enactment_keys)`` whenever the actor emits a message
  that expects a protocol reply (``expects_reply``), restores that history when
  the reply arrives, and clears it on terminal messages for the role.
- ``elephant``: persists Pydantic AI ``message_history`` *across enactments*
  keyed by ``(protocol_hash, role, session_id)`` (default ``"default"`` or
  extracted from a configured enactment binding via ``session_field``), with
  optional turn-aligned sliding-window trimming (``max_history_messages``) and
  a pluggable ``compactor`` callback for bounded long-horizon memory.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from charter.model.protocol import Adornment, Protocol
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelRequest, UserPromptPart

from tinderbox.actors.model import TurnContext

logger = logging.getLogger(__name__)

MemoryMode = Literal["goldfish", "enactment", "elephant"]
Compactor = Callable[[Sequence[ModelMessage], TurnContext], Awaitable[Sequence[ModelMessage]] | Sequence[ModelMessage]]


def _short_role(role: str) -> str:
    return role.rsplit("/", 1)[-1] if "/" in role else role


def expects_reply(protocol: Protocol, role: str, sent_message: str) -> bool:
    """Return whether *role* may receive a protocol reply causally dependent on *sent_message*.

    Checks purely from *protocol*'s message signatures whether any message
    addressed to *role* reads (``in``) at least one parameter produced (``out``)
    by *sent_message*.
    """
    short = _short_role(role)
    sent_def = next((m for m in protocol.messages if m.name == sent_message and m.sender == short), None)
    if sent_def is None:
        return False
    produced = {p.name for p in sent_def.parameters if p.adornment == Adornment.OUT}
    if not produced:
        return False
    for msg in protocol.messages:
        if msg.receiver != short:
            continue
        read_params = {p.name for p in msg.parameters if p.adornment == Adornment.IN}
        if produced & read_params:
            return True
    return False


def trim_history_window(messages: Sequence[ModelMessage], max_messages: int | None) -> list[ModelMessage]:
    """Keep at most *max_messages* trailing messages, aligned to a clean user-prompt boundary.

    Never starts a returned slice on a ``ModelResponse`` or an orphaned
    ``ToolReturnPart``-only ``ModelRequest``, preventing provider schema errors
    when trimming long tool-calling histories.
    """
    kept = list(messages)
    if max_messages is None or max_messages <= 0 or len(kept) <= max_messages:
        return kept
    # Find all indices that begin a fresh user turn (a ModelRequest carrying a UserPromptPart).
    turn_starts = [
        idx
        for idx, msg in enumerate(kept)
        if isinstance(msg, ModelRequest) and any(isinstance(part, UserPromptPart) for part in msg.parts)
    ]
    if not turn_starts:
        return kept[-max_messages:]
    cutoff = len(kept) - max_messages
    # Pick the earliest turn start at or after cutoff; if none exists, keep the last full turn.
    chosen = next((idx for idx in turn_starts if idx >= cutoff), turn_starts[-1])
    return kept[chosen:]


class MemoryStore:
    """Persistence backend for Pydantic AI ``message_history`` across turns and enactments.

    When *directory* is provided, histories are stored atomically as JSON files
    so resumable actors survive process restarts; when ``None``, histories are
    kept in memory.
    """

    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory
        self._mem: dict[str, bytes] = {}
        if self._directory is not None:
            self._directory.mkdir(parents=True, exist_ok=True)

    @property
    def directory(self) -> Path | None:
        """Disk directory backing this store, or ``None`` if in-memory."""
        return self._directory

    @staticmethod
    def enactment_key(protocol_hash: str, role: str, keys: Mapping[str, Any]) -> str:
        """Return a stable digest identifying one actor's session within a single enactment."""
        payload = json.dumps(
            {"scope": "enactment", "protocol": protocol_hash, "role": _short_role(role), "keys": dict(keys)},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def session_key(protocol_hash: str, role: str, session_id: str = "default") -> str:
        """Return a stable digest identifying one actor's cross-enactment ``elephant`` session."""
        payload = json.dumps(
            {"scope": "elephant", "protocol": protocol_hash, "role": _short_role(role), "session": session_id},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _path(self, key: str) -> Path:
        assert self._directory is not None
        return self._directory / f"{key}.json"

    def load(self, key: str) -> list[ModelMessage]:
        """Load saved ``message_history`` for *key*, or ``[]`` if none exists."""
        raw: bytes | None
        if self._directory is not None:
            path = self._path(key)
            if not path.is_file():
                return []
            try:
                raw = path.read_bytes()
            except OSError as exc:
                logger.warning("failed reading agent memory %s: %s", path, exc)
                return []
        else:
            raw = self._mem.get(key)
            if raw is None:
                return []
        try:
            return list(ModelMessagesTypeAdapter.validate_json(raw))
        except Exception as exc:
            logger.warning("corrupt agent memory for %s; starting fresh: %s", key[:12], exc)
            self.clear(key)
            return []

    def save(self, key: str, messages: Sequence[ModelMessage]) -> None:
        """Persist *messages* atomically under *key*."""
        if not messages:
            return
        raw = ModelMessagesTypeAdapter.dump_json(list(messages))
        if self._directory is not None:
            self._directory.mkdir(parents=True, exist_ok=True)
            path = self._path(key)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_bytes(raw)
            tmp.replace(path)
        else:
            self._mem[key] = raw

    def clear(self, key: str) -> None:
        """Remove any saved ``message_history`` for *key*."""
        self._mem.pop(key, None)
        if self._directory is not None:
            path = self._path(key)
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("failed clearing agent memory %s: %s", path, exc)
