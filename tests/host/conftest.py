"""What the tests of the host share: two protocols, a log, the example of
the returns desk as a module, and the state store that a host is on."""

from __future__ import annotations

import hashlib
import importlib.util
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
from charter.ail import Charters
from charter.document import ProtocolDocument
from charter.model.protocol import Protocol

from tinderbox.host import Host, SqliteState, StateStore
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
    """``examples/returns-desk/desk.py``: its protocol, its actors, and how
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


@pytest.fixture(params=["memory", "sqlite"])
def on_each_state(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Run a test twice: with each host on the rows in memory, as a host
    with no state store is, and with each on a state in a SQLite file.

    For the second, a host that is made with no state gets one in a file
    that goes with its log and its roles.  So a second host on the same
    log with the same roles starts from the state of the first, as a
    process that starts again does; and one with other roles has a state
    of its own.  A test module asks for this with ``usefixtures``: what
    the host does must not depend on where its rows are.
    """
    if request.param == "memory":
        yield "memory"
        return
    opened: list[SqliteState] = []
    plain = Host.__init__

    def with_a_state(self: Host, log: SqliteLog, roles: Iterable[tuple[Protocol, str]], state: StateStore | None = None) -> None:
        taken = list(roles)
        if state is None:
            # A role that is no role of its protocol is the host's to refuse: only its name is read here.
            named = sorted((getattr(protocol, "content_hash", repr(protocol)), role) for protocol, role in taken)
            of = hashlib.sha256(repr(named).encode()).hexdigest()[:12]
            where = tmp_path / f"{log.path.stem}-{of}.state"
            state = SqliteState.open(where) if where.exists() else SqliteState.create(where)
            opened.append(state)
        plain(self, log, taken, state)

    monkeypatch.setattr(Host, "__init__", with_a_state)
    yield "sqlite"
    for state in opened:
        state.close()
