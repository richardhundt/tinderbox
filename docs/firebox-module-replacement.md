# Design note: hot module replacement (G6)

**Status, 2026-12-05:** designed and implemented in firebox commit `df5327d`, released in firebox 0.6.0. Uses import-first reload ordering (choice 1). **The "As built" section at the end lists deviations from this design, including the replacement of choice 2.** Follows [firebox-cordis-gaps.md](firebox-cordis-gaps.md), G6. The Cordis paper is the authority: arXiv 2608.25512, section 5.2.2 (Algorithms 8 to 10) and section 6.4. Host-level choices outside the paper are marked as firebox's own.

## What the paper specifies

**Core idea (section 5.2.2).** When source files change, the runtime replaces affected modules without restarting the process. Because a fiber already encapsulates all revertible effects of its component, replacing a component simply disposes its fiber and constructs a new fiber from the reloaded module. Component authors add no special annotations — unlike Webpack or Vite, there are no explicit "accept" boundaries.

**`@cordisjs/hmr` runs in three phases.** Definitions: the *imports* of a module are the modules it imports (never its importers); the *tree* of an entry is its own module plus every module it transitively imports.

| Phase | Inputs | Operation |
|---|---|---|
| 1. Classify modules (Algorithm 8) | Changed files and *externals* (non-reloadable modules) | Marks changed files *accepted* and externals *declined*, then traverses modules imported by changed files. A module is marked accepted if any of its imports is accepted, and declined if all of its imports are declined; remaining undecided modules become declined. Declined modules form the reload boundary and are not reloaded. |
| 2. Find stale entries (Algorithm 9) | Entries plus accepted and declined sets | Collects each entry's import tree, pruning declined modules and subtrees reachable only through them. An entry is *stale* if its tree contains any accepted module. Every module in a stale entry's tree is then added to the accepted set. |
| 3. Reload (Algorithm 10) | Accepted modules and stale entries | Evicts accepted modules from the module cache while saving a backup. For each stale entry, disposes its fiber, re-imports its module, and instantiates a new fiber with the same configuration. |

**Atomic rollback on import failure.** If any import raises (e.g., on a syntax error), the engine restores the module cache from backup, rebuilds every stale entry from the old modules, and raises the error. As the paper states: "the system never enters a half-reloaded state".

**Host language requirement (section 6.4).** Module loading is treated as a revertible effect backed by a programmatic module cache (`require.cache` in CommonJS). Python satisfies this natively: `sys.modules` is public and mutable, and `importlib.import_module` re-imports a module once evicted from `sys.modules`.

## Where firebox stands

Firebox currently lacks hot module replacement, and its reference lists it as "not built, and not planned". An earlier objection was that reloading a Python module yields fresh class objects, breaking class-keyed service lookup. That objection fails because phases 2 and 3 reload every entry whose import tree reaches a changed module, so all plugins sharing a service class receive the new class together.

One real distinction remains and drives choices 2 and 3 below: Cordis keys services by strings (so an entry keeping an old module still resolves the service), whereas firebox keys services by class identity (so two plugins holding different copies of a module will not match).

## Design

```python
class Reloader:
    """Replaces changed modules in a running kernel. Called by a plugin, test,
    or control plane with the paths of modified files."""

    def __init__(self, kernel: Group, *, roots: Sequence[Path], externals: Collection[str] = ()) -> None: ...

    async def reload(self, changed: Collection[Path]) -> Reloaded:
        """Execute the three phases. Restores old modules and raises ``ReloadFailed`` on failure."""

    # Overridable hooks for each step:
    def imports(self, module: str) -> set[str]: ...                                      # get_imports
    def external(self, module: str) -> bool: ...                                         # non-reloadable?
    def classify(self, changed: set[str]) -> tuple[set[str], set[str]]: ...              # Algorithm 8
    def modules_of(self, plugin: Plugin[Any]) -> set[str]: ...                           # modules referenced by an entry
    def stale(self, accepted: set[str], declined: set[str]) -> list[StalePlugin]: ...    # Algorithm 9
    def evict(self, accepted: set[str]) -> Backup: ...                                   # invalidate_caches
    def restore(self, backup: Backup) -> None: ...                                       # restore_caches
    def remade(self, plugin: Plugin[Any]) -> Plugin[Any]: ...                            # reconstruct plugin from new module


@dataclass(frozen=True)
class Reloaded:
    modules: tuple[str, ...]     # reloaded module names
    plugins: tuple[str, ...]     # paths of replaced plugins, e.g. "acme/store"


class ReloadFailed(Exception):
    """Raised when a new module fails to import or a plugin fails to reconstruct.
    Previous modules have been restored and no plugin was unmounted."""


class Hmr(Plugin[HmrConfig]):
    """Built-in ``hmr`` plugin: watches source files and invokes ``Reloader.reload``."""

    provides = (Reloader,)


class HmrConfig(PluginConfig):
    watch: list[Path] = [Path(".")]   # directories resolved relative to the deployment root
    debounce: float = 0.1             # quiet interval in seconds before triggering a reload
    externals: list[str] = []         # module names that must never be reloaded
```

