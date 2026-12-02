"""A deployment from a shell.

    python -m tinderbox.kernel plan tinderbox.yml          # what would be mounted, in which order
    python -m tinderbox.kernel run tinderbox.yml           # mount, run until a task ends, unmount
    python -m tinderbox.kernel run tinderbox.yml --patch local.yml
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from tinderbox.kernel.config import load, plugins
from tinderbox.kernel.kernel import GRACE, Kernel


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tinderbox.kernel", description="Mount the plugins of a deployment file.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, said in (("plan", "print the plugins in the order of mounting, with what each needs and provides"), ("run", "mount the plugins, run until a task of one ends, and unmount them")):
        command = commands.add_parser(name, help=said)
        command.add_argument("file", help="the root file of the deployment, a YAML list of entries")
        command.add_argument("--patch", action="append", default=[], help="a patch to lay over it; can be given more than once")
        command.add_argument("--grace", type=float, default=GRACE, help="seconds that a task has to end when it is asked to, before it is cancelled")
    return parser


def kernel_of(file: str, patches: Sequence[str], grace: float = GRACE) -> Kernel:
    """The kernel of a deployment file.  A path in a plugin's settings is
    taken from the directory of that file."""
    return Kernel(plugins(load(file, *patches)), root=Path(file).resolve().parent, grace=grace)


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        kernel = kernel_of(options.file, options.patch, options.grace)
        if options.command == "plan":
            for id in kernel.order():
                plugin = kernel.plugins[id]
                needs = ", ".join(one.__name__ for one in plugin.needs) or "nothing"
                provides = ", ".join(one.__name__ for one in plugin.provides) or "nothing"
                print(f"{id}: {type(plugin).__name__}, needs {needs}, provides {provides}")
            return 0
        asyncio.run(kernel.run())
    except KeyboardInterrupt:
        return 0
    except (OSError, LookupError, ValueError, RuntimeError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
