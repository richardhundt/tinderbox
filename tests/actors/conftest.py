"""What the tests of the actors share: the returns desk, a protocol with
each shape of value, and turns of both."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from charter.ail import Charters
from charter.protocol import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol

from tinderbox.log import SqliteLog

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "returns-desk"

SHAPES = """
protocol Shapes {
  roles { asker: Agent; answerer: Agent; }
  bindings {
    id: String @key;
    text: String;
    flag: Boolean;
    count: Integer;
    amount: Decimal(8, 2);
    score: Float;
    day: Date;
    at: DateTime;
    data: JSON;
    note: String?;
    maybe: Boolean?;
    priority: "low" | "normal" | "high";
    size: ("small" | "large")?;
    total: { amount: Decimal; currency: String; };
    tags: String[];
  }
  messages {
    asker -> answerer.Ask { out id; out text; }
    answerer -> asker.Answer {
      in id; in text;
      out flag; out count; out amount; out score; out day; out at; out data;
      out note; out maybe; out priority; out size; out total; out tags;
    }
  }
}
"""


def module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"example_{name}", EXAMPLE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    made = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(made)
    return made


@pytest.fixture(scope="session")
def desk() -> ModuleType:
    return module("desk")


@pytest.fixture(scope="session")
def counter() -> ModuleType:
    return module("counter")


@pytest.fixture(scope="session")
def refund(desk: ModuleType) -> Protocol:
    return desk.protocol()


@pytest.fixture(scope="session")
def shapes() -> Protocol:
    return ProtocolDocument.from_json(Charters().documents(SHAPES)["Shapes"]).protocol


@pytest.fixture(scope="session")
def triage() -> Protocol:
    """The protocol of ``examples/triage``: a role that a decision model can act as."""
    source = (ROOT / "examples" / "triage" / "triage.charter").read_text(encoding="utf-8")
    return ProtocolDocument.from_json(Charters().documents(source)["Triage"]).protocol


@pytest.fixture(scope="session")
def ontology() -> dict[str, Any]:
    return json.loads((ROOT / "examples" / "triage" / "ontology.json").read_text(encoding="utf-8"))


@pytest.fixture
def log(tmp_path: Path) -> Iterator[SqliteLog]:
    with SqliteLog.create(tmp_path / "log.sqlite") as made:
        yield made


def answer_turn(shapes: Protocol, text: str = "t", name: str = "a") -> dict[str, Any]:
    """The turn of the answerer of ``Shapes``, after ``Ask``: one message,
    which supplies a value of each shape.  A turn is data; no host is
    needed to make one."""
    engine = Engine(shapes)
    blank = engine.initial_record({})
    asked = engine.step(blank, Engine.fill(engine.enabled(blank, "asker")[0], {"id": name, "text": text}))
    # The record of the answerer has the one message that it received.
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(asked["outcome"])))
    return {"protocol": shapes.content_hash, "role": "answerer", "templates": engine.enabled(record, "answerer"), "record": record}


class Forms(HTMLParser):
    """The forms of a page, read as a browser reads them: for each, its
    action, the value of each hidden input, and each other input by name
    with its tag and attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        if tag == "form":
            self.forms.append({"action": given.get("action"), "method": given.get("method"), "hidden": {}, "inputs": {}, "options": {}})
        elif tag in ("input", "select", "textarea") and given.get("name") is not None:
            form = self.forms[-1]
            if given.get("type") == "hidden":
                form["hidden"][given["name"]] = given.get("value")
            else:
                form["inputs"][given["name"]] = {"tag": tag, **{name: value for name, value in given.items() if name != "name"}}
                self._select = given["name"] if tag == "select" else None
        elif tag == "option":
            self.forms[-1]["options"].setdefault(self._select, []).append(given.get("value"))


def forms(html: str) -> list[dict[str, Any]]:
    parser = Forms()
    parser.feed(html)
    return parser.forms