Deployment file example:

```yaml
- {id: hmr, name: hmr, config: {watch: [src]}}
```

| Component | Behaviour |
|---|---|
| `Reloader` | Pure reload engine with no file watcher. Tests pass modified paths directly; a control plane deploying new plugin code can invoke it programmatically. |
| `Hmr` | Watches directories listed in `watch`, debounces file changes for `debounce` seconds, and calls `reload`. Provides `Reloader` so other plugins can trigger reloads. |
| Entry definition | Every mounted plugin in the kernel across all groups, whether configured in YAML or added programmatically. Its root module (`entry.url` in the paper) is the module defining the plugin's class. |
| `imports(module)` | Parses `import` statements from the module's source using `ast` and retains names currently present in `sys.modules`. |
| `external(module)` | Returns `True` for modules outside `watch` directories, firebox's own modules, `__main__`, and anything listed in `externals` — protecting the standard library and installed packages. |
| `remade(plugin)` | Re-imports the plugin class's module and reconstructs the plugin like `Group.revise`: instantiates the new class and validates existing settings against the new `Config`. Re-resolves service classes in `isolate` and `intercept` by name. |
| `reload`, step 1 | `evict` removes accepted modules from `sys.modules`, saving a backup. |
| `reload`, step 2 | Calls `remade` for every stale plugin. All fallible pre-swap work — imports, class lookup, config validation — occurs here while only `sys.modules` has been touched. |
| `reload`, step 2 failure | `restore` puts the backup modules back, leaves all plugins mounted, and raises `ReloadFailed`. `Hmr` logs the error and continues watching. |
| `reload`, step 3 | Calls `group.replace(id, remade)` for each stale plugin in its owning group. The fiber lifecycle handles dependents and mount failures as with any normal `replace`. |
| `reload`, step 3 failure | Executes full rollback: calls `restore`, swaps already-replaced plugins back to instances from the old modules, and raises `ReloadFailed`. (`replace` can raise `Clash` if the new class collides on a service, or fail on invalid declared group entries. Plugins removed concurrently are skipped.) |
| Events | Emits `ModulesReloaded` after a successful reload and `ReloadFailed` after a failed one. |

## Example

Four modules under a watched directory and three mounted plugins:

| Module | Defines | Imports |
|---|---|---|
| `shop.stores` | Service type `Store` | None under watched directory |
| `shop.sqlite` | Plugin `SqliteStore` (provides `Store`) | `shop.stores` |
| `shop.web` | Plugin `Web` (needs `Store`) | `shop.stores` |
| `shop.mail` | Plugin `Mail` | None under watched directory |

| Changed file | Phase 1 | Stale plugins | Outcome |
|---|---|---|---|
| `shop/web.py` | `shop.web` accepted; `shop.stores` declined (imports no accepted module) | `Web` | Only `Web` is replaced. `Store` keeps its identity, so `Web` binds to the running `SqliteStore`. |
| `shop/stores.py` | `shop.stores` accepted | `SqliteStore`, `Web` (both trees contain `shop.stores`) | Both plugins are replaced and share the new `Store` class. `Mail` is untouched. |
| `shop/web.py` (syntax error) | Same as row 1 | `Web` | Import fails, previous `shop.web` is restored, `ReloadFailed` is raised, and `Web` stays mounted with its state intact. |

## Firebox-specific choices

