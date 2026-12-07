"""A support desk's tickets, sorted by a decision model.

    python examples/triage/triage.py tickets.sqlite --url http://host:8001/v1 --model the-model --threshold 0.6

A decision model writes no text: it answers typed questions about a state
with probabilities.  The role ``triage`` of ``triage.charter`` supplies
only values that can be chosen, so such a model can act as it: it picks
``Route`` or ``Close``, and each value of the message that it picks.  The
descriptions of the values are in ``ontology.json``.

A pick with less than the probability of ``--threshold`` is not sent: the
turn is parked, and the operator is told, here by a line that begins
``PARKED``.  The model is Pydantic AI's, for an endpoint that speaks
``/v1/systemone``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import charter.document
import charter.verifier.verdict
from charter.ail import Charters
from charter.document import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.models.decision import DecisionModelSettings
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.providers.system_one import SystemOneProvider

from tinderbox.actors import PERMANENT, TRANSIENT, DecisionActor
from tinderbox.host import FORM, Dispatcher, Host, Parked, RetryPolicy
from tinderbox.log import SqliteLog

HERE = Path(__file__).parent
ROLES = ("intake", "triage", "desk")

BRIEF = "You sort the support tickets of a shop that sells accounting software."

INSTRUCTIONS = {
    "urgent": "Must somebody look at this ticket today?",
    "tone": "How does the customer sound?",
    "queue": "Which queue handles this ticket?",
    "reason": "Why does this ticket need no work from the desk?",
}

TICKETS = [
    "I was charged twice for my subscription this month. Please refund one of the charges.",
    "The export to PDF crashes every time since yesterday's update. We have to file our VAT return TODAY and nothing works!",
    "CONGRATULATIONS!!! You have been selected for a FREE cruise. Click here to claim your prize.",
    "I forgot my password and the reset mail never arrives.",
    "Hello, do you also repair washing machines? Mine is leaking.",
]


def protocol() -> Protocol:
    """The protocol, from its charter.  The verifier gives its verdict, and
    the loader refuses a protocol that no verdict shows safe."""
    document = ProtocolDocument.from_json(Charters().documents((HERE / "triage.charter").read_text(encoding="utf-8"))["Triage"])
    verdict: Any = charter.verifier.verdict.verdict(document.protocol, max_states=3000)
    return charter.document.load(document.with_verdict(verdict).to_json())


def tell(parked: Parked) -> None:
    """Tell the operator of a parked turn.  A deployment would send this
    somewhere that a person reads."""
    print(f"PARKED {parked['keys']['ticket']}: {parked['why']}", file=sys.stderr, flush=True)


async def run(options: argparse.Namespace) -> int:
    key = os.environ[options.key_env] if options.key_env else None
    model = SystemOneModel(options.model, provider=SystemOneProvider(base_url=options.url, api_key=key))
    of = protocol()
    found = of.content_hash
    triage = DecisionActor(
        of,
        model,
        "triage",
        brief=BRIEF,
        instructions=INSTRUCTIONS,
        ontology=json.loads((HERE / "ontology.json").read_text(encoding="utf-8")),
        threshold=options.threshold,
        settings=DecisionModelSettings(timeout=options.timeout),
    )
    with SqliteLog.open(options.log) if options.log.exists() else SqliteLog.create(options.log) as log:
        host = Host(log, [(of, role) for role in ROLES])
        policy = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=3, delay=1.0)
        dispatcher = Dispatcher(host, log, [(of, "triage", triage)], policy=policy, escalate=tell)
        have = {record["entry"]["ticket"] for record in host.records(found, "intake")}
        for number, text in enumerate(TICKETS, start=1):
            if f"T-{number}" not in have:
                opening = host.opening(found, "intake")
                assert opening is not None
                host.submit("intake", Engine.fill(opening["templates"][0], {"ticket": f"T-{number}", "text": text}))
        async for asked in dispatcher.run():
            if asked["submitted"] is not None:
                outcome = asked["submitted"]["outcome"]
                print(f"{asked['keys']['ticket']} {outcome.get('message')} {json.dumps(outcome.get('out'), ensure_ascii=False)}", flush=True)
        sent = sum(1 for kept in log.read(0, 10_000) if kept.value["form"] == FORM and kept.value["kind"] == "sent" and kept.value["role"] == "triage")
        print(f"{sent} of {len(TICKETS)} tickets sorted, {len(dispatcher.parked())} parked", flush=True)
        return 0 if len(dispatcher.parked()) == 0 else 1


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A support desk's tickets, sorted by a decision model.")
    parser.add_argument("log", type=Path)
    parser.add_argument("--url", required=True, help="the endpoint, with or without /v1")
    parser.add_argument("--model", required=True, help="the name of the decision model at the endpoint")
    parser.add_argument("--key-env", help="the environment variable that has a key for the endpoint")
    parser.add_argument("--threshold", type=float, help="the least probability of a pick; below it the turn is parked")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds that one request to the model may take")
    return asyncio.run(run(parser.parse_args(arguments)))


if __name__ == "__main__":
    sys.exit(main())
