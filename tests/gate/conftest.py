"""What the tests of the gate share: a protocol in two versions, and a
gate.  Nothing of another component is here."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from charter.ail import Charters
from charter.document import ProtocolDocument
from charter.model.protocol import Protocol

from tinderbox.gate import Gate, SqliteGrantStore

REFUND = """
protocol Refund {
  roles { customer: Agent; support: Agent; }
  bindings {
    returnId: String @key @external;
    reason: String @external;
    answer: String;
  }
  messages {
    customer -> support.Ask { in returnId; in reason; }
    support -> customer.Answer { in returnId; in reason; out answer; }
  }
}
"""

# The same protocol by its name, with one role more: another version of it.
LATER = REFUND.replace("support: Agent; }", "support: Agent; warehouse: Agent; }").replace(
    "out answer; }\n  }", "out answer; }\n    support -> warehouse.Fetch { in returnId; in answer; }\n  }"
)

NOUNS = ["Customer", "Order", "Ticket"]


def compiled(charter: str) -> Protocol:
    return ProtocolDocument.from_json(Charters().documents(charter)["Refund"]).protocol


@pytest.fixture(scope="session")
def refund() -> Protocol:
    """A protocol with the roles ``customer`` and ``support``."""
    return compiled(REFUND)


@pytest.fixture(scope="session")
def later() -> Protocol:
    """A later version of it, of the same name, with the role ``warehouse``
    as well."""
    return compiled(LATER)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteGrantStore]:
    with SqliteGrantStore.create(tmp_path / "grants.sqlite") as made:
        yield made


@pytest.fixture
async def gate(store: SqliteGrantStore, refund: Protocol) -> Gate:
    """A gate with three nouns, with the protocol loaded and no grant."""
    made = Gate(store, nouns=NOUNS)
    await made.load(refund)
    return made
