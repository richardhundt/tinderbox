"""Per-role memory continuity for ``AgentActor`` (``goldfish`` | ``enactment`` | ``elephant``).

Supports three explicit memory policies configured per role:

- ``goldfish`` (default): stateless fresh context on every protocol turn, built
  solely from ``turn["record"]``.
- ``enactment``: persists Pydantic AI ``message_history`` keyed by
  ``(protocol_hash, role, enactment_keys)`` while the role can still continue
  participating in the enactment (``can_continue_enactment`` — whether via
  immediately enabled outgoing messages or future incoming messages), restores
  that history on subsequent turns, and clears it once no further outgoing
  messages are possible for the role.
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

from charter.engine import Engine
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


def enactment_keys(protocol: Protocol, record: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return bound enactment entry-key values from *record* (``entry`` and ``seed``).

    Returns ``None`` if any entry key declared by *protocol* is not yet bound in
    *record* (for example, on an enactment-initiating turn before the entry keys
    are minted).
    """
    entry_names = protocol.entry_keys()
    entry = record.get("entry") if isinstance(record.get("entry"), Mapping) else {}
    seed = record.get("seed") if isinstance(record.get("seed"), Mapping) else {}
    keys: dict[str, Any] = {}
    for name in entry_names:
        if name in entry:
            keys[name] = entry[name]
        elif name in seed:
            keys[name] = seed[name]
        else:
            return None
    return keys


def _record_known_params(record: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """Return ``(root_known, all_known)`` parameter names bound in *record*.

    ``root_known`` contains parameters bound at the enactment root (``seed``,
    ``entry``, and root cells with empty ``keys``), which are permanently bound
    for the entire enactment. ``all_known`` additionally includes sub-key and
    cell-scoped parameters bound on any cell.
    """
    root_known: set[str] = set()
    all_known: set[str] = set()
    seed = record.get("seed")
    if isinstance(seed, Mapping):
        root_known.update(seed.keys())
        all_known.update(seed.keys())
    entry = record.get("entry")
    if isinstance(entry, Mapping):
        root_known.update(entry.keys())
        all_known.update(entry.keys())
    cells = record.get("cells")
    if isinstance(cells, Sequence):
        for cell in cells:
            if not isinstance(cell, Mapping):
                continue
            cell_keys = cell.get("keys")
            values = cell.get("values")
            is_root = not cell_keys
            if isinstance(cell_keys, Mapping):
                all_known.update(cell_keys.keys())
            if isinstance(values, Mapping):
                all_known.update(values.keys())
                if is_root:
                    root_known.update(values.keys())
    return root_known, all_known


def can_continue_enactment(
    protocol: Protocol,
    role: str,
    record: Mapping[str, Any],
    *,
    engine: Engine | None = None,
) -> bool:
    """Return whether *role* can still participate further in the enactment from *record*.

    Checks two ways *role* may receive another turn after updating its local
    enactment record:

    1. **Immediate participation:** *role* already has at least one enabled
       outgoing message in *record* (for example, after a one-way notification
       or multi-step self-continuation).
    2. **Future participation:** *role* has at least one outgoing message that
       is not permanently blocked at the enactment root (no ``out`` or ``nil``
       parameter already bound at the root) and whose remaining required inputs
       (or a fresh non-entry sub-key) can still arrive via incoming messages
       addressed to *role*.
    """
    short = _short_role(role)
    eng = engine if engine is not None else Engine(protocol)
    if eng.enabled(record, short):
        return True

    root_known, all_known = _record_known_params(record)
    entry_names = set(protocol.entry_keys())
    sub_keys = {p.name for p in protocol.key_parameters()} - entry_names

    receivable: set[str] = set()
    for msg in protocol.messages:
        if msg.receiver != short:
            continue
        for param in msg.parameters:
            if param.adornment in (Adornment.IN, Adornment.OUT):
                receivable.add(param.name)

    for msg in protocol.messages:
        if msg.sender != short:
            continue
        out_params = {p.name for p in msg.parameters if p.adornment == Adornment.OUT}
        nil_params = {p.name for p in msg.parameters if p.adornment == Adornment.NIL}
        if (out_params & root_known) or (nil_params & root_known):
            continue
        in_params = {p.name for p in msg.parameters if p.adornment == Adornment.IN}
        missing_in = in_params - all_known
        if missing_in:
            if missing_in <= receivable:
                return True
        elif in_params & sub_keys & receivable:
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
