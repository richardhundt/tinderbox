"""The returns desk with a person at the counter: the person acts as one
role through a web page, and the functions of ``desk.py`` as the others.

    python examples/returns-desk/counter.py desk.sqlite --role support --port 8765

The page shows a form for each message that the role can send now.  What
the person posts is a transaction; the engine decides, and the page shows
its answer when it is not ``accepted``.  After an accepted message the
other roles are asked as the log says.

It is an example and not a component: it has no sign-in, and whoever opens the
page is the role.  It puts the log, the host and the actors together.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).parent))

import desk  # noqa: E402  # the module beside this file

from tinderbox.actors import form, transaction  # noqa: E402
from tinderbox.host import Dispatcher, Host, Turn  # noqa: E402
from tinderbox.log import SqliteLog  # noqa: E402

INSTRUCTIONS: dict[str, str] = json.loads(desk.DOCUMENT.read_text(encoding="utf-8"))["head"].get("instructions", {})


class Counter:
    """The desk with one role at the counter.  It holds the host, and it
    answers a ``GET`` with the page and a ``POST`` with what became of it."""

    def __init__(self, log: SqliteLog, role: str) -> None:
        if role not in desk.ROLES:
            raise ValueError(f"{role!r} is not a role of the returns desk")
        self.protocol = desk.protocol()
        self.role = role
        self.host = Host(log, [(self.protocol, name) for name in desk.ROLES])
        others = [actor for actor in desk.actors(self.protocol) if actor[1] != role]
        self.dispatcher = Dispatcher(self.host, log, others)

    def turns(self) -> list[Turn]:
        """The turns of the role: each enactment that it can send in, and
        the turn that begins one, when the role can begin one."""
        found = self.protocol.content_hash
        opening = self.host.opening(found, self.role)
        return self.host.turns(found, self.role) + ([] if opening is None else [opening])

    def page(self, notice: str = "") -> str:
        parts = [f"<!doctype html>\n<html><head><meta charset=\"utf-8\"><title>Returns desk: {escape(self.role)}</title></head><body>"]
        parts.append(f"<h1>Returns desk: {escape(self.role)}</h1>")
        if notice != "":
            parts.append(f'<p role="alert">{escape(notice)}</p>')
        turns = self.turns()
        if len(turns) == 0:
            parts.append("<p>Nothing to do now.</p>")
        for turn in turns:
            name = turn["record"]["entry"].get("returnId")
            parts.append(f"<h2>{escape('A new return' if name is None else 'Return ' + name)}</h2>")
            parts.append(form(self.protocol, turn, action="/send", instructions=INSTRUCTIONS))
        if self.role != "customer":
            parts.append('<form method="post" action="/begin"><p><button type="submit">A customer opens a return</button></p></form>')
        parts.append("</body></html>")
        return "\n".join(parts)

    def begin(self) -> None:
        """A customer, who is not at the counter, opens the next return."""
        have = len(self.host.records(self.protocol.content_hash, "customer"))
        desk.begin(self.host, self.protocol, have + 1)
        self.ask_the_others()

    def send(self, fields: dict[str, str]) -> str:
        """Submit what the person posted.  A notice for the page: empty
        when the engine accepted the message."""
        for turn in self.turns():
            try:
                given = transaction(self.protocol, turn, fields)
            except ValueError:
                continue
            outcome = self.host.submit(self.role, given, envelope={"by": "a person at the counter"})["outcome"]
            if outcome["outcome"] != "accepted":
                return "Not sent: " + json.dumps(outcome, ensure_ascii=False)
            self.ask_the_others()
            return ""
        return "That form is out of date: the role cannot send that message now."

    def ask_the_others(self) -> None:
        """The other roles are asked as the log says, to its end.  The
        role at the counter has no actor: the log waits for the person.
        The server of this example is not a coroutine, so each call has a
        loop of its own; that is enough for actors that are functions."""
        asyncio.run(self._ask())

    async def _ask(self) -> None:
        count = 0
        async for _ in self.dispatcher.run():
            count += 1
            if count == 1000:
                raise RuntimeError("the other roles were asked 1000 times and the log has not ended")


def server(counter: Counter, port: int) -> HTTPServer:
    """An HTTP server for *counter* on this machine, at *port*; 0 takes a
    free one."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/":
                self.send_error(404)
                return
            self._page(counter.page())

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8")
            fields = {name: values[0] for name, values in parse_qs(body, keep_blank_values=True).items()}
            if self.path == "/begin":
                counter.begin()
            elif self.path == "/send":
                notice = counter.send(fields)
                if notice != "":
                    self._page(counter.page(notice))
                    return
            else:
                self.send_error(404)
                return
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

        def _page(self, text: str) -> None:
            body = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="The returns desk with a person at the counter.")
    parser.add_argument("log", type=Path)
    parser.add_argument("--role", default="support", choices=desk.ROLES)
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    with SqliteLog.open(options.log) if options.log.exists() else SqliteLog.create(options.log) as log:
        serving = server(Counter(log, options.role), options.port)
        print(f"http://127.0.0.1:{serving.server_address[1]}/", flush=True)
        try:
            serving.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            serving.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
