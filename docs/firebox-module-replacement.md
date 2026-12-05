# Shape: hot module replacement (G6)

**Status, 2026-12-05:** the shape, written by Claude on Richard's word ("commit and proceed"), before anything is built. Richard decided the order inside the reload the same day: "Import first" (choice 1). Built the same day on his "Yes, build it": firebox commit `df5327d`, under "Unreleased" in its changelog, not released. **"As built" at the end lists where the build differs from this shape. One difference replaces choice 2. Richard accepted it the same day: "Keep it".** It follows [the gap analysis](firebox-cordis-gaps.md), G6. The paper is the authority: arXiv 2608.25512, section 5.2.2 (Algorithms 8 to 10) and section 6.4. A choice that the paper does not reach is marked as firebox's own.

## What the paper has

**The idea (section 5.2.2).** When a source file changes, the system replaces the affected modules while the process keeps running. A fiber already bounds everything that its component did. So the engine replaces a component by disposing its fiber and making a new fiber from the reloaded module. The author of a component marks nothing: there are no "accept" boundaries as in Webpack or Vite.

**The engine, `@cordisjs/hmr`, works in three phases.** Two terms first. The *imports* of a module are the modules that it imports, never the modules that import it. The *tree* of an entry is the entry's module together with every module that it imports, directly or through other modules.

| Phase | Input | What it does |
|---|---|---|
| 1. Classify modules (Algorithm 8) | The changed files, and the externals: modules that cannot be replaced | The changed files are *accepted*, and the externals are *declined*. The engine then looks at the modules that the changed files import, and at what those import in turn. It marks such a module accepted when one of its imports is accepted, and declined when all of its imports are declined. A module that stays undecided is declined. The result is a boundary: a declined module is not reloaded. |
| 2. Find stale entries (Algorithm 9) | The entries, with the accepted and the declined modules | It collects the tree of each entry, and leaves out a declined module and what only that module imports. An entry is stale when its tree contains an accepted module. Every module of a stale entry's tree then becomes accepted. |
| 3. Reload (Algorithm 10) | The accepted modules and the stale entries | It removes the accepted modules from the module cache and keeps them as a backup. For each stale entry it disposes the fiber, imports the entry's module again, and makes a new fiber with the same configuration. |

**A failed import undoes the reload.** When an import raises, for example on a syntax error, the engine restores the module cache from the backup, rebuilds every stale entry from the old module, and raises the error. The paper: "the system never enters a half-reloaded state".

**What the language must offer (section 6.4).** The paper treats loading a module as an effect with an inverse, and it names the module cache as the mechanism (`require.cache` in CommonJS). Python has it: `sys.modules` is public and writable, and `importlib.import_module` imports a module again once its entry is removed.

## Where firebox stands

Firebox has no module replacement, and its reference says "not built, and not planned". My reason was that a reloaded Python module yields new classes, and firebox identifies a service by its class. The reason does not hold. Phases 2 and 3 replace every entry whose tree contains a changed module, so every plugin that uses a class gets the new class together.

One difference does remain, and it decides choices 2 and 3 below. Cordis names a service by a string, so an entry that keeps an old module still finds the service. Firebox names a service by a type, so two plugins that hold different copies of one module no longer find each other.

## The shape

```python
class Reloader:
    """Replaces changed modules in a running kernel.  A plugin, a test or
    a control plane calls ``reload`` with the files that changed."""

    def __init__(self, kernel: Group, *, roots: Sequence[Path], externals: Collection[str] = ()) -> None: ...

    async def reload(self, changed: Collection[Path]) -> Reloaded:
        """The three phases.  Raises ``ReloadFailed`` after it has put the old modules back."""

    # One method for each step, so that a subclass can replace a step.
    def imports(self, module: str) -> set[str]: ...                     # get_imports
    def external(self, module: str) -> bool: ...                        # may this module be replaced?
    def classify(self, changed: set[str]) -> tuple[set[str], set[str]]: ...        # Algorithm 8
    def modules_of(self, plugin: Plugin[Any]) -> set[str]: ...          # the modules that an entry names
    def stale(self, accepted: set[str], declined: set[str]) -> list[StalePlugin]: ...   # Algorithm 9
    def evict(self, accepted: set[str]) -> Backup: ...                  # invalidate_caches
    def restore(self, backup: Backup) -> None: ...                      # restore_caches
    def remade(self, plugin: Plugin[Any]) -> Plugin[Any]: ...           # the same entry, from the new module


@dataclass(frozen=True)
class Reloaded:
    modules: tuple[str, ...]     # the modules that were imported again
    plugins: tuple[str, ...]     # the paths of the plugins that were replaced, such as "acme/store"


class ReloadFailed(Exception):
    """A new module could not be imported, or a plugin could not be made from
    it.  The old modules are back, and no plugin was unmounted."""


class Hmr(Plugin[HmrConfig]):
    """The entry ``hmr``: watches source files and calls ``Reloader.reload``."""

    provides = (Reloader,)


class HmrConfig(PluginConfig):
    watch: list[Path] = [Path(".")]   # directories, taken from the deployment's root
    debounce: float = 0.1             # seconds without a further change before a reload starts
    externals: list[str] = []         # modules that must never be replaced, by name
```

