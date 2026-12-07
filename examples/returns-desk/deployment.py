"""What ``tinderbox.yml`` names beside Tinderbox's own plugins, and the
shop's knowledge base from a shell.

    - id: returns
      name: deployment:Returns
      config:
        returns: 4

``Returns`` stands for whatever begins an enactment in a real deployment:
a person at a form, or a message from another system.  It begins each
return that the log does not have, through the host of the runtime.  Then
it watches: when each return is done, its task ends, and with it the run
of the kernel.  A return whose turn is parked is not waited for; the run
then ends as an error, which names how many turns are parked.

    python deployment.py kb --returns 4

makes the knowledge base that the deployment file names: an order for
each return, the shop's policy, the role ``Refund/support`` with the
scopes to read orders, policies and returns, and the role ``bridge`` with
the scopes to write returns.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import agent_desk  # noqa: E402  # the module beside this file
import desk  # noqa: E402  # the module beside this file

from charter.engine import Engine  # noqa: E402
from charter.model.protocol import Protocol  # noqa: E402

from firebox import Context, Plugin, PluginConfig  # noqa: E402
from tinderbox.runtime import Runtime  # noqa: E402

logger = logging.getLogger("returns")


class ReturnsConfig(PluginConfig):
    returns: int = 1
    """How many returns there are to be."""
    wait: bool = True
    """Whether the run ends when each return is done.  With ``false`` it
    goes on until it is stopped."""
    look: float = 0.5
    """Seconds between two looks at the log."""


class Returns(Plugin[ReturnsConfig]):
    """Begins the returns, and ends the run when each is done."""

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        protocol, _ = runtime.role("Refund/customer")
        for name in desk.begin(runtime.host, protocol, self.config.returns):
            logger.info("%s RequestReturn", name)
        if self.config.wait:
            ctx.spawn(lambda: self.watch(ctx, runtime, protocol))

    async def watch(self, ctx: Context, runtime: Runtime, protocol: Protocol) -> None:
        """Look at the log until each return is done or has a parked
        turn, and then end the run: without an error when each is done,
        and with one when a turn is parked."""
        engine = Engine(protocol)
        while True:
            records = desk.whole(protocol, runtime.log)
            done = {name for name, record in records.items() if engine.done(record)}
            parked = {turn["keys"]["returnId"] for turn in runtime.parked()}
            if len(records) > 0 and done | parked >= set(records):
                for name in sorted(done):
                    logger.info("done %s", name)
                if len(parked - done) > 0:
                    ctx.home.fail(RuntimeError(f"{len(parked - done)} of {len(records)} returns have a parked turn: {', '.join(sorted(parked - done))}"))
                else:
                    ctx.home.finish()
                return
            await asyncio.sleep(self.config.look)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the knowledge base of the shop: an order for each return, and the policy.")
    parser.add_argument("directory", type=Path, help="the directory of the knowledge base; it must not be there")
    parser.add_argument("--returns", type=int, default=4, help="how many returns there are to be, and so how many orders")
    options = parser.parse_args(arguments)
    if options.directory.exists():
        print(f"{options.directory} is there already", file=sys.stderr)
        return 1
    asyncio.run(agent_desk.shop(options.directory, options.returns)).close()
    print(f"made {options.directory}: {options.returns} orders, the policy, Refund/support with the scopes to read, and bridge with the scopes to write returns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