1. **Import first, swap afterwards.** Algorithm 10 unmounts each stale entry before importing its replacement, rebuilding from old modules on import failure. Firebox imports all new modules and constructs all new plugin instances before unmounting anything. The single observable difference: on a failed import, stale plugins remain mounted rather than restarting on old code. Reasons:
   - The paper gives no rationale for its order and its theory does not depend on it (the calculus covers fibers, not imports; section 6.4 requires only that loading be revertible).
   - The core guarantee still holds: "the system never enters a half-reloaded state". Rollback exists for "undoing the swaps already made", and when imports fail first, no swaps have been made.
   - Failed imports are the common case during development (saving a half-edited file); unnecessarily restarting plugins drops connections and state just to end up on identical code.
   - Cordis's own source does the same (`packages/hmr/src/index.ts`, branch `master`, checked 2026-12-05), commenting: "the new components are validated here, so that stages 2 and 3 need no rollback". Cordis's source also lets unaffected units proceed when one import fails; firebox does *not* adopt that relaxation, because it violates the paper's all-or-nothing guarantee.
2. **Fixed-point stale entry search.** Algorithm 9 visits entries in a single pass, adding each stale entry's tree to the accepted set as it goes; an entry sharing a helper module with a stale entry therefore becomes stale only if visited later. In Cordis string keys make that harmless, but in firebox a shared helper module might define a service class, causing a type identity split. `stale` therefore iterates to a fixed point. *Trade-off:* may replace more plugins than a single pass depending on entry order, never fewer.
3. **Additional module roots per entry.** Deployment entries reference service types (`module:Class`) in `isolate` and `intercept`, and plugins list service types in `needs` and `provides`. `modules_of` includes all of those modules alongside the plugin class's module so, for instance, a `group` entry isolating `shop.stores:Store` does not retain an obsolete `Store` class after `shop.stores` reloads.
4. **External module boundary.** The paper takes externals as input without specifying how to compute them; Cordis's source treats everything imported by the main entry point as external. Firebox treats any module whose source file lies outside `watch` directories as external, which also protects the standard library and C extensions (which Python cannot safely reload).
5. **Changed externals are reported, not restarted.** The paper states that a changed external "triggers a full restart", though Cordis's source likewise skips it and logs a restart notice. Firebox has no supervisor daemon (`python -m firebox run` is the process itself), so `Hmr` logs `'x' changed and cannot be replaced while the kernel runs: restart it` and emits an event, leaving process restart policy to the host supervisor. This occurs for explicitly listed `externals`, firebox modules inside a watched directory, or files passed directly to `reload`. Like G7, this sits at the host boundary.
6. **`Reloader` exposed as a service.** Rather than coupling reloading exclusively to the file watcher, separating `Reloader` simplifies testing and lets other plugins trigger reloads programmatically.
7. **`watchfiles` as an optional dependency** (`pip install 'firebox[hmr]'`). It is MIT-licensed and already used by uvicorn for `--reload`. `Hmr` fails at mount time with a descriptive error if the package is absent. *Alternative:* a polling mtime loop with zero dependencies; `watchfiles` is preferred as the standard tool.
8. **Invalidate cached `.pyc` bytecode on eviction.** Python's bytecode freshness check uses whole-second mtimes and file sizes, so two edits of identical length within one second could otherwise reload stale bytecode.

## Exact alignment with the paper

- **All-or-nothing reloads.** A single failure rolls back the entire reload so no mix of old and new modules runs simultaneously.
- **Zero component annotations.** Plugin authors write no HMR boilerplate.
- **Surgical blast radius.** Plugins whose import trees do not reach any changed module remain mounted with connections and state intact.

## Limitations

