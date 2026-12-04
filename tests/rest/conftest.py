"""What the tests of the HTTP surface share: a deployment with a shop in
it, served by the app, and clients that are signed in."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from rest_data import CUSTOMERS, ORDERS, PLACED, SHOP, signed_in

from tinderbox.knowledge import Ontology
from tinderbox.rest import create_app
from tinderbox.service import KnowledgeService

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture(scope="session")
def document() -> Any:
    """The document of the returns desk's protocol, with its verdict."""
    return json.loads((ROOT / "examples" / "returns-desk" / "refund.protocol.json").read_text(encoding="utf-8"))


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    """A deployment that its operator made from a shell: the ontology of
    the shop, and nothing else."""
    where = tmp_path / "deployment"
    KnowledgeService.create(where, Ontology.model_validate(SHOP)).close()
    return where


@pytest.fixture
def app(directory: Path) -> Iterator[TestClient]:
    """The app over the deployment, with no caller signed in."""
    with TestClient(create_app(lambda: KnowledgeService.open(directory))) as client:
        yield client


@pytest.fixture
def owner_key(directory: Path) -> str:
    """The operator made one principal from the shell: ``owner``, who may
    do everything, to the knowledge and to the administration."""
    import asyncio

    async def make() -> str:
        with KnowledgeService.open(directory) as service:
            admin = service.administration
            for scope in ("*:*", "knowledge.ontology:*", "gate.grants:*", "identity.principals:*"):
                await admin.grant("owner", scope)
            key = await admin.add("owner")
            await admin.bind("owner", "owner")
            return key

    return asyncio.run(make())


@pytest.fixture
def client(app: TestClient, owner_key: str) -> TestClient:
    """A client signed in as ``owner``, over a shop that was written
    through the app."""
    app.headers.update(signed_in(app, "owner", owner_key))
    changes: list[dict[str, Any]] = [{"op": "put", "type": "Customer", "properties": one} for one in CUSTOMERS]
    changes += [{"op": "put", "type": "Order", "properties": one} for one in ORDERS]
    changes += [{"op": "link", "source": {"type": "Order", "id": name}, "type": "placed_by", "target": {"type": "Customer", "id": by}} for name, by in PLACED.items()]
    assert app.post("/batch", json=changes).status_code == 204
    return app
