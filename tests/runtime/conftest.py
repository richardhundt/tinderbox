"""What the tests of the runtime share: the protocol of the returns desk,
and a log."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from charter.model.protocol import Protocol
from runtime_data import DESK

from tinderbox.log import SqliteLog


@pytest.fixture(scope="session")
def refund() -> Protocol:
    """The protocol of the returns desk: five roles."""
    return DESK.protocol()


@pytest.fixture
def log(tmp_path: Path) -> Iterator[SqliteLog]:
    with SqliteLog.create(tmp_path / "log.sqlite") as made:
        yield made
