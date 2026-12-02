"""What the tests of the host share: two protocols, a log, and the example
of the returns desk as a module."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from flint.ail import Charters
from flint.document import ProtocolDocument
from flint.model.protocol import Protocol

from tinderbox.log import SqliteLog

ROOT = Path(__file__).resolve().parents[2]
DESK = ROOT / "examples" / "returns-desk" / "desk.py"

ORDER = """
protocol Order {
  roles { buyer: Agent; seller: Agent; }
  bindings {
    orderId: String @key @external;
    budget: Decimal(8, 2) @external;
    item: String;
    price: Decimal(8, 2);
  }
  messages {
    buyer -> seller.Ask { in orderId; in budget; out item; }
    seller -> buyer.Quote { in orderId; in item; out price; }
  }
}
"""


@pytest.fixture(scope="session")
def desk() -> ModuleType:
    """``examples/returns-desk/desk.py``: its protocol, its fillers, and how
    it begins a return."""
    spec = importlib.util.spec_from_file_location("returns_desk", DESK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def refund(desk: ModuleType) -> Protocol:
    """The protocol of the returns desk: five roles, no external parameter."""
    return desk.protocol()


@pytest.fixture(scope="session")
def order() -> Protocol:
    """A protocol with a seed: an external key and an external value."""
    return ProtocolDocument.from_json(Charters().documents(ORDER)["Order"]).protocol


@pytest.fixture
def log(tmp_path: Path) -> Iterator[SqliteLog]:
    with SqliteLog.create(tmp_path / "log.sqlite") as made:
        yield made