- **Dynamic imports are invisible.** `imports` inspects static `import` statements via AST; modules loaded via `importlib.import_module(name)` are not tracked (matching Cordis's limitation for dynamic `import()`).
- **Plugins must be reconstructible from settings alone,** as with `ctx.revise`. A plugin instantiated programmatically with extra constructor arguments fails step 2 with `ReloadFailed` without unmounting anything.
- **Module-level state resets on reload,** as in the paper.
- **Instances of old classes held by non-stale plugins stay old.** Under choices 2 and 3, this can happen only via dynamic imports.

## Related updates

- **Reference documentation:** replace the "Not built, and not planned" entry in "Compared with Cordis", add a module replacement section, and define rules HMR-1 through HMR-8 with matching tests.
- **GitHub issue 4** ("module replacement"): previously closed as not planned; reference it in the commit message.
- **Tinderbox:** no changes required. Kindling can optionally add an `hmr` entry for development later.

## Build plan

1. Implement and test `imports`, `external`, `classify`, and `stale` against temporary module directories.
2. Implement `evict`, `restore`, `remade`, and `reload`, including import failure rollback.
3. Implement the `Hmr` plugin, file watcher, events, and `hmr` entry point.
4. Update the reference and changelog (under "Unreleased").

## As built

Firebox's reference defines rules HMR-1 through HMR-9 with ten tests. The engine lives in `src/firebox/hmr.py`.

### Major deviation replacing choice 2: which modules reload

**Original design (choice 2).** Follow Algorithm 9: reload the entire import tree of every stale plugin (including unchanged modules) and iterate stale detection to a fixed point to prevent class-identity splits.

**Problem discovered during implementation.** The blast radius of choice 2 was far worse than anticipated. Any unchanged shared utility module (e.g., `shop/util.py`) links every plugin that imports it: changing `shop/stores.py` makes `Web` stale, reloading `Web`'s tree reloads unchanged `shop/util.py`, which then makes every other importer of `shop/util.py` stale. In any package with a shared helper module, editing one shared file restarted nearly the entire application.

**Implemented rule.** Reload only the changed modules and modules that transitively *import* them. A plugin is stale if any of its modules is in that accepted set. Unchanged modules that do not import a changed module are never reloaded.

| | Design choice 2 | As built |
|---|---|---|
| Reloaded modules | Entire import tree of every stale plugin | Changed modules and their transitive importers |
| Stale plugins | Plugins reaching a changed module plus any plugin sharing a module with them | Plugins whose import tree reaches a changed module |
| Class-identity consistency | Yes | Yes: any module holding a class from a reloaded module imports it and is therefore reloaded too |
| Entry-order dependent | No (fixed-point pass eliminates order dependence) | No |
| Firebox-specific addition over paper | Fixed-point pass | None; reloads strictly fewer modules than Algorithm 9 |

**Rationale.** Both rules replace the exact set of plugins "whose dependency tree reaches a changed module" (the paper's own definition of a stale entry) and differ only on unchanged modules. Cordis's own source uses this exact rule (`_analyze` in `packages/hmr/src/index.ts`, branch `master`, checked 2026-12-05: "The changed modules are accepted, and so is every module that imports an accepted one"). The logic is isolated to `Reloader.accepted` and test HMR-2.

### Smaller differences

| Design | As built |
|---|---|
| `classify` (Algorithm 8) and `stale(accepted, declined)` | `accepted(changed)` and `stale(accepted)` — the implemented rule needs no declined set |
| "`ReloadFailed` as an event" | `ReloadFailed` is the exception; the event is `ReloadRefused` (wrapping the exception). Changed external modules emit `RestartNeeded`. |
| `Reloaded(modules, plugins)` | Also includes `skipped`: the changed external modules |
| Step-3 rollback reconstructs swapped plugins from old modules | Restores the original plugin objects directly, matching how `supervisor` restarts plugins |
| No group-entry hook | Added `GroupOf.holds(id, plugin)` so the reloader updates the parent group entry's stored plugin reference after a swap, ensuring future restarts mount the new class |
| File watcher inline in `Hmr.watch` | Factored out `Hmr.changes()` yielding batches of changed paths so subclasses can substitute another watcher |
| `imports` retains names in `sys.modules` | Same; `import a.b.c` also includes `a` and `a.b` (since Python binds `a`), and `from a.b import c` includes `a.b` plus `a.b.c` if it is a module |
| `external`: outside watched directories | Also treats modules under Python's standard library or `site-packages` as external, so a `.venv` inside a watched directory stays external |

### Incidental firebox fixes outside G6

- Updated two docstrings that still described groups as service scopes (`firebox/__init__.py`, `firebox/kernel.py`), which G3 superseded.
- Updated the README's line count from "about 2,500 lines" to about 3,500.

### Manual verification

Ran a scratch deployment with `python -m firebox run`, an `hmr` entry, and one plugin: saving an edit replaced the plugin and logged `loaded hello again, and replaced 'hello'`; saving a syntax error logged `the changed code cannot be loaded: SyntaxError … The old code keeps running` without unmounting anything.
