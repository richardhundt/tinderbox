"""HTML form rendering and submission parsing for human-driven roles."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from html import escape
from typing import Any

from flint.adapters.schemas import Schemas
from flint.engine.types import Template, Transaction
from flint.model.protocol import Protocol

from tinderbox.actors.turns import checked, kind, nullable, template_of

_WHOLE = re.compile(r"-?[0-9]+")
_NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?")


def _shape(schema: Mapping[str, Any]) -> str:
    """Return the HTML input kind for ``schema``: ``choice``, ``boolean``, ``integer``, ``number``, ``date``, ``text``, or ``json``."""
    if "enum" in schema:
        return "choice"
    kinds = schema.get("type")
    named = [name for name in (kinds if isinstance(kinds, list) else [kinds]) if name not in ("null", None)]
    if len(named) != 1 or named[0] in ("array", "object"):
        return "json"
    if named[0] == "string":
        return "date" if schema.get("x-type") == "Date" else "text"
    return str(named[0])


def _shown(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _input(name: str, schema: Mapping[str, Any]) -> str:
    """Render the HTML form input element for outgoing parameter ``name``."""
    field = escape(f"out.{name}", quote=True)
    shape, can_be_null = _shape(schema), nullable(schema)
    # A String can be empty, so its input is not required.  Each other value that cannot be null is.
    plain = shape == "text" and "x-type" not in schema
    required = "" if can_be_null or plain else " required"
    hint = escape(kind(schema), quote=True)
    if shape == "choice" or (shape == "boolean" and can_be_null):
        values = [value for value in schema.get("enum", [True, False]) if value is not None]
        options = ['<option value=""></option>'] if can_be_null else []
        options += [f'<option value="{escape(_option(value), quote=True)}">{escape(_option(value))}</option>' for value in values]
        return f'<select name="{field}" title="{hint}"{required}>{"".join(options)}</select>'
    if shape == "boolean":
        return f'<input type="checkbox" name="{field}" value="true" title="{hint}">'
    if shape == "json":
        return f'<textarea name="{field}" title="{hint}" placeholder="JSON"{required}></textarea>'
    kinds = {"integer": 'type="number" step="1"', "number": 'type="number" step="any"', "date": 'type="date"', "text": 'type="text"'}
    return f'<input {kinds[shape]} name="{field}" title="{hint}"{required}>'


def _option(value: Any) -> str:
    return "true" if value is True else "false" if value is False else str(value)


def _one(protocol: Protocol, schemas: Schemas, template: Template, action: str, instruction: str | None) -> str:
    properties = schemas.supply(template)["properties"]
    lines = [f'<form method="post" action="{escape(action, quote=True)}">', f"<h3>{escape(template['message'])}</h3>"]
    if instruction is not None:
        lines.append(f"<p>{escape(instruction)}</p>")
    lines.append(f'<input type="hidden" name="message" value="{escape(template["message"], quote=True)}">')
    lines.append(f'<input type="hidden" name="keys" value="{escape(json.dumps(template["keys"], ensure_ascii=False, sort_keys=True), quote=True)}">')
    known = {**template["keys"], **template["in"]}
    if len(known) > 0:
        lines.append("<dl>" + "".join(f"<dt>{escape(name)}</dt><dd>{escape(_shown(known[name]))}</dd>" for name in sorted(known)) + "</dl>")
    for name in template["supply"]:
        lines.append(f"<p><label>{escape(name)} {_input(name, properties[name])}</label> <small>{escape(kind(properties[name]))}</small></p>")
    lines.append(f"<p><button type=\"submit\">Send {escape(template['message'])}</button></p>")
    lines.append("</form>")
    return "\n".join(lines)


def form(protocol: Protocol, turn: object, *, action: str = "", instructions: Mapping[str, str] | None = None) -> str:
    """Render ``turn`` as HTML containing one ``<form>`` per available message.

    Each form displays the message's keys and read-only ``in`` parameters,
    renders typed inputs for each ``supply`` parameter, and posts to
    ``action``. Output contains plain semantic HTML with no inline scripts
    or styles.

    Args:
        protocol: Flint protocol definition for the turn.
        turn: Turn payload to validate and render.
        action: Target URL for each form's ``action`` attribute.
        instructions: Optional mapping from message name to descriptive text.

    Returns:
        An HTML ``<section class="turn">`` string.
    """
    turn = checked(protocol, turn)
    schemas = Schemas(protocol)
    forms = [
        _one(protocol, schemas, template, action, None if instructions is None else instructions.get(template["message"]))
        for template in turn["templates"]
    ]
    return '<section class="turn">\n' + "\n".join(forms) + "\n</section>"


def _value(schema: Mapping[str, Any], fields: Mapping[str, str], field: str) -> Any:
    """Parse the posted string value for ``field`` according to ``schema``.

    Unparseable input is returned as the raw string so the engine can report
    the type error.
    """
    shape, can_be_null = _shape(schema), nullable(schema)
    if shape == "boolean" and not can_be_null:
        return field in fields
    raw = fields.get(field, "")
    if raw == "" and can_be_null:
        return None
    if shape == "boolean" or (shape == "choice" and all(isinstance(value, bool) for value in schema["enum"] if value is not None)):
        return {"true": True, "false": False}.get(raw, raw)
    if shape == "integer" and _WHOLE.fullmatch(raw):
        return int(raw)
    if shape == "number" and _NUMBER.fullmatch(raw):
        return float(raw)
    if shape == "json":
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def transaction(protocol: Protocol, turn: object, fields: Mapping[str, str]) -> Transaction:
    """Convert posted form ``fields`` for one message of ``turn`` into a ``Transaction``.

    Uses the message name and keys from the matching turn template rather than
    trusting the posted values directly. Value validity is left to the engine.

    Args:
        protocol: Flint protocol definition for the turn.
        turn: Turn payload to validate against.
        fields: Mapping of posted HTML form field names to string values.

    Returns:
        A ``Transaction`` dict ready for engine validation.

    Raises:
        ValueError: If ``turn`` is invalid or ``fields`` do not match any
            message template and key set available in ``turn``.
    """
    turn = checked(protocol, turn)
    try:
        keys = json.loads(fields.get("keys", ""))
    except ValueError:
        keys = None
    template = template_of(turn, fields.get("message"), keys)
    if template is None:
        raise ValueError("the form is not of this turn: the role cannot send that message with those keys now")
    properties = Schemas(protocol).supply(template)["properties"]
    out = {name: _value(properties[name], fields, f"out.{name}") for name in template["supply"]}
    return {"protocol": template["protocol"], "message": template["message"], "keys": dict(template["keys"]), "out": out}