In a deployment file:

```yaml
- {id: hmr, name: hmr, config: {watch: [src]}}
```

| Piece | What it does |
|---|---|
| `Reloader` | The engine, with no file watching in it. A test calls `reload` with the files that it rewrote. A control plane that installs a new version of a plugin calls it too. |
| `Hmr` | The plugin. It watches the directories of `watch`, collects the changed files until `debounce` seconds pass without a change, and calls `reload`. It provides the `Reloader`, so another plugin can ask for a reload. |
| What the paper calls an entry | In firebox: every mounted plugin of the kernel, in every group, whether a deployment file names it or a program made it. The module that the paper reloads for an entry (`entry.url`) is the module of the plugin's class. |
| `imports(module)` | Reads the `import` statements from the module's source with `ast`, and keeps the names that are in `sys.modules`. |
| `external(module)` | True for a module whose source file is not under a directory of `watch`, for a module of firebox itself, for `__main__`, and for each name in `externals`. So the standard library and installed packages are never replaced. |
| `remade(plugin)` | Imports the module of the plugin's class again and makes the plugin as `Group.revise` makes one: the new class, with the old settings validated by the new `Config`. The service types under `isolate` and `intercept` are looked up again by name. |
| `reload`, step 1 | `evict` removes the accepted modules from `sys.modules` and keeps them as the backup. |
| `reload`, step 2 | `remade` for every stale plugin. Everything that can raise happens here: the import, the lookup of the class, and the validation of the old settings by the new `Config`. Until this step ends, only the module cache has changed. |
| `reload`, on a failure in step 2 | `restore` puts the old modules back, no plugin is unmounted, and `reload` raises `ReloadFailed`. `Hmr` logs the error and keeps watching. |
| `reload`, step 3 | `group.replace(id, remade)` for each stale plugin, in the group that the plugin is in. The kernel's lifecycle does the rest: a plugin that depends on a replaced provider is mounted again, and a plugin whose `mount` fails is `failed`, as after any `replace`. |
| `reload`, on a raise in step 3 | The paper's rollback: `restore`, then each plugin that was already swapped is replaced by one made from the old module, then `ReloadFailed`. `replace` raises a `Clash` when the new class provides a service that another plugin provides, and it raises for a wrong entry of a group that the new plugin declares. A stale plugin that was removed from its group in the meantime is skipped. |
| Events | `ModulesReloaded` after a reload, and `ReloadFailed` as an event after a failed one. |

## An example

Four modules under a watched directory, and three mounted plugins:

| Module | Defines | Imports |
|---|---|---|
| `shop.stores` | the service type `Store` | nothing under the watched directory |
| `shop.sqlite` | the plugin `SqliteStore`, which provides `Store` | `shop.stores` |
| `shop.web` | the plugin `Web`, which needs `Store` | `shop.stores` |
| `shop.mail` | the plugin `Mail` | nothing under the watched directory |

| Changed file | Phase 1 | Stale plugins | Result |
|---|---|---|---|
| `shop/web.py` | `shop.web` is accepted. `shop.stores` is declined, because it imports no accepted module. | `Web` | Only `Web` is replaced. `Store` is the same class as before, so `Web` finds the mounted `SqliteStore`. |
| `shop/stores.py` | `shop.stores` is accepted. | `SqliteStore` and `Web`: the tree of each contains `shop.stores`. | Both are replaced, and both hold the new `Store`. `Mail` is not touched. |
| `shop/web.py`, with a syntax error | As in the first row. | `Web` | The import fails, the old `shop.web` is put back, and `reload` raises `ReloadFailed`. `Web` stays mounted and keeps its state. |

## Choices that are firebox's own

