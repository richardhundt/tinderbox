"""The returns desk with a language model at support: the agent harness
acts as that role, and the functions of ``desk.py`` as the others.

    python examples/returns-desk/agent_desk.py desk.sqlite \\
        --url http://host:8000/v1 --model the-model --returns 4 --show

The model works first: it reads the order and the shop's policy with two
tools, which only read.  Then it decides, and its answer is held to the
messages that support can send now.  ``--prompts`` names a folder of
templates that replace Tinderbox's.  ``--show`` prints what the model said
and did.  A key for the endpoint is read from the environment variable
that ``--key-env`` names; it is printed nowhere.

With ``--knowledge DIR`` the model reads the shop's knowledge base and not
the two functions: its tools are ``tinderbox.tools.KnowledgeTools`` over
the knowledge service of that directory, which is made and filled when it
is not there.  The role ``Refund/support`` is granted the scopes to read
orders, policies and returns, and nothing else; the model is told what it may read
by the first of its tools.

A turn that fails is asked again, ``--attempts`` times in all, when the
failure can pass: the endpoint was not reached, or the model gave no
message.  A turn that is given up, and one that the endpoint refuses, is
parked, and the operator is told: here, a line that begins ``PARKED``.
That is in the log: start again with the same file and the turn is still
parked.  ``--release`` has each parked turn asked again.

The model is Pydantic AI's, for an endpoint that speaks OpenAI's chat
completions.  This file puts three components together: the log, the host and
the actors; with ``--knowledge``, the knowledge service and its tools as
well.  The components do not know each other.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import desk  # noqa: E402  # the module beside this file

from charter.engine import Engine  # noqa: E402
from charter.engine.types import Transaction  # noqa: E402
from charter.model.protocol import Protocol  # noqa: E402
from pydantic_ai.messages import ModelMessage, TextPart, ToolCallPart  # noqa: E402
from pydantic_ai.models.openai import OpenAIChatModel  # noqa: E402
from pydantic_ai.providers.openai import OpenAIProvider  # noqa: E402
from pydantic_ai.settings import ModelSettings  # noqa: E402
from pydantic_ai.usage import UsageLimits  # noqa: E402

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, Prompts, TurnContext  # noqa: E402
from tinderbox.host import Dispatcher, Host, Parked, RetryPolicy  # noqa: E402
from tinderbox.knowledge import Ontology  # noqa: E402
from tinderbox.log import SqliteLog  # noqa: E402
from tinderbox.service import KnowledgeService  # noqa: E402
from tinderbox.tools import KnowledgeTools  # noqa: E402

BRIEF = "You work at the returns desk of a shop that sells running shoes. Decide by the shop's policy and by the order, which your tools read."

POLICY = (
    "An item that was worn is not taken back: reject the return, with the settlement 'none'. "
    "An unworn item is taken back within 30 days of its delivery: approve the return, and give a label of the form DHL-RET-<returnId>. "
    "When the carrier has received the item, refund the price of the order. A refund of more than 200.00 is escalated to finance."
)

KNOWLEDGE_BRIEF = (
    "You work at the returns desk of a shop that sells running shoes. Decide by the shop's policy and by the order. "
    "Both are in the knowledge base, which your tools read: the Order by its id, and the Policy with the id 'returns'."
)

SHOP = {
    "entity_types": [
        {
            "label": "Order",
            "description": "An order of the shop.",
            "properties": [
                {"name": "order_id", "identity": True, "description": "The shop's order number, such as O-1"},
                {"name": "item", "required": True},
                {"name": "price", "type": "decimal", "required": True},
                {"name": "delivered", "type": "date", "description": "The day the order was delivered"},
            ],
        },
        {
            "label": "Policy",
            "description": "A policy of the shop, as text.",
            "properties": [{"name": "policy_id", "identity": True}, {"name": "text", "required": True}],
        },
        {
            # Nobody writes a return by hand: the bridge writes one from the messages of the desk (tinderbox.yml).
            "label": "Return",
            "description": "A return of an item of an order, as the returns desk has dealt with it so far.",
            "properties": [
                {"name": "return_id", "identity": True, "description": "The number of the return, such as R-1"},
                {"name": "item", "required": True},
                {"name": "reason", "description": "What the customer wrote"},
                {"name": "decision", "description": "approved or rejected"},
                {"name": "label", "description": "The label for sending the item back"},
                {"name": "received", "type": "datetime", "description": "When the carrier had the item"},
                {"name": "amount", "type": "decimal", "description": "What was refunded, or handed to finance"},
                {"name": "settlement"},
            ],
        },
    ],
    "relationships": [{"type": "of_order", "source": "Return", "target": "Order", "description": "The order that the returned item was of"}],
}

INSTRUCTIONS = {
    "Approve": "Take the item back. 'decision' is 'approved'.",
    "Reject": "Do not take the item back. 'decision' is 'rejected'; 'rejection' says why.",
    "Refund": "Pay the price of the order back. 'amount' is the price.",
    "Escalate": "Hand the refund to finance. 'escalation' says why; 'amount' is the price.",
}


def order(order_id: str) -> dict[str, str]:
    """Read an order of the shop: the item, its price and the day it was delivered.

    Args:
        order_id: The id of the order, such as O-1.
    """
    if not order_id.startswith("O-") or not order_id[2:].isdigit():
        return {"error": "there is no such order"}
    # Each fourth order is of a pair that costs more than finance lets support refund.
    price = "249.00" if int(order_id[2:]) % 4 == 0 else "89.90"
    return {"orderId": order_id, "item": "Trail Runner shoes, size 44", "price": price, "delivered": "2026-10-28"}


def policy() -> str:
    """Read the shop's policy on returns and refunds."""
    return POLICY


