"""The kernel: plugins, the services between them, and a deployment as a
YAML file.

    class About(Plugin[AboutConfig]):
        needs = (RestApp,)

        async def mount(self, ctx: Context) -> None:
            await ctx.enter(ctx.get(RestApp).include(router))      # taken away again at unmount

    async with Kernel(plugins(load("tinderbox.yml"))) as kernel:
        ...

Five things, after Cordis, the plugin framework under DeepSeek's harness
(Richard, 2026-12-02: "If it doesn't have a feature, it should be easy to
add plugins (see Cordis from DeepSeek)"):

- a **service** is a thing that one plugin provides and others need, named
  by its type;
- a **plugin** says what it needs and provides, has settings, and mounts;
- a **context** is what a plugin is handed: what it does through it is
  undone when the plugin is unmounted;
- a **group** is some plugins that a plugin mounts under itself, with
  services of their own: a plugin of a group is given a service of its
  group, or else of the nearest group above.  The kernel is the group at
  the top, and the plugin ``group`` mounts a list of entries as one;
- an **event** is how the parts signal each other: a plugin listens to the
  events of another, and whoever owns a thing fires its events, to tell,
  to ask, or to let a listener put itself around what it does
  (``Events``; the five ways of firing are Cordis's, and the class of an
  event, ``Told``, ``Asked`` or ``Around``, says which are its own).

The kernel mounts when it starts and unmounts when it stops; the tasks of
its plugins end before any plugin is unmounted.  It replaces no plugin
while it runs, though a group can be mounted and stopped while it does, and it does not keep a plugin from anything: a
plugin is code of the deployment's own choosing, in the same process.

This is a piece: it imports no other package of Tinderbox, and no piece
imports it.  A package becomes mountable by a plugin beside it, in a
service or a surface.  ``docs/kernel.md`` has the rules, the choices and
the limits.

It imports Pydantic, for a plugin's settings, and PyYAML.
"""

from tinderbox.kernel.config import GROUP, BadEntry, Entry, beside, laid_over, load, member, patched, plugins, read, resolve
from tinderbox.kernel.events import Around, Asked, Events, Next, Off, Told, answered
from tinderbox.kernel.group import GroupConfig, GroupOf
from tinderbox.kernel.kernel import GRACE, Clash, Cycle, Group, Kernel, NothingToRun, NotProvided, Unmet
from tinderbox.kernel.plugin import Context, NotDeclared, Plugin, PluginConfig

__all__ = [
    "Around", "Asked", "BadEntry", "Clash", "Context", "Cycle", "Entry", "Events", "GRACE", "GROUP", "Group", "GroupConfig", "GroupOf", "Kernel", "Next", "NotDeclared", "NotProvided", "NothingToRun", "Off", "Plugin", "PluginConfig", "Told", "Unmet",
    "answered", "beside", "laid_over", "load", "member", "patched", "plugins", "read", "resolve",
]
