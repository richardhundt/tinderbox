"""Jinja prompt templates for LLM- and decision-model-backed actors.

Each prompt is a Jinja template paired with a same-named method on ``Prompts``.
Deployments can override any template without modifying Tinderbox source::

    Prompts(templates={"decide": "Decide now. ..."})  # inline template string
    Prompts(directory="deploy/prompts")               # directory containing decide.jinja
    class CustomPrompts(Prompts): ...                 # method override

Any template not overridden falls back to the defaults in ``templates/``
adjacent to this module. See ``TurnContext.variables`` for the variables
available in templates.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import BaseLoader, ChoiceLoader, DictLoader, Environment, FileSystemLoader, StrictUndefined

if TYPE_CHECKING:
    from tinderbox.actors.model import Offer, Supply, TurnContext

DEFAULTS = Path(__file__).parent / "templates"
"""Directory containing Tinderbox's built-in Jinja prompt templates."""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class Prompts:
    """Renders Jinja prompt templates for a deployment.

    Uses ``StrictUndefined`` so referencing an unknown variable raises a Jinja
    error instead of silently rendering an empty string.

    Args:
        directory: Optional directory containing ``<name>.jinja`` overrides.
        templates: Optional mapping of template names (from ``NAMES``) to
            inline Jinja template strings. Takes precedence over ``directory``.

    Raises:
        ValueError: If ``templates`` contains an unknown template name or
            ``directory`` does not exist.
    """

    NAMES = ("instructions", "turn", "work", "decide", "closed", "refused", "state", "choose", "value")
    """Supported template names, each corresponding to a ``<name>.jinja`` file."""

    def __init__(self, *, directory: str | Path | None = None, templates: Mapping[str, str] | None = None) -> None:
        unknown = sorted(set(templates or {}) - set(self.NAMES))
        if len(unknown) > 0:
            raise ValueError(f"there is no template {unknown[0]!r}; the templates are {', '.join(self.NAMES)}")
        loaders: list[BaseLoader] = []
        if templates:
            loaders.append(DictLoader({f"{name}.jinja": text for name, text in templates.items()}))
        if directory is not None:
            if not Path(directory).is_dir():
                raise ValueError(f"the folder of templates {str(directory)!r} is not there")
            loaders.append(FileSystemLoader(str(directory)))
        loaders.append(FileSystemLoader(str(DEFAULTS)))
        self.environment = Environment(loader=ChoiceLoader(loaders), undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True, autoescape=False)
        self.environment.filters["json"] = _json

    def render(self, name: str, context: TurnContext, **more: Any) -> str:
        """Render template ``name`` with ``context.variables()`` and any extra keyword variables."""
        return self.environment.get_template(f"{name}.jinja").render(**context.variables(), **more).strip()

    def fingerprint(self) -> str:
        """Return a canonical ``sha256:...`` digest over all resolved template sources."""
        loader = self.environment.loader
        assert loader is not None
        sources = {name: loader.get_source(self.environment, f"{name}.jinja")[0] for name in self.NAMES}
        raw = json.dumps(sources, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return f"sha256:{hashlib.sha256(raw).hexdigest()}"

    def instructions(self, context: TurnContext) -> str:
        """Render the system instructions (role, brief, and turn rules) sent with every request."""
        return self.render("instructions", context)

    def turn(self, context: TurnContext) -> str:
        """Render the role's record and available message offers."""
        return self.render("turn", context)

    def work(self, context: TurnContext) -> str:
        """Render the prompt that initiates the work stage after the turn prompt."""
        return self.render("work", context)

    def decide(self, context: TurnContext) -> str:
        """Render the prompt requesting the final message decision."""
        return self.render("decide", context)

    def closed(self, context: TurnContext) -> str:
        """Render the retry message returned if the model calls a tool during the decision stage."""
        return self.render("closed", context)

    def refused(self, context: TurnContext, why: str) -> str:
        """Render the retry feedback explaining why the model's candidate decision was rejected."""
        return self.render("refused", context, why=why)

    # -- decision model prompts --------------------------------------------------------

    def state(self, context: TurnContext) -> str:
        """Render the state summary (role, brief, and record) evaluated by a decision model."""
        return self.render("state", context)

    def choose(self, context: TurnContext) -> str:
        """Render the decision-model question asking which message the role should send."""
        return self.render("choose", context)

    def value(self, context: TurnContext, offer: Offer, supply: Supply) -> str:
        """Render the decision-model question for a single ``supply`` parameter.

        Exposes ``offer`` and ``supply`` as additional template variables.
        """
        return self.render("value", context, offer=offer, supply=supply)
