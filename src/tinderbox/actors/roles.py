"""Peer role cards, protocol-scoped ``RoleDirectory``, and ``PeerDirectoryCapability``.

Gives any Charter role a peer-facing description (``role_card``) configured in
deployment YAML (analogous to tool docstrings), while keeping the protocol
layer (``.charter``) purely about message structure and formal safety/liveness.

At runtime, ``PeerDirectoryCapability`` inspects the *currently enabled*
outgoing message templates on each turn, looks up only those recipient roles in
``RoleDirectory``, and injects a concise ``Peer Roles You Can Message`` section
into the turn's opening request.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from charter.engine.types import Template
from charter.model.protocol import Protocol
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestContext


@dataclass(frozen=True)
class RoleCard:
    """Peer-facing description of a protocol role, shown to roles that can message it."""

    summary: str
    """What this peer role owns and what capabilities/tools it holds."""
    when_to_message: str = ""
    """Guidance on when a peer should message/escalate to this role vs. decide locally."""
    read_only: bool | None = None
    """Optional posture indicator (``True`` = read-only, ``False`` = mutating)."""

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "when_to_message": self.when_to_message,
            "read_only": self.read_only,
        }


def coerce_role_card(raw: RoleCard | str | Mapping[str, Any] | None) -> RoleCard | None:
    """Normalize a YAML ``role_card`` value (string shorthand, mapping, or ``RoleCard``)."""
    if raw is None:
        return None
    if isinstance(raw, RoleCard):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        return RoleCard(summary=text) if text else None
    if isinstance(raw, Mapping):
        allowed = {"summary", "when_to_message", "read_only"}
        extra = set(raw) - allowed
        if extra:
            raise ValueError(f"Unknown RoleCard field(s): {', '.join(sorted(extra))}")
        summary = raw.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("RoleCard.summary must be a non-empty string")
        when = raw.get("when_to_message", "")
        if not isinstance(when, str):
            raise ValueError("RoleCard.when_to_message must be a string")
        ro = raw.get("read_only")
        if ro is not None and not isinstance(ro, bool):
            raise ValueError("RoleCard.read_only must be a boolean or None")
        return RoleCard(summary=summary, when_to_message=when, read_only=ro)
    raise TypeError(f"Unsupported role_card value: {type(raw).__name__}")


def _short_role(role: str) -> str:
    return role.rsplit("/", 1)[-1] if "/" in role else role


class RoleDirectory:
    """Registry holding peer-facing ``RoleCard`` entries by protocol-qualified role."""

    def __init__(self, initial: Mapping[str, RoleCard] | None = None) -> None:
        self._cards: dict[str, RoleCard] = dict(initial) if initial else {}

    def register(self, role: str, card: RoleCard | str | Mapping[str, Any] | None) -> None:
        """Register or update *role*'s peer-facing ``RoleCard``."""
        normalized = coerce_role_card(card)
        if normalized is not None:
            self._cards[role] = normalized

    def get(self, role: str) -> RoleCard | None:
        """Return the ``RoleCard`` for protocol-qualified *role*, if registered."""
        return self._cards.get(role)

    def all_cards(self) -> dict[str, RoleCard]:
        """Return a snapshot of all registered role cards."""
        return dict(self._cards)

    def peer_cards_for(
        self,
        protocol: Protocol,
        role: str,
        templates: Sequence[Template] | None = None,
    ) -> list[tuple[str, tuple[str, ...], RoleCard]]:
        """Return ``(qualified_peer_role, message_names, card)`` reachable from *role*.

        When *templates* is provided, only peers reachable via currently enabled
        outgoing message templates on this turn are returned.  When *templates* is
        ``None``, all peers reachable via any outgoing message of *role* in
        *protocol* are returned (used for canonical ``harness_hash`` calculation).
        """
        short = _short_role(role)
        enabled_names: set[str] | None = (
            {str(t["message"]) for t in templates if isinstance(t, Mapping) and "message" in t}
            if templates is not None
            else None
        )
        by_peer: dict[str, list[str]] = {}
        for msg in protocol.messages:
            if msg.sender != short:
                continue
            if enabled_names is not None and msg.name not in enabled_names:
                continue
            if msg.receiver == short:
                continue
            qualified = f"{protocol.name}/{msg.receiver}"
            if qualified not in self._cards:
                continue
            by_peer.setdefault(qualified, []).append(msg.name)
        return [
            (qualified, tuple(sorted(set(by_peer[qualified]))), self._cards[qualified])
            for qualified in sorted(by_peer)
        ]

    def render_peers(
        self,
        protocol: Protocol,
        role: str,
        templates: Sequence[Template],
    ) -> str:
        """Render a concise prompt block describing peers reachable on the current turn."""
        peers = self.peer_cards_for(protocol, role, templates)
        if not peers:
            return ""
        lines = ["## Peer Roles You Can Message"]
        for qualified, messages, card in peers:
            via = ", ".join(f"`{m}`" for m in messages)
            posture = ""
            if card.read_only is True:
                posture = " [read-only]"
            elif card.read_only is False:
                posture = " [mutating]"
            lines.append(f"- **`{qualified}`**{posture} (via {via}): {card.summary}")
            if card.when_to_message:
                lines.append(f"  - *When to message:* {card.when_to_message}")
        return "\n".join(lines)

    def fingerprint_for(self, protocol: Protocol, role: str) -> str:
        """Return a stable SHA-256 digest of *role*'s own card and reachable peer cards."""
        own = self._cards.get(role)
        peers = self.peer_cards_for(protocol, role, templates=None)
        payload = {
            "own": own.canonical_dict() if own is not None else None,
            "peers": [
                {"role": q, "messages": list(msgs), "card": card.canonical_dict()}
                for q, msgs, card in peers
            ],
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return f"roles:sha256:{hashlib.sha256(raw).hexdigest()}"


class PeerDirectoryCapability(AbstractCapability[Any]):
    """Injects protocol-reachable peer ``RoleCard`` descriptions on each turn's opening request."""

    def __init__(self, directory: RoleDirectory) -> None:
        self._directory = directory

    async def before_model_request(
        self,
        ctx: RunContext[Any],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        if request_context.model_request_parameters.output_object is not None:
            return request_context
        if ctx.usage.requests != 0 or not request_context.messages:
            return request_context
        deps = getattr(ctx, "deps", None)
        protocol = getattr(deps, "protocol", None)
        turn = getattr(deps, "turn", None)
        role = turn.get("role") if isinstance(turn, Mapping) else None
        if protocol is None or not isinstance(turn, Mapping) or not isinstance(role, str):
            return request_context
        templates = turn.get("templates") or ()
        block = self._directory.render_peers(protocol, role, templates)
        if not block:
            return request_context
        messages = list(request_context.messages)
        last = messages[-1]
        if isinstance(last, ModelRequest):
            messages[-1] = replace(last, parts=[*last.parts, UserPromptPart(content=block)])
        else:
            messages.append(ModelRequest(parts=[UserPromptPart(content=block)]))
        return replace(request_context, messages=messages)