async def shop(directory: Path, returns: int) -> KnowledgeService:
    """The knowledge service of the shop.  When the directory is not
    there, it is made: an order for each return, the policy, and the role
    of support with the scopes to read both."""
    if directory.exists():
        return KnowledgeService.open(directory)
    service = KnowledgeService.create(directory, Ontology.model_validate(SHOP))
    for number in range(1, returns + 1):
        read = order(f"O-{number}")
        await service.knowledge.put("Order", {"order_id": read["orderId"], "item": read["item"], "price": read["price"], "delivered": read["delivered"]})
    await service.knowledge.put("Policy", {"policy_id": "returns", "text": POLICY})
    await service.administration.load(json.loads(desk.DOCUMENT.read_text(encoding="utf-8")))
    for scope in ("Order:read", "Policy:read", "Return:read"):
        await service.administration.grant("Refund/support", scope)
    # The bridge of tinderbox.yml writes the returns, as a role of its own: to write a return, to read the order
    # that it links it to, and to keep its mark.
    for scope in ("Return:write", "Order:read", "knowledge.marks:read", "knowledge.marks:write"):
        await service.administration.grant("bridge", scope)
    return service


class Shown(AgentActor):
    """The actor, printing what the model said and did in each step."""

    async def work(self, context: TurnContext) -> list[ModelMessage]:
        messages = await super().work(context)
        for message in messages:
            for part in message.parts:
                if isinstance(part, ToolCallPart):
                    print(f"  [work] calls {part.tool_name}({part.args_as_json_str()})", file=sys.stderr, flush=True)
                elif isinstance(part, TextPart):
                    print(f"  [work] {part.content}", file=sys.stderr, flush=True)
        return messages

    async def decide(self, context: TurnContext, history: Sequence[ModelMessage]) -> Transaction:
        given = await super().decide(context, history)
        print(f"  [decide] {json.dumps(given, ensure_ascii=False)}", file=sys.stderr, flush=True)
        return given


def tell(parked: Parked) -> None:
    """Tell the operator of a parked turn.  A deployment would send this
    somewhere that a person reads."""
    print(f"PARKED {json.dumps(parked, ensure_ascii=False)}", file=sys.stderr, flush=True)


