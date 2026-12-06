"""The texts that a language model is shown.

Each text is a Jinja template, and ``Prompts`` has a method of the same
name that renders it.  A deployment changes a text in one of three ways,
without editing Tinderbox's source:

    Prompts(templates={"decide": "Decide now. ..."})     # the text of a template
    Prompts(directory="deploy/prompts")                   # a folder with decide.jinja in it
    class Ours(Prompts): ...                              # a method that does something else

When a deployment does not replace a template, ``Prompts`` uses the one
in ``templates/`` beside this file.  ``TurnContext.variables`` lists the
names that a template can use.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import BaseLoader, ChoiceLoader, DictLoader, Environment, FileSystemLoader, StrictUndefined

if TYPE_CHECKING:
    from tinderbox.actors.model import Offer, Supply, TurnContext

DEFAULTS = Path(__file__).parent / "templates"
"""The folder of Tinderbox's own templates."""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class Prompts:
    """The texts of one deployment.  When a template uses a name that the
    context does not have, rendering raises an error instead of producing
    an empty text."""

    NAMES = ("instructions", "turn", "work", "decide", "closed", "refused", "state", "choose", "value")
    """The names of the templates; each one is the file ``<name>.jinja``."""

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
        """The template *name*, rendered for *context*."""
        return self.environment.get_template(f"{name}.jinja").render(**context.variables(), **more).strip()

    def instructions(self, context: TurnContext) -> str:
        """The system instructions: the model's role, the deployment's
        brief, and how a turn goes.  They are sent with each request of the
        turn."""
        return self.render("instructions", context)

    def turn(self, context: TurnContext) -> str:
        """The record of the role, and each message that it can send."""
        return self.render("turn", context)

    def work(self, context: TurnContext) -> str:
        """The prompt that starts the work, after the turn's prompt."""
        return self.render("work", context)

    def decide(self, context: TurnContext) -> str:
        """The prompt that asks the model for the decision."""
        return self.render("decide", context)

    def closed(self, context: TurnContext) -> str:
        """What the model is told when it calls a tool while it decides."""
        return self.render("closed", context)

    def refused(self, context: TurnContext, why: str) -> str:
        """What the model is told when its answer is refused."""
        return self.render("refused", context, why=why)

    # -- for a decision model ----------------------------------------------------------

    def state(self, context: TurnContext) -> str:
        """What a decision model judges: the role, the brief and the record."""
        return self.render("state", context)

    def choose(self, context: TurnContext) -> str:
        """The question of which message the role sends."""
        return self.render("choose", context)

    def value(self, context: TurnContext, offer: Offer, supply: Supply) -> str:
        """The question for one value that a message supplies.  The
        template can also use ``offer`` and ``supply``."""
        return self.render("value", context, offer=offer, supply=supply)
