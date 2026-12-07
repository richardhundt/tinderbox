"""The example with a person at the counter, over HTTP: a page is fetched,
its form is posted, and the log has the message."""

from __future__ import annotations

import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest
from conftest import forms

from tinderbox.log import SqliteLog

LIMIT = 10.0
"""Seconds that one request of a test may take."""


class Desk:
    """A counter that serves on a free port of this machine, and a client
    that fetches a page and posts a form as a browser does."""

    def __init__(self, counter: ModuleType, log: SqliteLog, role: str) -> None:
        self.counter = counter.Counter(log, role)
        self.serving = counter.server(self.counter, 0)
        self.thread = threading.Thread(target=self.serving.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.serving.server_address[1]}"

    def close(self) -> None:
        self.serving.shutdown()
        self.thread.join(LIMIT)
        self.serving.server_close()

    def get(self, path: str = "/") -> str:
        with urllib.request.urlopen(self.base + path, timeout=LIMIT) as response:
            return response.read().decode("utf-8")

    def post(self, path: str, fields: dict[str, str]) -> str:
        """Post *fields*, follow the redirect, and give the page."""
        body = urllib.parse.urlencode(fields).encode("utf-8")
        with urllib.request.urlopen(urllib.request.Request(self.base + path, data=body), timeout=LIMIT) as response:
            return response.read().decode("utf-8")


@pytest.fixture
def support(counter: ModuleType, log: SqliteLog) -> Iterator[Desk]:
    desk = Desk(counter, log, "support")
    yield desk
    desk.close()


def named(page: str, message: str) -> dict[str, Any]:
    return next(found for found in forms(page) if found["hidden"].get("message") == message)


def kinds(log: SqliteLog) -> list[tuple[str, str, str]]:
    return [(kept.value["kind"], kept.value["role"], kept.value["message"]["message"]) for kept in log.read(0, 1000) if kept.value["form"] == "host.entry/1"]


def test_a_person_acts_as_support_and_the_other_roles_go_on(support: Desk, log: SqliteLog) -> None:
    page = support.get()
    assert "<h1>Returns desk: support</h1>" in page and "<p>Nothing to do now.</p>" in page
    assert [found["action"] for found in forms(page)] == ["/begin"]

    page = support.post("/begin", {})
    assert "<h2>Return R-1</h2>" in page and "Nothing to do now." not in page
    assert [found["hidden"].get("message") for found in forms(page)] == ["Approve", "Reject", None]

    approve = named(page, "Approve")
    page = support.post(approve["action"], {**approve["hidden"], "out.decision": "approved", "out.label": "DHL-RET-1"})
    # The customer shipped and the carrier received, by their functions.  Now support can refund or escalate.
    assert [found["hidden"].get("message") for found in forms(page)] == ["Escalate", "Refund", None]
    # The time is shown in the normal form that charter keeps it in.
    assert "<dt>receivedAt</dt><dd>2026-11-05T15:30:00.000000Z</dd>" in page

    refund = named(page, "Refund")
    page = support.post(refund["action"], {**refund["hidden"], "out.amount": "89.9"})
    assert "<p>Nothing to do now.</p>" in page
    assert kinds(log)[0::2] == [
        ("sent", "customer", "RequestReturn"), ("sent", "support", "Approve"), ("sent", "customer", "Ship"),
        ("sent", "carrier", "Received"), ("sent", "support", "Refund"), ("sent", "payments", "Refunded"),
    ]
    by = [kept.value["envelope"] for kept in log.read(0, 1000) if kept.value["kind"] == "sent" and kept.value["role"] == "support"]
    assert by == [{"by": "a person at the counter"}] * 2
    # The amount is kept with the places that the charter declares.
    assert log.read(9, 1)[0].value["message"]["out"] == {"amount": "89.90"}


def test_what_the_engine_does_not_accept_is_shown_and_nothing_is_written(support: Desk, log: SqliteLog) -> None:
    page = support.post("/begin", {})
    approve = named(page, "Approve")
    page = support.post(approve["action"], {**approve["hidden"], "out.decision": "approved", "out.label": "DHL-RET-1"})
    end = log.end()

    refund = named(page, "Refund")
    page = support.post(refund["action"], {**refund["hidden"], "out.amount": "a lot"})
    assert '<p role="alert">Not sent: {&quot;outcome&quot;: &quot;malformed&quot;, &quot;problems&quot;: [{&quot;problem&quot;: &quot;wrong type&quot;, &quot;at&quot;: [&quot;out&quot;, &quot;amount&quot;]}]}</p>' in page
    # The form is there again, and the person can post it once more.
    assert named(page, "Refund")["hidden"] == refund["hidden"]

    # The form of a message that the role can no longer send.
    page = support.post(approve["action"], {**approve["hidden"], "out.decision": "approved", "out.label": "DHL-RET-2"})
    assert "That form is out of date" in page
    assert log.end() == end

    with pytest.raises(urllib.error.HTTPError) as refused:
        support.get("/elsewhere")
    assert refused.value.code == 404


def test_a_person_who_acts_as_the_customer_begins_a_return_with_a_form(counter: ModuleType, log: SqliteLog) -> None:
    desk = Desk(counter, log, "customer")
    try:
        page = desk.get()
        assert "<h2>A new return</h2>" in page and "<p>Open a return for an item on an order.</p>" in page
        (request,) = forms(page)
        assert sorted(request["inputs"]) == ["out.item", "out.orderId", "out.reason", "out.returnId"]
        page = desk.post(request["action"], {
            **request["hidden"], "out.returnId": "R-77", "out.orderId": "O-77", "out.item": "A lamp", "out.reason": "Worn, and it flickers",
        })
        # Support, a function here, rejected the worn item.  The customer can begin another return.
        assert kinds(log) == [
            ("sent", "customer", "RequestReturn"), ("received", "support", "RequestReturn"),
            ("sent", "support", "Reject"), ("received", "customer", "Reject"),
        ]
        assert [found["hidden"].get("message") for found in forms(page)] == ["RequestReturn"]
    finally:
        desk.close()