1. **The reload imports first, and swaps afterwards.** Richard, 2026-12-05: "Import first". Algorithm 10 unmounts each stale entry before it imports the entry's new module, and after a failed import it rebuilds every stale entry from the old module. Here every new module is imported, and every new plugin made, before any plugin is unmounted. The one observable difference: after a failed import the stale plugins stay mounted, where the paper's loop restarts them on the old code. The reasons:
   - The paper gives no reason for its order, and its theory does not need it. The calculus covers fibers and not imports, and section 6.4 asks only that loading can be undone.
   - The paper's guarantee holds: "the system never enters a half-reloaded state". The rollback exists for "undoing the swaps already made", and here a failed import means that no swap was made.
   - A failed import is the common case in development: a file that is saved half-typed. Restarting plugins for it drops connections and state and ends on the same code.
   - Cordis's source does the same today (`packages/hmr/src/index.ts`, branch `master`, as a sub-agent read it on 2026-12-05; I did not read the file myself). Its comment: "the new components are validated here, so that stages 2 and 3 need no rollback". The source also lets the other units proceed when one import fails. That contradicts the paper's guarantee, and it is not taken over: here one failure undoes the whole reload.
2. **Stale entries are found to a fixed point.** Algorithm 9 visits each entry once and adds a stale entry's tree to the accepted set as it goes. So an entry that shares a helper module with a stale entry is stale only if it is visited later. In Cordis the order is harmless, because a service is named by a string. In firebox the helper module can define a service type, and then one plugin would hold the new type and another the old one. `stale` therefore repeats the pass until no further entry becomes stale. *Cost:* it replaces more plugins than the paper's single pass does in some orders, and never fewer.
3. **An entry names more modules than its own.** A deployment entry can name a service type as `module:Class` under `isolate` and `intercept`, and a plugin lists types in `needs` and `provides`. `modules_of` returns the modules of all of them with the module of the plugin's class. Without this, a `group` entry that isolates `shop.stores:Store` would keep the old `Store` after `shop.stores` is reloaded. This follows from types as keys, as choice 2 does.
4. **Which modules are external.** The paper takes the set as an input and does not say how it is computed. Cordis's source takes every module that the main entry point imports. Here a module is external when its source file is not under a directory of `watch`. That also keeps the standard library and installed packages from being imported again, which Python does not survive for every module: an extension module cannot be loaded twice.
5. **A changed external is reported, and firebox does not restart the process.** The paper says that an external "triggers a full restart". Cordis's source does not restart either: it skips the module and logs that the change applies after a restart. Firebox has no daemon: `python -m firebox run` is the process. `Hmr` logs `'x' changed and cannot be replaced while the kernel runs: restart it`, and fires an event. Whoever runs the process decides about the restart. `Hmr` watches only the directories of `watch`, so this case arises for a module that `externals` names, for a module of firebox under a watched directory, and for a file that a caller passes to `reload` itself. This is at the boundary with the host, like G7.
6. **`Reloader` is a service.** The paper's engine is driven by its file watcher alone. A separate engine costs nothing, the tests need it, and it lets a program ask for a reload without a file watcher.
7. **The file watcher is `watchfiles`, as an optional dependency:** `pip install 'firebox[hmr]'`. It is the watcher that uvicorn uses for `--reload`, and its licence is MIT. The paper does not say how Cordis watches files. `Hmr` fails at its mount with a named error when the package is missing. *Alternative:* a loop that compares modification times, with no dependency. I prefer the familiar tool.
8. **The engine deletes the cached bytecode of each module that it removes.** Python decides whether a `.pyc` file is current by the source's modification time in whole seconds and its size. A file that is saved twice within a second with the same size would be imported from the old bytecode.

## What follows the paper exactly

- **One failure undoes the whole reload.** No plugin runs on a new module while another stale plugin runs on the old one after `reload` returns or raises.
- **No annotations.** A plugin author writes nothing for module replacement.
- **A plugin whose imports do not reach a changed module is not touched.** It keeps its state and its connections.

## Limits

- **A dynamic import is not seen.** `imports` reads `import` statements. A module that a plugin loads with `importlib.import_module(name)` is not in the plugin's tree. Cordis has the same limit for a computed `import()`.
- **A plugin must be made from its settings alone,** as for `ctx.revise`. A plugin that a program built with other constructor arguments cannot be made again, and a reload that needs it fails in step 2 with `ReloadFailed`, and no plugin is unmounted.
- **State inside a replaced module is lost,** as in the paper: module-level variables start again.
- **An object of an old class that a non-stale plugin still holds stays old.** With choices 2 and 3 this can happen only through a dynamic import.

## What changes elsewhere

