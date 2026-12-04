# Firebox

A kernel for applications made of plugins: services, groups, events, and a deployment as a YAML file.

**Status, 2026-12-04:** it was the kernel of [Tinderbox](../README.md), built there from 2026-12-02, and was made a project of its own on Richard's word: "I'm actually thinking of hoisting the kernel into its own top-level package. It's so useful and general." The name is his choice. Tinderbox is the first application on it. It lives in Tinderbox's repository for now.

```python
from firebox import Context, Kernel, Plugin, load, plugins

class About(Plugin):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        await ctx.enter(ctx.get(RestApp).include(router))      # taken away again at unmount

await Kernel(plugins(load("firebox.yml"))).run()
```

```bash
python -m firebox plan firebox.yml      # what would be mounted, in which order
python -m firebox run firebox.yml       # mount, run until a task ends, unmount
```

## What there is

| | |
|---|---|
| **Service** | A thing that one plugin provides and others need, named by its type |
| **Plugin** | Says what it needs and provides, has settings, and mounts |
| **Context** | What a plugin is handed. What it does through it is undone when the plugin is unmounted. |
| **Group** | Some plugins that a plugin mounts under itself, with services of their own: a need is met in the group, or else above. The means for a bundle, a tenant, or a part that comes and goes while the rest runs. |
| **Event** | How the parts signal each other. A plugin listens; an owner fires to tell (`Told`), to ask (`Asked`), or to let a listener put itself around what it does (`Around`). After Cordis. |
| **Deployment file** | A YAML list of entries, each a plugin with its settings, with patches laid over it by id. A plugin is named `module:Class`, or by an entry point of the group `firebox.plugins`. |

[docs/kernel.md](docs/kernel.md) has the rules (KERNEL-1 to 21, CONFIG-1 to 7), the choices and the limits. It was written while this was Tinderbox's kernel, and its examples are Tinderbox's.

## What it is held to

Firebox is to be general: the question for a mechanism is whether an application could build what it wants from plugins with no change to firebox ([Tinderbox's principles](../PRINCIPLES.md), 10 and 13). It keeps a plugin from nothing. A plugin may listen to, answer for, wrap or replace any part, and answers for what it does.

It imports the standard library, Pydantic, PyYAML, and Typer for its two commands. It imports nothing that is built on it, and a test holds that.

## Install and test

From the root of the checkout:

```bash
_venv/bin/pip install -e firebox --no-deps
```

```bash
_venv/bin/python -m pytest -q -p no:cacheprovider firebox/tests
```

```bash
~/Projects/flint-platform/_venv/bin/pyright --pythonpath _venv/bin/python firebox/src firebox/tests
```

## Layout

```
firebox/
  pyproject.toml
  src/firebox/     the kernel and groups, the plugin and its context, events, the deployment file, the `group` plugin, the commands
  tests/           its rules as tests, with plugins of the tests' own and nothing of Tinderbox
  docs/kernel.md
```
