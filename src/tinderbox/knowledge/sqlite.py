"""A store in one SQLite file.

The store has three tables, whatever the ontology says: ``entities``,
``attributes`` and ``links``.  An attribute holds its value as JSON, and
beside it the text or the number that it is compared by, so each kind of
value has a column of its own type.  A fourth table is the search's
trigram index, and a fifth has one row: the ontology, as a document.

The file belongs to this store alone.  ``create`` marks the file as a
knowledge store, and ``open`` raises ``NotAStore`` for a file that is not
marked.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import JsonValue

from tinderbox.knowledge.model import Link, Ref
from tinderbox.knowledge.selection import Condition, Group, Selection
from tinderbox.knowledge.store import AddLink, Candidate, DropEntity, DropLink, SetEntity, Write

APPLICATION_ID = 0x544B4E57
"""The SQLite ``application_id`` that marks a file as a Tinderbox
knowledge store ("TKNW")."""

FORM = 3
"""The form of the tables.  ``open`` raises ``NotAStore`` for a file of
another form."""

_TABLES = (
    "CREATE TABLE entities (type TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY (type, id)) WITHOUT ROWID",
    """CREATE TABLE attributes (
           type TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
           value TEXT NOT NULL, text TEXT, number REAL,
           PRIMARY KEY (type, id, name)) WITHOUT ROWID""",
    "CREATE INDEX attributes_text ON attributes (type, name, text)",
    "CREATE INDEX attributes_number ON attributes (type, name, number)",
    """CREATE TABLE links (
           source_type TEXT NOT NULL, source_id TEXT NOT NULL, type TEXT NOT NULL,
           target_type TEXT NOT NULL, target_id TEXT NOT NULL,
           PRIMARY KEY (source_type, source_id, type, target_type, target_id)) WITHOUT ROWID""",
    "CREATE INDEX links_target ON links (target_type, target_id, type)",
    "CREATE TABLE ontology (one INTEGER PRIMARY KEY CHECK (one = 1), document TEXT NOT NULL)",
    "CREATE TABLE marks (name TEXT PRIMARY KEY, document TEXT NOT NULL) WITHOUT ROWID",
    "CREATE VIRTUAL TABLE search USING fts5 (type UNINDEXED, id UNINDEXED, name UNINDEXED, body, tokenize = 'trigram case_sensitive 1')",
)

_SQL = {"=": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


class NotAStore(Exception):
    """Raised when the file is not a Tinderbox knowledge store, or when it
    has another form."""


class SqliteStore:
    """A store in the SQLite file at a path.  ``create`` creates the file,
    and ``open`` opens a file that ``create`` created."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    @classmethod
    def create(cls, path: str | Path) -> Self:
        where = Path(path)
        if where.exists():
            raise FileExistsError(f"{where} is there already")
        connection = cls._connect(where)
        connection.execute("PRAGMA journal_mode = WAL")
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"{where} is not there")
        connection = cls._connect(where)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise NotAStore(f"{where} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise NotAStore(f"{where} is not a knowledge store of form {FORM}")
        return cls(connection)

    @staticmethod
    def _connect(where: Path) -> sqlite3.Connection:
        # One connection, for any thread; the lock keeps one call at a time.
        return sqlite3.connect(where, check_same_thread=False)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- writes ------------------------------------------------------------------------

    def ontology(self) -> JsonValue | None:
        with self._lock:
            row = self._connection.execute("SELECT document FROM ontology").fetchone()
            return None if row is None else json.loads(row[0])

    def set_ontology(self, document: JsonValue, writes: Sequence[Write] = ()) -> None:
        with self._lock, self._connection as connection:
            # One transaction: the document and each write, or none of them.
            connection.execute("INSERT OR REPLACE INTO ontology VALUES (1, ?)", (json.dumps(document, ensure_ascii=False),))
            self._make(connection, writes)

    def apply(self, writes: Sequence[Write], mark: tuple[str, JsonValue] | None = None) -> None:
        with self._lock, self._connection as connection:
            # One transaction: each write and the mark, or none.
            self._make(connection, writes)
            if mark is not None:
                connection.execute("INSERT OR REPLACE INTO marks VALUES (?, ?)", (mark[0], json.dumps(mark[1], ensure_ascii=False)))

    def mark(self, name: str) -> JsonValue | None:
        with self._lock:
            row = self._connection.execute("SELECT document FROM marks WHERE name = ?", (name,)).fetchone()
            return None if row is None else json.loads(row[0])

    def _make(self, connection: sqlite3.Connection, writes: Sequence[Write]) -> None:
        for write in writes:
            if isinstance(write, SetEntity):
                self._set(connection, write)
            elif isinstance(write, DropEntity):
                self._drop(connection, write.ref)
            elif isinstance(write, AddLink):
                connection.execute("INSERT OR IGNORE INTO links VALUES (?, ?, ?, ?, ?)", self._link_row(write.link))
            elif isinstance(write, DropLink):
                connection.execute(
                    "DELETE FROM links WHERE source_type = ? AND source_id = ? AND type = ? AND target_type = ? AND target_id = ?",
                    self._link_row(write.link),
                )
            else:
                raise TypeError(f"{write!r} is not a write")

    def _set(self, connection: sqlite3.Connection, write: SetEntity) -> None:
        key = (write.ref.type, write.ref.id)
        connection.execute("INSERT OR IGNORE INTO entities VALUES (?, ?)", key)
        connection.execute("DELETE FROM attributes WHERE type = ? AND id = ?", key)
        connection.execute("DELETE FROM search WHERE type = ? AND id = ?", key)
        connection.executemany(
            "INSERT INTO attributes VALUES (?, ?, ?, ?, ?, ?)",
            [(*key, name, json.dumps(cell.value, ensure_ascii=False), cell.text, cell.number) for name, cell in write.cells.items()],
        )
        connection.executemany("INSERT INTO search VALUES (?, ?, ?, ?)", [(*key, name, text) for name, text in write.texts.items()])

    @staticmethod
    def _drop(connection: sqlite3.Connection, ref: Ref) -> None:
        key = (ref.type, ref.id)
        for table in ("entities", "attributes", "search"):
            connection.execute(f"DELETE FROM {table} WHERE type = ? AND id = ?", key)
        connection.execute("DELETE FROM links WHERE (source_type = ? AND source_id = ?) OR (target_type = ? AND target_id = ?)", (*key, *key))

    @staticmethod
    def _link_row(link: Link) -> tuple[str, str, str, str, str]:
        return (link.source.type, link.source.id, link.type, link.target.type, link.target.id)

    # -- reads -------------------------------------------------------------------------

    def refs(self) -> list[Ref]:
        with self._lock:
            return [Ref(type=type, id=id) for type, id in self._connection.execute("SELECT type, id FROM entities ORDER BY type, id")]

    def entity(self, ref: Ref) -> dict[str, JsonValue] | None:
        with self._lock:
            if self._connection.execute("SELECT 1 FROM entities WHERE type = ? AND id = ?", (ref.type, ref.id)).fetchone() is None:
                return None
            rows = self._connection.execute("SELECT name, value FROM attributes WHERE type = ? AND id = ? ORDER BY name", (ref.type, ref.id))
            return {name: json.loads(value) for name, value in rows}

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        arguments: list[Any] = [selection.type]
        sql = "SELECT e.id FROM entities e WHERE e.type = ?"
        for node in selection.where:
            sql += " AND " + self._where(node, arguments)
        orders = []
        for order in selection.order:
            arguments.append(order.name)
            nulls = "" if order.nulls is None else f" NULLS {order.nulls.upper()}"
            orders.append(f"({self._cell(order.column)}) {'DESC' if order.descending else 'ASC'}{nulls}")
        sql += " ORDER BY " + ", ".join([*orders, "e.id ASC"]) + " LIMIT ? OFFSET ?"
        arguments += [selection.limit, selection.offset]
        with self._lock:
            ids = [id for (id,) in self._connection.execute(sql, arguments)]
            found = []
            for id in ids:
                ref = Ref(type=selection.type, id=id)
                found.append((ref, self.entity(ref) or {}))
            return found

    @staticmethod
    def _cell(column: str) -> str:
        """Return the SQL that selects the cell of one property of the
        entity ``e``: its text or its number.  The property's name is a
        query parameter."""
        return f"SELECT a.{column} FROM attributes a WHERE a.type = e.type AND a.id = e.id AND a.name = ?"

    def _where(self, node: Condition | Group, arguments: list[Any]) -> str:
        if isinstance(node, Group):
            inner = f" {node.conjunction.upper()} ".join(self._where(child, arguments) for child in node.children) or "1"
            return f"NOT ({inner})" if node.negated else f"({inner})"
        has = "EXISTS (SELECT 1 FROM attributes a WHERE a.type = e.type AND a.id = e.id AND a.name = ?"
        arguments.append(node.name)
        if node.compare == "null":
            return f"{'' if node.negated else 'NOT '}{has})"
        column = f"a.{node.column}"
        if node.compare == "in":
            values = node.value if isinstance(node.value, list) else [node.value]
            arguments += values
            test = f"{column} IN ({', '.join('?' for _ in values)})"
        elif node.compare == "like":
            # GLOB tells capitals from small letters; its own wildcards are taken as they are written.
            arguments.append("".join(f"[{one}]" if one in "?[" else one for one in str(node.value)))
            test = f"{column} GLOB ?"
        elif node.compare == "ilike":
            arguments.append(str(node.value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%"))
            test = f"{column} LIKE ? ESCAPE '\\'"
        else:
            arguments.append(node.value)
            test = f"{column} {_SQL[node.compare]} ?"
        # A negated condition holds for an entity that has the property with another value.
        return f"{has} AND {'NOT ' if node.negated else ''}({test}))"

    def links(self, source: Ref | None, type: str | None, target: Ref | None) -> list[Link]:
        tests, arguments = ["1"], []
        if source is not None:
            tests.append("source_type = ? AND source_id = ?")
            arguments += [source.type, source.id]
        if type is not None:
            tests.append("type = ?")
            arguments.append(type)
        if target is not None:
            tests.append("target_type = ? AND target_id = ?")
            arguments += [target.type, target.id]
        sql = f"SELECT source_type, source_id, type, target_type, target_id FROM links WHERE {' AND '.join(tests)} ORDER BY 1, 2, 3, 4, 5"
        with self._lock:
            return [
                Link(source=Ref(type=source_type, id=source_id), type=link, target=Ref(type=target_type, id=target_id))
                for source_type, source_id, link, target_type, target_id in self._connection.execute(sql, arguments)
            ]

    def candidates(self, trigrams: Sequence[str], type: str | None, limit: int) -> list[Candidate]:
        if len(trigrams) == 0:
            return []
        match = "body : (" + " OR ".join('"' + trigram.replace('"', '""') + '"' for trigram in trigrams) + ")"
        sql, arguments = "SELECT type, id, name, body FROM search WHERE search MATCH ?", [match]
        if type is not None:
            sql += " AND type = ?"
            arguments.append(type)
        with self._lock:
            rows = self._connection.execute(sql + " ORDER BY rank LIMIT ?", [*arguments, limit])
            return [Candidate(ref=Ref(type=type_, id=id), name=name, text=text) for type_, id, name, text in rows]
