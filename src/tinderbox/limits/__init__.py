"""How many actors work at the same time.

    - id: limits
      name: ask-limits
      config:
        asks: 8                      # actors at work, for all roles together
        roles: {Work/worker: 2}      # actors at work for one role

The runtime runs each ask as a task of its own and does not limit how
many run at the same time (``docs/runtime.md``).  This plugin is a limit
for the common case: a listener of ``Asking`` holds an ask until a slot
is free, and then the actor is asked.  A deployment that does not name an
``ask-limits`` entry does not have a limit.

``Limits`` is the listener, and ``AskLimits`` is the plugin that registers
it around the asks.  The plugin uses only ``Asking``, so an application's
plugin can hold an ask in the same way for a reason of its own, for
example until a container is free.  The package is a surface: it imports
the runtime and the kernel.  No other package imports it.
``docs/limits.md`` has the rules.
"""

from tinderbox.limits.plugin import AskLimits, Limits, LimitsConfig, Slots

__all__ = ["AskLimits", "Limits", "LimitsConfig", "Slots"]
