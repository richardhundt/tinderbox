"""Bi-directional concise graph document loader and exporter.

Compiles a concise, ontology-agnostic YAML/JSON graph document directly into
Tinderbox's native ``list[Change]`` mutations (``Put``/``Merge`` + ``Join``)
for atomic application via ``Knowledge.apply(...)``, and exports any scoped
subgraph back to the same canonical document shape::

    scope: global
    tier: gold
    entities:
      Order:
        O-1:
          price: "89.90"
          $links:
            placed_by: C-1

Raw ``list[Change]`` documents (``- op: put ...``) are also accepted directly by
:func:`compile_document`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import TypeAdapter

from tinderbox.knowledge.base import Knowledge
from tinderbox.knowledge.model import (
    AuthorityTier,
    Change,
    Entity,
    Grounding,
    Join,
    Link,
    Merge,
    NotFoundError,
    Put,
    Ref,
    validate_scope,
)
from tinderbox.knowledge.ontology import Ontology, SchemaViolationError
from tinderbox.knowledge.query import parse_query_params

_TOP_LEVEL_KEYS = frozenset({"scope", "tier", "valid_to", "authored_by", "grounding", "entities", "links"})
_ENTITY_META_KEYS = frozenset({"$scope", "$tier", "$valid_to", "$authored_by", "$grounding", "$links"})
_CHANGES_ADAPTER = TypeAdapter(list[Change])


def _rel_target_map(ontology: Ontology) -> dict[tuple[str, str], list[str]]:
    targets: dict[tuple[str, str], list[str]] = {}
    for rel in ontology.relationships:
        bucket = targets.setdefault((rel.source, rel.type), [])
        if rel.target not in bucket:
            bucket.append(rel.target)
    return targets


def _resolve_target(
    source_type: str,
    rel_type: str,
    raw_target: Any,
    rel_targets: dict[tuple[str, str], list[str]],
) -> Ref:
    if isinstance(raw_target, dict):
        if set(raw_target.keys()) != {"type", "id"}:
            raise ValueError(
                f"link target on {source_type}.{rel_type} must have exact keys 'type' and 'id', got {sorted(raw_target.keys())}"
            )
        return Ref(type=str(raw_target["type"]), id=str(raw_target["id"]))
    if isinstance(raw_target, bool) or not isinstance(raw_target, (str, int)):
        raise ValueError(f"link target on {source_type}.{rel_type} must be a string, integer, or {{type, id}} mapping")
    allowed = rel_targets.get((source_type, rel_type))
    if not allowed:
        raise SchemaViolationError(f"'{source_type}' has no outgoing relationship '{rel_type}' in the ontology")
    if len(allowed) > 1:
        raise ValueError(
            f"relationship '{rel_type}' from '{source_type}' allows multiple target types "
            f"({', '.join(sorted(allowed))}); write {{type, id}} explicitly"
        )
    return Ref(type=allowed[0], id=str(raw_target))


def _coerce_identity(raw_id: Any, identity_type: str, type_label: str) -> str | int:
    if identity_type == "integer":
        if isinstance(raw_id, bool):
            raise ValueError(f"identity for '{type_label}' must be an integer, not bool")
        if isinstance(raw_id, int):
            return raw_id
        if isinstance(raw_id, str):
            try:
                return int(raw_id)
            except ValueError as error:
                raise ValueError(f"identity {raw_id!r} for '{type_label}' is not an integer") from error
        raise ValueError(f"identity for '{type_label}' must be an integer, got {type(raw_id).__name__}")
    if isinstance(raw_id, bool) or not isinstance(raw_id, (str, int)):
        raise ValueError(f"identity for '{type_label}' must be a string, got {type(raw_id).__name__}")
    return str(raw_id)


def _validate_optional_scope(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"scope must be a string, got {type(raw).__name__}")
    return validate_scope(raw)


def _parse_grounding(raw: Any) -> Grounding | str | None:
    if raw is None or isinstance(raw, (str, Grounding)):
        return raw
    if isinstance(raw, dict):
        return Grounding.model_validate(raw)
    raise ValueError(f"grounding must be a string or mapping, got {type(raw).__name__}")


def compile_document(
    data: Any,
    ontology: Ontology,
    *,
    mode: Literal["put", "merge"] = "put",
) -> list[Change]:
    """Compile a concise graph document (or raw ``list[Change]``) into validated ``Change`` mutations.

    Entities are emitted before links so forward and cross-type references within
    the same document commit cleanly in one ``Knowledge.apply(...)`` transaction.

    Raises:
        ValueError: If the document structure, metadata keys, or polymorphic links are invalid.
        SchemaViolationError: If an entity type or outgoing relationship is absent from *ontology*.
    """
    if mode not in ("put", "merge"):
        raise ValueError(f"mode must be 'put' or 'merge', got {mode!r}")
    if isinstance(data, list):
        return _CHANGES_ADAPTER.validate_python(data)
    if not isinstance(data, dict):
        raise ValueError(f"expected a graph document mapping or list of changes, got {type(data).__name__}")

    unknown_top = set(data.keys()) - _TOP_LEVEL_KEYS
    if unknown_top:
        raise ValueError(f"unknown top-level key(s) in graph document: {', '.join(sorted(unknown_top))}")

    default_scope = _validate_optional_scope(data.get("scope"))
    default_tier: AuthorityTier | None = data.get("tier")
    default_valid_to: str | None = data.get("valid_to")
    default_authored_by: str | None = data.get("authored_by")
    default_grounding = _parse_grounding(data.get("grounding"))

    rel_targets = _rel_target_map(ontology)
    entity_changes: list[Change] = []
    link_changes: list[Change] = []
    change_cls = Put if mode == "put" else Merge

    raw_entities = data.get("entities")
    if raw_entities is not None:
        if not isinstance(raw_entities, dict):
            raise ValueError("'entities' must be a mapping of entity type -> entries")
        for type_label, entries in raw_entities.items():
            et = ontology.entity_type(str(type_label))
            id_prop = et.identity
            items: list[tuple[Any | None, Any]]
            if isinstance(entries, dict):
                items = list(entries.items())
            elif isinstance(entries, list):
                items = [(None, row) for row in entries]
            else:
                raise ValueError(
                    f"entities['{et.label}'] must be a mapping keyed by '{id_prop.name}' or a list of entity mappings"
                )

            for key_id, raw_body in items:
                if raw_body is None:
                    body: dict[str, Any] = {}
                elif isinstance(raw_body, dict):
                    body = dict(raw_body)
                else:
                    raise ValueError(f"each entry under entities['{et.label}'] must be a mapping")

                for k in body:
                    if isinstance(k, str) and k.startswith("$") and k not in _ENTITY_META_KEYS:
                        raise ValueError(f"unknown metadata key '{k}' on '{et.label}'")

                ent_scope = _validate_optional_scope(body.pop("$scope", default_scope))
                ent_tier: AuthorityTier | None = body.pop("$tier", default_tier)
                ent_valid_to: str | None = body.pop("$valid_to", default_valid_to)
                ent_authored_by: str | None = body.pop("$authored_by", default_authored_by)
                raw_grounding = body.pop("$grounding", None)
                ent_grounding = _parse_grounding(raw_grounding) if raw_grounding is not None else default_grounding
                raw_links = body.pop("$links", None)

                if key_id is not None:
                    coerced_id = _coerce_identity(key_id, id_prop.type, et.label)
                    if id_prop.name in body and body[id_prop.name] is not None:
                        body_id = _coerce_identity(body[id_prop.name], id_prop.type, et.label)
                        if str(body_id) != str(coerced_id):
                            raise ValueError(
                                f"identity mismatch on '{et.label}': mapping key is '{coerced_id}' "
                                f"but '{id_prop.name}' is '{body_id}'"
                            )
                    body[id_prop.name] = coerced_id
                    entity_id_str = str(coerced_id)
                else:
                    if id_prop.name not in body or body[id_prop.name] is None:
                        raise ValueError(f"entity under '{et.label}' is missing identity property '{id_prop.name}'")
                    coerced_id = _coerce_identity(body[id_prop.name], id_prop.type, et.label)
                    body[id_prop.name] = coerced_id
                    entity_id_str = str(coerced_id)

                entity_changes.append(
                    change_cls(
                        type=et.label,
                        properties=body,
                        scope=ent_scope,
                        tier=ent_tier,
                        valid_to=ent_valid_to,
                        authored_by=ent_authored_by,
                        grounding=ent_grounding,
                    )
                )

                if raw_links is not None:
                    if not isinstance(raw_links, dict):
                        raise ValueError(f"$links on {et.label} '{entity_id_str}' must be a mapping of relationship -> target(s)")
                    source_ref = Ref(type=et.label, id=entity_id_str)
                    for rel_type, target_spec in raw_links.items():
                        target_list = target_spec if isinstance(target_spec, list) else [target_spec]
                        for raw_target in target_list:
                            target_ref = _resolve_target(et.label, str(rel_type), raw_target, rel_targets)
                            link_changes.append(Join(source=source_ref, type=str(rel_type), target=target_ref))

    raw_top_links = data.get("links")
    if raw_top_links is not None:
        if not isinstance(raw_top_links, list):
            raise ValueError("'links' must be a list of {source, type, target} mappings")
        for raw_link in raw_top_links:
            parsed = Link.model_validate(raw_link)
            link_changes.append(Join(source=parsed.source, type=parsed.type, target=parsed.target))

    return [*entity_changes, *link_changes]


async def _find_all_entities(
    knowledge: Knowledge,
    type_label: str,
    *,
    scopes: Sequence[str] | None,
) -> list[Entity]:
    found: list[Entity] = []
    offset = 0
    page_size = 100
    while True:
        page = await knowledge.find(
            type_label,
            parse_query_params({"limit": str(page_size), "offset": str(offset)}),
            scopes=scopes,
        )
        found.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    return found


async def export_document(
    knowledge: Knowledge,
    *,
    scopes: Sequence[str] | None = None,
    types: Sequence[str] | None = None,
    include_tier: bool = True,
) -> dict[str, Any]:
    """Export entities and outgoing links from *knowledge* as a canonical concise graph document.

    The returned mapping compiles back via :func:`compile_document` losslessly.
    Paginates through ``knowledge.find`` so it works over any ``Knowledge``
    implementation (including ``GatedKnowledge``) and arbitrarily large graphs.
    """
    ontology = knowledge.ontology
    if types is not None:
        selected_types = [ontology.entity_type(label) for label in types]
    else:
        selected_types = list(ontology.entity_types)

    rel_targets = _rel_target_map(ontology)
    collected: list[tuple[Entity, AuthorityTier | None, list[Link]]] = []

    for et in selected_types:
        entities = await _find_all_entities(knowledge, et.label, scopes=scopes)
        for ent in sorted(entities, key=lambda one: one.id):
            tier: AuthorityTier | None = None
            if include_tier:
                try:
                    tier = (await knowledge.at(ent.type, ent.id)).tier
                except NotFoundError:
                    tier = None
            outgoing = await knowledge.links(source=ent.ref)
            outgoing_sorted = sorted(outgoing, key=lambda lnk: (lnk.type, lnk.target.type, lnk.target.id))
            collected.append((ent, tier, outgoing_sorted))

    if not collected:
        doc: dict[str, Any] = {}
        if scopes is not None and len(scopes) == 1:
            doc["scope"] = validate_scope(scopes[0])
        doc["entities"] = {}
        return doc

    unique_scopes = {ent.scope for ent, _, _ in collected}
    common_scope: str | None = next(iter(unique_scopes)) if len(unique_scopes) == 1 else None

    unique_tiers = {tier for _, tier, _ in collected if tier is not None}
    common_tier: AuthorityTier | None = (
        next(iter(unique_tiers))
        if include_tier and len(unique_tiers) == 1 and all(t is not None for _, t, _ in collected)
        else None
    )

    doc = {}
    if common_scope is not None:
        doc["scope"] = common_scope
    if common_tier is not None:
        doc["tier"] = common_tier

    entities_section: dict[str, dict[str, dict[str, Any]]] = {}
    for ent, tier, outgoing in collected:
        et = ontology.entity_type(ent.type)
        id_name = et.identity.name
        body: dict[str, Any] = {k: v for k, v in ent.properties.items() if k != id_name}

        if common_scope is None:
            body["$scope"] = ent.scope
        if include_tier and tier is not None and common_tier is None and tier != et.default_tier:
            body["$tier"] = tier

        if outgoing:
            grouped: dict[str, list[Any]] = {}
            for lnk in outgoing:
                allowed = rel_targets.get((ent.type, lnk.type), [])
                encoded: Any = (
                    lnk.target.id
                    if len(allowed) == 1 and allowed[0] == lnk.target.type
                    else {"type": lnk.target.type, "id": lnk.target.id}
                )
                grouped.setdefault(lnk.type, []).append(encoded)
            body["$links"] = {
                rel_type: targets[0] if len(targets) == 1 else targets
                for rel_type, targets in grouped.items()
            }

        entities_section.setdefault(ent.type, {})[ent.id] = body

    doc["entities"] = entities_section
    return doc