async def run(options: argparse.Namespace) -> int:
    key = os.environ[options.key_env] if options.key_env else None
    model = OpenAIChatModel(options.model, provider=OpenAIProvider(base_url=options.url, api_key=key))
    of = desk.protocol()
    engine = Engine(of)
    knowledge = await shop(options.knowledge, options.returns) if options.knowledge else None
    support = (Shown if options.show else AgentActor)(
        of,
        model,
        brief=BRIEF if knowledge is None else KNOWLEDGE_BRIEF,
        instructions=INSTRUCTIONS,
        prompts=Prompts(directory=options.prompts),
        tools=[order, policy] if knowledge is None else [],
        toolsets=[] if knowledge is None else [KnowledgeTools(knowledge)],
        limits=UsageLimits(request_limit=options.steps, tool_calls_limit=options.tool_calls),
        settings=ModelSettings(temperature=0.0, timeout=options.timeout, parallel_tool_calls=False),
    )
    try:
        return await _desk(options, of, engine, support)
    finally:
        if knowledge is not None:
            knowledge.close()


async def _desk(options: argparse.Namespace, of: Protocol, engine: Engine, support: AgentActor) -> int:
    with SqliteLog.open(options.log) if options.log.exists() else SqliteLog.create(options.log) as log:
        host = Host(log, [(of, role) for role in desk.ROLES])
        others = [actor for actor in desk.actors(of) if actor[1] != "support"]
        retries = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=options.attempts, delay=options.delay)
        dispatcher = Dispatcher(host, log, [*others, (of, "support", support)], policy=retries, escalate=tell)
        for name in desk.begin(host, of, options.returns):
            print(f"{name} RequestReturn", flush=True)
        if options.release:
            for parked in dispatcher.parked():
                dispatcher.release(parked["protocol"], parked["role"], parked["keys"])
                print(f"released {parked['keys']['returnId']} {parked['role']}", flush=True)
        failed = 0
        async for asked in dispatcher.run():
            if asked["failed"] is not None:
                failed += asked["failed"]["retry_after"] is None
                print(f"{asked['keys']['returnId']} {asked['role']} failed at ask {asked['attempt']}: {json.dumps(asked['failed'])}", file=sys.stderr, flush=True)
            elif asked["submitted"] is not None:
                outcome = asked["submitted"]["outcome"]
                said = json.dumps(outcome["out"], ensure_ascii=False) if outcome["outcome"] == "accepted" else json.dumps(outcome)
                print(f"{asked['keys']['returnId']} {asked['role']} {outcome.get('message', 'not accepted')} {said}", flush=True)
        records = desk.whole(of, log)
        for name in sorted(records):
            print(f"done {name} {json.dumps(engine.done(records[name]))}", flush=True)
        return 0 if failed == 0 and len(dispatcher.parked()) == 0 and all(engine.done(record) for record in records.values()) else 1


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The returns desk with a language model at support.")
    parser.add_argument("log", type=Path)
    parser.add_argument("--url", required=True, help="the endpoint, up to and without /chat/completions")
    parser.add_argument("--model", required=True, help="the name of the model at the endpoint")
    parser.add_argument("--key-env", help="the environment variable that has a key for the endpoint")
    parser.add_argument("--returns", type=int, default=1, help="how many returns there are to be")
    parser.add_argument("--steps", type=int, default=6, help="requests that the model can make while it works in one turn")
    parser.add_argument("--tool-calls", type=int, help="tool calls that the model can make in one turn; no limit when it is left out")
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds that one request to the model may take")
    parser.add_argument("--attempts", type=int, default=3, help="times that a turn is asked when its failure can pass")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds before a turn that failed is asked again; twice as long each time")
    parser.add_argument("--release", action="store_true", help="have each parked turn asked again")
    parser.add_argument("--prompts", type=Path, help="a folder of templates that replace Tinderbox's")
    parser.add_argument("--show", action="store_true", help="print what the model said and did")
    parser.add_argument("--knowledge", type=Path, help="the directory of a knowledge service that the model reads with its tools; made and filled when it is not there")
    return asyncio.run(run(parser.parse_args(arguments)))


if __name__ == "__main__":
    sys.exit(main())
