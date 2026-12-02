"""A plugin of a deployment's own: one route more on the knowledge server.

    - id: about
      name: about:About
      config:
        title: The shop's knowledge

It needs the app of the knowledge service, and adds a router to it.  The
route takes ``Caller``, so it is behind a token like every other.
"""

# No ``from __future__ import annotations``: FastAPI reads the annotations of a route as they are.

from fastapi import APIRouter
from pydantic import BaseModel

from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.rest import RestApp
from tinderbox.rest.deps import Caller


class AboutConfig(PluginConfig):
    title: str = "A knowledge server"


class AboutAnswer(BaseModel):
    title: str
    principal: str
    role: str


class About(Plugin[AboutConfig]):
    """Adds ``GET /about``: what this deployment calls itself, and who is
    asking."""

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        router = APIRouter(tags=["about"])
        title = self.config.title

        @router.get("/about")
        async def about(caller: Caller) -> AboutAnswer:
            """What this deployment calls itself, and who is asking."""
            return AboutAnswer(title=title, principal=caller.principal, role=caller.role)

        await ctx.enter(ctx.get(RestApp).include(router))
