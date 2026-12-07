"""The returns desk on one host: five roles, a log in a file.

    python examples/returns-desk/desk.py desk.sqlite --returns 2

The process makes the log when the file is not there, begins each return
that the log does not have, and asks the actors as the log says.  It
prints a line for each message that the engine accepts, and at the end a
line for each return that says whether it is done.

Stop the process at any moment and start it again with the same file: it
goes on from the log.  It keeps nothing else.

This file puts two components together, the log and the host, with charter.
The components do not know each other.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import aclosing
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import charter.document
from charter.engine import Engine
from charter.engine.types import Record, Template
from charter.model.protocol import Protocol

from tinderbox.host import FORM, Dispatcher, Host, Registration, Turn
from tinderbox.log import Log, SqliteLog

DOCUMENT = Path(__file__).parent / "refund.protocol.json"
ROLES = ("customer", "support", "carrier", "payments", "finance")


def protocol() -> Protocol:
    """The protocol of the returns desk.  The loader refuses the document
    unless a verdict in it shows the protocol safe."""
    return charter.document.load(json.loads(DOCUMENT.read_text(encoding="utf-8")))


# -- the actors: one function for each role ---------------------------------------


def _named(templates: list[Template], message: str) -> Template | None:
    return next((template for template in templates if template["message"] == message), None)


def customer(turn: Turn) -> Any:
    templates = turn["templates"]
    if (template := _named(templates, "Ship")) is not None:
        return Engine.fill(template, {"shippedAt": "2026-11-04T09:00:00Z"})
    return None


def support(turn: Turn) -> Any:
    """Decides on what each message reads: the item and the reason for the
    decision, the receipt for the refund."""
    templates = turn["templates"]
    if (template := _named(templates, "Approve")) is not None:
        if "worn" in template["in"]["reason"].lower():
            reject = _named(templates, "Reject")
            assert reject is not None
            return Engine.fill(reject, {"decision": "rejected", "rejection": "The item has been worn.", "settlement": "none"})
        return Engine.fill(template, {"decision": "approved", "label": "DHL-RET-" + template["keys"]["returnId"]})
    if (template := _named(templates, "Refund")) is not None:
        return Engine.fill(template, {"amount": "89.90"})
    return None


def carrier(turn: Turn) -> Any:
    templates = turn["templates"]
    if (template := _named(templates, "Received")) is not None:
        return Engine.fill(template, {"receivedAt": "2026-11-05T15:30:00Z"})
    return None


def payments(turn: Turn) -> Any:
    templates = turn["templates"]
    if (template := _named(templates, "Refunded")) is not None:
        return Engine.fill(template, {"transactionId": "TX-" + template["keys"]["returnId"], "settlement": "refunded"})
    return None


def finance(turn: Turn) -> Any:
    templates = turn["templates"]
    if (template := _named(templates, "Authorize")) is not None:
        return Engine.fill(template, {"authorization": "FIN-0001"})
    return None


def actors(of: Protocol) -> list[Registration]:
    return [(of, "customer", customer), (of, "support", support), (of, "carrier", carrier), (of, "payments", payments), (of, "finance", finance)]


# -- beginning a return, and asking whether it is done -----------------------------


def request(number: int) -> dict[str, str]:
    """What the customer writes to begin return *number*.  Each third
    return is of a worn item, which support rejects."""
    worn = number % 3 == 2
    return {
        "returnId": f"R-{number}",
        "orderId": f"O-{number}",
        "item": "Trail Runner shoes, size 44",
        "reason": "Worn twice, then too small" if worn else "A full size too small",
    }


def begin(host: Host, of: Protocol, count: int) -> list[str]:
    """Begin each of the first *count* returns that the customer has no
    record of.  The names of the ones begun."""
    found = of.content_hash
    have = {record["entry"]["returnId"] for record in host.records(found, "customer")}
    begun: list[str] = []
    for number in range(1, count + 1):
        values = request(number)
        if values["returnId"] in have:
            continue
        opening = host.opening(found, "customer")
        assert opening is not None
        template = _named(opening["templates"], "RequestReturn")
        assert template is not None
        result = host.submit("customer", Engine.fill(template, values), envelope={"by": "desk.py"})
        assert result["outcome"]["outcome"] == "accepted", result
        begun.append(values["returnId"])
    return begun


def whole(of: Protocol, log: Log) -> dict[str, Record]:
    """For each return, the record that has each message of it in the log,
    whichever role sent or received it.  The log has a message twice when
    this host has both its sender and its receiver; the second is a
    duplicate."""
    engine = Engine(of)
    records: dict[str, Record] = {}
    start = 0
    while len(entries := log.read(start, 500)) > 0:
        for kept in entries:
            if kept.value["form"] != FORM:
                continue  # an entry of a turn that is parked or released
            message = kept.value["message"]
            name = message["keys"]["returnId"]
            record = records.get(name, engine.initial_record({}))
            records[name] = engine.apply(record, engine.receive(record, message))
        start = entries[-1].offset + 1
    return records


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The returns desk on one host, with a log in a file.")
    parser.add_argument("log", type=Path)
    parser.add_argument("--returns", type=int, default=1, help="how many returns there are to be")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds to wait after each message")
    parser.add_argument("--limit", type=int, default=1000, help="times that an actor is asked, at most")
    return asyncio.run(run(parser.parse_args(arguments)))


async def run(options: argparse.Namespace) -> int:
    of = protocol()
    engine = Engine(of)
    with SqliteLog.open(options.log) if options.log.exists() else SqliteLog.create(options.log) as log:
        host = Host(log, [(of, role) for role in ROLES])
        dispatcher = Dispatcher(host, log, actors(of))
        print(f"started at offset {log.end()}", flush=True)
        for name in begin(host, of, options.returns):
            print(f"{name} RequestReturn", flush=True)
            await asyncio.sleep(options.pause)
        # First each role that has something to send in a return that was left unfinished;
        # then, entry by entry, the role that each new entry is for.
        count = 0
        async with aclosing(dispatcher.run()) as asks:
            async for asked in asks:
                if asked["submitted"] is not None:
                    outcome = asked["submitted"]["outcome"]
                    if outcome["outcome"] != "accepted":
                        print(f"not accepted: {json.dumps(outcome)}", file=sys.stderr)
                        return 2
                    print(f"{outcome['keys']['returnId']} {outcome['message']}", flush=True)
                    await asyncio.sleep(options.pause)
                count += 1
                if count == options.limit:
                    break
        records = whole(of, log)
        for name in sorted(records):
            print(f"done {name} {json.dumps(engine.done(records[name]))}", flush=True)
        return 0 if len(records) > 0 and all(engine.done(record) for record in records.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