- **The reference:** the row "Not built, and not planned" in "Compared with Cordis", a section on module replacement, and rules HMR-1 to HMR-8, each with a test of the same number.
- **GitHub issue 4** ("module replacement") was closed as not planned. Reopening it is a public action, so I leave it closed and name it in the commit message unless you say otherwise.
- **Tinderbox:** nothing. Kindling could add an `hmr` entry for development later.

## The order of building

1. `imports`, `external`, `classify` and `stale`, tested on modules that the tests write into a temporary directory.
2. `evict`, `restore`, `remade` and `reload`, with the failed import and its rollback.
3. `Hmr` with the watcher, the events, and the entry point `hmr`.
4. The reference and the changelog, under "Unreleased".

## As built

Rules HMR-1 to HMR-9 in firebox's reference, with ten tests. The engine is `src/firebox/hmr.py`.

### The one difference that replaces choice 2: which modules are loaded again

Richard, 2026-12-05, on the rule as built: "Keep it".

**What the shape said (choice 2).** Follow the paper's Algorithm 9: load again the whole import tree of each stale plugin, also its unchanged modules. Because a service is named by a type, repeat the search for stale plugins until no further plugin becomes stale.

**What I found while building.** The cost that I stated for choice 2 was too small. An unchanged module that many plugins import, such as a module of shared types or helpers, links those plugins. With choice 2, a change to `shop/stores.py` makes `Web` stale, `Web` imports the unchanged `shop/util.py`, so `util` is loaded again, and then every plugin that imports `util` is stale too. In a package with one shared module, a change to any shared file restarts almost every plugin.

**What is built.** The modules that are loaded again are the changed modules and every module that imports one of them, directly or through other modules. A plugin is stale when it names one of those modules. An unchanged module that does not import a changed one is never loaded again.

| | Choice 2 of the shape | As built |
|---|---|---|
| Modules loaded again | The whole import tree of every stale plugin | The changed modules and their importers |
| Stale plugins | Those whose tree reaches a changed module, and every plugin that shares a module with one of them | Those whose tree reaches a changed module |
| Types stay consistent | Yes | Yes: a module that holds a class of a reloaded module imports that module, so it is reloaded too |
| Depends on the order of entries | No (the repeated pass removes it) | No |
| Firebox's own addition to the paper | The repeated pass | None; it loads fewer modules than Algorithm 9 |

**Why I built it without asking first.** Both rules replace every plugin "whose dependency tree reaches a changed module", which is the paper's own sentence for a stale entry. They differ only in the unchanged modules. Cordis's source uses the rule that is built (`_analyze` in `packages/hmr/src/index.ts`, branch `master`: "The changed modules are accepted, and so is every module that imports an accepted one"; a sub-agent read it on 2026-12-05, I did not read the file myself). The difference is one method, `Reloader.accepted`, and test HMR-2. Changing it back is small.

### Smaller differences

| Shape | As built |
|---|---|
| Methods `classify` (Algorithm 8) and `stale(accepted, declined)` | `accepted(changed)` and `stale(accepted)`. With the rule above there is no declined set. |
| "`ReloadFailed` as an event" | The exception is `ReloadFailed`. The event is `ReloadRefused`, which carries the exception. A changed external module fires `RestartNeeded`. |
| `Reloaded(modules, plugins)` | It also has `skipped`: the changed external modules. |
| After a raise in step 3, each swapped plugin is "replaced by one made from the old module" | Each swapped plugin gets its old plugin object again, as the `supervisor` plugin restarts a plugin with the same object. |
| Nothing on a `group` entry | `GroupOf.holds(id, plugin)`: the engine tells a `group` entry which plugin its group has after a swap, so that a later restart of the entry mounts the new plugin. |
| The watcher inside `Hmr.watch` | `Hmr.changes()` yields the batches of changed files, so a subclass can watch in another way. |
| `imports` "keeps the names that are in `sys.modules`" | The same. `import a.b.c` counts `a` and `a.b` too, because the statement binds `a`. `from a.b import c` counts `a.b`, and `a.b.c` when it is a module. |
| `external`: not under a watched directory | The same, and also a file under Python's own library directories or under a `site-packages` directory, so that a virtual environment inside a watched directory stays external. |

### Also changed in firebox, outside G6

- Two docstrings still described a group as a scope for services, which G3 ended (`firebox/__init__.py`, `firebox/kernel.py`).
- The README said "about 2,500 lines". The source has about 3,500.

### Checked by hand

A scratch deployment under `python -m firebox run` with an `hmr` entry and one plugin: a saved change replaced the plugin and logged `loaded hello again, and replaced 'hello'`, and a saved syntax error logged `the changed code cannot be loaded: SyntaxError … The old code keeps running` and unmounted nothing.
