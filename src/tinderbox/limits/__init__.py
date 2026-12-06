"""Concurrency limits for runtime actor invocations (``ask-limits`` plugin).

Example plugin configuration::

    - id: limits
      name: ask-limits
      config:
        asks: 8                      # max concurrent invocations across all roles
        roles: {Work/worker: 2}      # max concurrent invocations for one role

The runtime runs each actor invocation in its own task without built-in
concurrency limits (``docs/runtime.md``). This plugin caps concurrency by
attaching an ``Asking`` listener that holds each invocation until slots are
available. Deployments that omit ``ask-limits`` run unbounded.

``Limits`` implements the listener and ``AskLimits`` mounts it on the runtime.
Because the plugin relies solely on ``Asking``, application plugins can gate
invocations on custom resources (such as an available container) the same way.
Specification and rules are in ``docs/limits.md``.

Layer: surface. Imports ``tinderbox.runtime`` and ``firebox`` (the kernel); no
other package imports it.
"""

from tinderbox.limits.plugin import AskLimits, Limits, LimitsConfig, Slots

__all__ = ["AskLimits", "Limits", "LimitsConfig", "Slots"]
