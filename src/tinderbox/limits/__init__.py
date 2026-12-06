"""How many actors work at the same time.

    - id: limits
      name: ask-limits
      config:
        asks: 8                      # actors at work, for all roles together
        roles: {Work/worker: 2}      # actors at work for one role

The runtime runs each ask as a task of its own and has no limit
(``docs/runtime.md``).  This plugin is a limit for the common case: it
holds an ask in a listener of ``Asking`` until a slot is free, and the
actor is asked then.  A deployment that names no such entry has no limit.

``Limits`` is the listener, and ``AskLimits`` the plugin that puts it
around the asks.  It uses ``Asking`` and nothing else, so a plugin of an
application can hold an ask in the same way for a reason of its own:
until a container is free, for one.  A surface: it imports the runtime and the kernel.  Nothing
imports it.  ``docs/limits.md`` has the rules.
"""

from tinderbox.limits.plugin import AskLimits, Limits, LimitsConfig, Slots

__all__ = ["AskLimits", "Limits", "LimitsConfig", "Slots"]
