"""Single-file SQLite implementation of ``Store``.

Uses three fixed core tables regardless of ontology—``entities``,
``attributes``, and ``links``—where ``attributes`` stores each property's
canonical JSON alongside dedicated ``text`` and ``number`` comparison columns.
Additional tables store the FTS5 trigram index (``search``), the single-row
ontology document (``ontology``), and opaque consumer marks (``marks``).

The SQLite file is owned exclusively by this store. ``SqliteStore.create``
stamps ``PRAGMA application_id`` (``APPLICATION_ID``) and ``PRAGMA user_version``
(``FORM``); ``SqliteStore.open`` raises ``InvalidStoreError`` if either does not match.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import JsonValue

from tinderbox.knowledge.model import (
    DEFAULT_SCOPE,
    AuthorityTier,
    EntityVersion,
    Link,
    RecordStatus,
    Ref,
    decode_grounding,
)
from tinderbox.knowledge.selection import Condition, Group, Selection
from tinderbox.knowledge.store import AddLink, Candidate, DropEntity, DropLink, SetEntity, Write

APPLICATION_ID = 0x544B4E57
"""SQLite ``application_id`` magic number marking a Tinderbox knowledge store (``"TKNW"``)."""

FORM = 6
"""Database schema version stored in ``PRAGMA user_version``; ``open`` auto-upgrades forms 3, 4, and 5 and rejects others."""

_VERSION_TABLES = (
    """CREATE TABLE entity_versions (
           seq INTEGER PRIMARY KEY,
           type TEXT NOT NULL,
           id TEXT NOT NULL,
           version INTEGER NOT NULL,
           op TEXT NOT NULL,
           properties TEXT,
           scope TEXT NOT NULL DEFAULT 'default',
           tier TEXT NOT NULL DEFAULT 'bronze',
           status TEXT NOT NULL DEFAULT 'active',
           valid_from TEXT NOT NULL,
           valid_to TEXT,
           recorded_at TEXT NOT NULL,
           superseded_at TEXT,
           authored_by TEXT,
           grounding TEXT)""",
    "CREATE INDEX entity_versions_ref ON entity_versions (type, id, version)",
    "CREATE INDEX entity_versions_tx ON entity_versions (type, id, recorded_at, superseded_at)",
    "CREATE INDEX entity_versions_tier ON entity_versions (type, tier, status)",
    "CREATE INDEX entity_versions_scope ON entity_versions (type, scope, tier, status)",
)

_TABLES = (
    "CREATE TABLE entities (type TEXT NOT NULL, id TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'default', PRIMARY KEY (type, id)) WITHOUT ROWID",
    "CREATE INDEX entities_scope ON entities (type, scope, id)",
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
    *_VERSION_TABLES,
)

_TIERS_AT_LEAST: dict[str, tuple[str, ...]] = {
    "gold": ("gold",),
    "silver": ("gold", "silver"),
    "bronze": ("gold", "silver", "bronze"),
}


def _iso_utc(dt: datetime | None = None) -> str:
    ts = (dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _norm_iso_utc(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return raw.strip()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return _iso_utc(dt)


def _bump_timestamp(candidate: str, previous: str | None) -> str:
    if previous is None or candidate > previous:
        return candidate
    base = previous[:-1] + "+00:00" if previous.endswith("Z") else previous
    try:
        dt = datetime.fromisoformat(base) + timedelta(microseconds=1)
        return _iso_utc(dt)
    except ValueError:
        return candidate

_SQL = {"=": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


class InvalidStoreError(Exception):
    """Raised when a file is not a Tinderbox knowledge store or has an incompatible schema version."""


class SqliteStore:
    """Single-file SQLite ``Store`` implementation.

    Use ``create`` to initialize a new database file and ``open`` to open an
    existing one.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    @classmethod
    def create(cls, path: str | Path) -> Self:
        """Create and initialize a new SQLite knowledge store at *path*.

        Raises:
            FileExistsError: If *path* already exists.
        """
        file_path = Path(path)
        if file_path.exists():
            raise FileExistsError(f"{file_path} is there already")
        connection = cls._connect(file_path)
        connection.execute("PRAGMA journal_mode = WAL")
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        """Open an existing SQLite knowledge store at *path*.

        Raises:
            FileNotFoundError: If *path* does not exist.
            InvalidStoreError: If *path* is not a valid SQLite store matching
                ``APPLICATION_ID`` and ``FORM``.
        """
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"{file_path} is not there")
        connection = cls._connect(file_path)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise InvalidStoreError(f"{file_path} is not a database: {error}") from error
        if application != APPLICATION_ID or form not in (3, 4, 5, FORM):
            connection.close()
            raise InvalidStoreError(f"{file_path} is not a knowledge store of form {FORM}")
        if form == 3:
            cls._upgrade_3_to_5(connection)
            cls._upgrade_5_to_6(connection)
        elif form == 4:
            cls._upgrade_4_to_5(connection)
            cls._upgrade_5_to_6(connection)
        elif form == 5:
            cls._upgrade_5_to_6(connection)
        return cls(connection)

    @staticmethod
    def _upgrade_3_to_5(connection: sqlite3.Connection) -> None:
        """Upgrade a form-3 store in place by adding ``entity_versions`` and backfilling v1 rows."""
        now = _iso_utc()
        with connection:
            for statement in _VERSION_TABLES:
                connection.execute(statement)
            refs = list(connection.execute("SELECT type, id FROM entities ORDER BY type, id"))
            for etype, eid in refs:
                rows = connection.execute("SELECT name, value FROM attributes WHERE type = ? AND id = ? ORDER BY name", (etype, eid))
                props = {name: json.loads(value) for name, value in rows}
                raw_tier = props.get("tier")
                tier = raw_tier if raw_tier in ("bronze", "silver", "gold") else "silver"
                raw_status = props.get("status")
                status = raw_status if raw_status in ("active", "superseded", "revoked", "expired") else "active"
                vfrom = _norm_iso_utc(props.get("valid_from")) if isinstance(props.get("valid_from"), str) else None
                vto = _norm_iso_utc(props.get("valid_to")) if isinstance(props.get("valid_to"), str) else None
                authored_by = str(props["authored_by"]) if isinstance(props.get("authored_by"), str) else None
                grounding = str(props["grounding"]) if isinstance(props.get("grounding"), str) else None
                connection.execute(
                    """INSERT INTO entity_versions
                       (type, id, version, op, properties, tier, status, valid_from, valid_to, recorded_at, superseded_at, authored_by, grounding)
                       VALUES (?, ?, 1, 'put', ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
                    (etype, eid, json.dumps(props, ensure_ascii=False), tier, status, vfrom or now, vto, now, authored_by, grounding),
                )
            connection.execute("PRAGMA user_version = 5")

    @staticmethod
    def _upgrade_4_to_5(connection: sqlite3.Connection) -> None:
        """Upgrade a form-4 store in place by renaming ``entity_history`` to ``entity_versions``."""
        with connection:
            connection.execute("DROP INDEX IF EXISTS entity_history_ref")
            connection.execute("DROP INDEX IF EXISTS entity_history_tx")
            connection.execute("DROP INDEX IF EXISTS entity_history_tier")
            connection.execute("ALTER TABLE entity_history RENAME TO entity_versions")
            for statement in _VERSION_TABLES[1:4]:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 5")

    @staticmethod
    def _upgrade_5_to_6(connection: sqlite3.Connection) -> None:
        """Upgrade a form-5 store in place by adding ``scope`` columns and indexes."""
        with connection:
            ent_cols = {row[1] for row in connection.execute("PRAGMA table_info(entities)")}
            if "scope" not in ent_cols:
                connection.execute("ALTER TABLE entities ADD COLUMN scope TEXT NOT NULL DEFAULT 'default'")
            connection.execute("CREATE INDEX IF NOT EXISTS entities_scope ON entities (type, scope, id)")
            ver_cols = {row[1] for row in connection.execute("PRAGMA table_info(entity_versions)")}
            if "scope" not in ver_cols:
                connection.execute("ALTER TABLE entity_versions ADD COLUMN scope TEXT NOT NULL DEFAULT 'default'")
            connection.execute("CREATE INDEX IF NOT EXISTS entity_versions_scope ON entity_versions (type, scope, tier, status)")
            connection.execute(f"PRAGMA user_version = {FORM}")

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        # Share one connection across worker threads, serialized by self._lock.
        return sqlite3.connect(path, check_same_thread=False)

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
            # Commit the ontology document and all migration writes atomically.
            connection.execute("INSERT OR REPLACE INTO ontology VALUES (1, ?)", (json.dumps(document, ensure_ascii=False),))
            self._execute_writes(connection, writes)

    def apply(self, writes: Sequence[Write], mark: tuple[str, JsonValue] | None = None) -> None:
        with self._lock, self._connection as connection:
            # Commit all writes and the optional mark atomically.
            self._execute_writes(connection, writes)
            if mark is not None:
                connection.execute("INSERT OR REPLACE INTO marks VALUES (?, ?)", (mark[0], json.dumps(mark[1], ensure_ascii=False)))

    def mark(self, name: str) -> JsonValue | None:
        with self._lock:
            row = self._connection.execute("SELECT document FROM marks WHERE name = ?", (name,)).fetchone()
            return None if row is None else json.loads(row[0])

    def _execute_writes(self, connection: sqlite3.Connection, writes: Sequence[Write]) -> None:
        for write in writes:
            if isinstance(write, SetEntity):
                self._upsert_entity(connection, write)
            elif isinstance(write, DropEntity):
                self._delete_entity(connection, write)
            elif isinstance(write, AddLink):
                connection.execute("INSERT OR IGNORE INTO links VALUES (?, ?, ?, ?, ?)", self._link_row(write.link))
            elif isinstance(write, DropLink):
                connection.execute(
                    "DELETE FROM links WHERE source_type = ? AND source_id = ? AND type = ? AND target_type = ? AND target_id = ?",
                    self._link_row(write.link),
                )
            else:
                raise TypeError(f"{write!r} is not a write")

    def _upsert_entity(self, connection: sqlite3.Connection, write: SetEntity) -> None:
        key = (write.ref.type, write.ref.id)
        prev = connection.execute(
            """SELECT version, scope, tier, status, valid_from, valid_to, recorded_at, authored_by, grounding
               FROM entity_versions WHERE type = ? AND id = ? ORDER BY version DESC LIMIT 1""",
            key,
        ).fetchone()
        prev_ver = int(prev[0]) if prev is not None else 0
        prev_scope = prev[1] if prev is not None else DEFAULT_SCOPE
        prev_tier = prev[2] if prev is not None else "bronze"
        prev_status = prev[3] if prev is not None else "active"
        prev_vfrom = prev[4] if prev is not None else None
        prev_vto = prev[5] if prev is not None else None
        prev_rec = prev[6] if prev is not None else None
        prev_author = prev[7] if prev is not None else None
        prev_ground = prev[8] if prev is not None else None

        scope = write.scope if write.scope is not None else prev_scope
        connection.execute(
            "INSERT INTO entities (type, id, scope) VALUES (?, ?, ?) ON CONFLICT(type, id) DO UPDATE SET scope = excluded.scope",
            (*key, scope),
        )
        connection.execute("DELETE FROM attributes WHERE type = ? AND id = ?", key)
        connection.execute("DELETE FROM search WHERE type = ? AND id = ?", key)
        connection.executemany(
            "INSERT INTO attributes VALUES (?, ?, ?, ?, ?, ?)",
            [(*key, name, json.dumps(cell.value, ensure_ascii=False), cell.text, cell.number) for name, cell in write.cells.items()],
        )
        connection.executemany("INSERT INTO search VALUES (?, ?, ?, ?)", [(*key, name, text) for name, text in write.texts.items()])

        props = {name: cell.value for name, cell in write.cells.items()}
        rec_at = _bump_timestamp(_norm_iso_utc(write.recorded_at) or _iso_utc(), prev_rec)

        # System medallion, scope & bi-temporal columns are strictly owned by SetEntity / entity_versions,
        # completely isolated from domain properties in `attributes`.
        tier = write.tier or prev_tier
        status = write.status or (prev_status if prev is not None and prev_status == "active" else "active")
        valid_from = _norm_iso_utc(write.valid_from) or prev_vfrom or rec_at
        if write.clear_valid_to:
            valid_to = None
        elif write.valid_to is not None:
            valid_to = _norm_iso_utc(write.valid_to)
        else:
            valid_to = prev_vto
        authored_by = write.authored_by if write.authored_by is not None else prev_author
        grounding = write.grounding if write.grounding is not None else prev_ground

        connection.execute(
            "UPDATE entity_versions SET superseded_at = ? WHERE type = ? AND id = ? AND superseded_at IS NULL",
            (rec_at, *key),
        )
        connection.execute(
            """INSERT INTO entity_versions
               (type, id, version, op, properties, scope, tier, status, valid_from, valid_to, recorded_at, superseded_at, authored_by, grounding)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
            (
                *key,
                prev_ver + 1,
                write.op,
                json.dumps(props, ensure_ascii=False),
                scope,
                tier,
                status,
                valid_from,
                valid_to,
                rec_at,
                authored_by,
                grounding,
            ),
        )

    @staticmethod
    def _delete_entity(connection: sqlite3.Connection, write: DropEntity) -> None:
        key = (write.ref.type, write.ref.id)
        for table in ("entities", "attributes", "search"):
            connection.execute(f"DELETE FROM {table} WHERE type = ? AND id = ?", key)
        connection.execute("DELETE FROM links WHERE (source_type = ? AND source_id = ?) OR (target_type = ? AND target_id = ?)", (*key, *key))

        prev = connection.execute(
            """SELECT version, scope, tier, valid_from, recorded_at, authored_by, grounding
               FROM entity_versions WHERE type = ? AND id = ? ORDER BY version DESC LIMIT 1""",
            key,
        ).fetchone()
        if prev is not None:
            rec_at = _bump_timestamp(_norm_iso_utc(write.recorded_at) or _iso_utc(), prev[4])
            connection.execute(
                "UPDATE entity_versions SET superseded_at = ? WHERE type = ? AND id = ? AND superseded_at IS NULL",
                (rec_at, *key),
            )
            connection.execute(
                """INSERT INTO entity_versions
                   (type, id, version, op, properties, scope, tier, status, valid_from, valid_to, recorded_at, superseded_at, authored_by, grounding)
                   VALUES (?, ?, ?, 'delete', NULL, ?, ?, 'revoked', ?, ?, ?, NULL, ?, ?)""",
                (*key, int(prev[0]) + 1, prev[1], prev[2], prev[3], rec_at, rec_at, write.authored_by or prev[5], prev[6]),
            )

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

    def entity_scope(self, ref: Ref) -> str | None:
        with self._lock:
            row = self._connection.execute("SELECT scope FROM entities WHERE type = ? AND id = ?", (ref.type, ref.id)).fetchone()
            return None if row is None else str(row[0])

    def list_scopes(self, type: str | None = None) -> list[str]:
        with self._lock:
            if type is not None:
                rows = self._connection.execute("SELECT DISTINCT scope FROM entities WHERE type = ? ORDER BY scope ASC", (type,))
            else:
                rows = self._connection.execute("SELECT DISTINCT scope FROM entities ORDER BY scope ASC")
            return [str(scope) for (scope,) in rows]

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        arguments: list[Any] = [selection.type]
        sql = "SELECT e.id FROM entities e WHERE e.type = ?"
        if selection.scopes is not None:
            if len(selection.scopes) == 0:
                return []
            sql += f" AND e.scope IN ({', '.join('?' for _ in selection.scopes)})"
            arguments.extend(selection.scopes)
        for node in selection.where:
            sql += " AND " + self._compile_where(node, arguments)
        orders = []
        for order in selection.order:
            arguments.append(order.name)
            nulls = "" if order.nulls is None else f" NULLS {order.nulls.upper()}"
            orders.append(f"({self._attribute_subquery(order.column)}) {'DESC' if order.descending else 'ASC'}{nulls}")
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
    def _attribute_subquery(column: str) -> str:
        """Return a scalar subquery selecting ``a.<column>`` (``text`` or ``number``) for entity ``e``.

        Expects the property name as a single bound SQL parameter.
        """
        return f"SELECT a.{column} FROM attributes a WHERE a.type = e.type AND a.id = e.id AND a.name = ?"

    def _compile_where(self, node: Condition | Group, arguments: list[Any]) -> str:
        if isinstance(node, Group):
            inner = f" {node.conjunction.upper()} ".join(self._compile_where(child, arguments) for child in node.children) or "1"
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
            # GLOB is case-sensitive; escape its literal '?' and '[' wildcards while keeping '*'.
            arguments.append("".join(f"[{one}]" if one in "?[" else one for one in str(node.value)))
            test = f"{column} GLOB ?"
        elif node.compare == "ilike":
            arguments.append(str(node.value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%"))
            test = f"{column} LIKE ? ESCAPE '\\'"
        else:
            arguments.append(node.value)
            test = f"{column} {_SQL[node.compare]} ?"
        # Negated conditions require the property to be present with a non-matching value.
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

    def candidates(
        self,
        trigrams: Sequence[str],
        type: str | None,
        limit: int,
        *,
        scopes: Sequence[str] | None = None,
    ) -> list[Candidate]:
        if len(trigrams) == 0:
            return []
        scope_list = list(scopes) if scopes is not None else None
        if scope_list is not None and len(scope_list) == 0:
            return []
        match = "body : (" + " OR ".join('"' + trigram.replace('"', '""') + '"' for trigram in trigrams) + ")"
        if scope_list is None:
            sql, arguments = "SELECT type, id, name, body FROM search WHERE search MATCH ?", [match]
            if type is not None:
                sql += " AND type = ?"
                arguments.append(type)
            order_col = "rank"
        else:
            sql = (
                "SELECT s.type, s.id, s.name, s.body FROM search s "
                "JOIN entities e ON e.type = s.type AND e.id = s.id "
                f"WHERE search MATCH ? AND e.scope IN ({', '.join('?' for _ in scope_list)})"
            )
            arguments = [match, *scope_list]
            if type is not None:
                sql += " AND s.type = ?"
                arguments.append(type)
            order_col = "s.rank"
        with self._lock:
            rows = self._connection.execute(f"{sql} ORDER BY {order_col} LIMIT ?", [*arguments, limit])
            return [Candidate(ref=Ref(type=type_, id=id), name=name, text=text) for type_, id, name, text in rows]

    def reachable(
        self,
        start: Ref,
        types: Sequence[str] | None = None,
        *,
        incoming: bool = False,
        max_depth: int | None = None,
        scopes: Sequence[str] | None = None,
        allowed_types: Sequence[str] | None = None,
    ) -> list[tuple[Ref, int]]:
        if max_depth is not None and max_depth < 1:
            raise ValueError("max_depth must be at least 1")
        rel_list = list(dict.fromkeys(types)) if types is not None else None
        if rel_list is not None and not rel_list:
            return []
        scope_list = list(dict.fromkeys(scopes)) if scopes is not None else None
        if scope_list is not None and not scope_list:
            return []
        allowed_list = list(dict.fromkeys(allowed_types)) if allowed_types is not None else None
        if allowed_list is not None and not allowed_list:
            return []

        from_t, from_i = ("target_type", "target_id") if incoming else ("source_type", "source_id")
        to_t, to_i = ("source_type", "source_id") if incoming else ("target_type", "target_id")

        with self._lock:
            exists = self._connection.execute(
                "SELECT 1 FROM entities WHERE type = ? AND id = ?", (start.type, start.id)
            ).fetchone()
            if exists is None:
                return []

            visited: set[Ref] = {start}
            frontier: list[Ref] = [start]
            results: list[tuple[Ref, int]] = []
            depth = 0
            # Step hop-by-hop with batched indexed SQL joins: O(V + E), immune to cyclic/diamond blowup
            # and portable across SQL engines without recursive-CTE path hacks.
            while frontier and (max_depth is None or depth < max_depth):
                depth += 1
                next_frontier: list[Ref] = []
                for offset in range(0, len(frontier), 200):
                    chunk = frontier[offset : offset + 200]
                    pair_clause = " OR ".join(f"(l.{from_t} = ? AND l.{from_i} = ?)" for _ in chunk)
                    args: list[Any] = []
                    for ref in chunk:
                        args.extend((ref.type, ref.id))
                    where_parts = [f"({pair_clause})"]
                    if rel_list is not None:
                        where_parts.append(f"l.type IN ({', '.join('?' for _ in rel_list)})")
                        args.extend(rel_list)
                    if allowed_list is not None:
                        where_parts.append(f"e.type IN ({', '.join('?' for _ in allowed_list)})")
                        args.extend(allowed_list)
                    if scope_list is not None:
                        where_parts.append(f"e.scope IN ({', '.join('?' for _ in scope_list)})")
                        args.extend(scope_list)
                    sql = (
                        f"SELECT DISTINCT e.type, e.id FROM links l "
                        f"JOIN entities e ON e.type = l.{to_t} AND e.id = l.{to_i} "
                        f"WHERE {' AND '.join(where_parts)}"
                    )
                    for nxt_type, nxt_id in self._connection.execute(sql, args):
                        nxt = Ref(type=nxt_type, id=nxt_id)
                        if nxt not in visited:
                            visited.add(nxt)
                            results.append((nxt, depth))
                            next_frontier.append(nxt)
                frontier = next_frontier

        results.sort(key=lambda item: (item[1], item[0].type, item[0].id))
        return results

    # -- bi-temporal & medallion history reads -----------------------------------------

    _VERSION_COLS = (
        "seq, type, id, version, op, properties, scope, tier, status, valid_from, valid_to,"
        " recorded_at, superseded_at, authored_by, grounding"
    )

    @staticmethod
    def _row_to_version(row: tuple[Any, ...]) -> EntityVersion:
        summary, detail = decode_grounding(row[14])
        return EntityVersion(
            seq=int(row[0]),
            type=row[1],
            id=row[2],
            version=int(row[3]),
            op=row[4],
            properties=None if row[5] is None else json.loads(row[5]),
            scope=row[6],
            tier=row[7],
            status=row[8],
            valid_from=row[9],
            valid_to=row[10],
            recorded_at=row[11],
            superseded_at=row[12],
            authored_by=row[13],
            grounding=summary,
            grounding_detail=detail,
        )

    def history(self, ref: Ref) -> list[EntityVersion]:
        with self._lock:
            rows = self._connection.execute(
                f"SELECT {self._VERSION_COLS} FROM entity_versions WHERE type = ? AND id = ? ORDER BY version ASC",
                (ref.type, ref.id),
            )
            return [self._row_to_version(row) for row in rows]

    def version_at(self, ref: Ref, *, valid_at: str | None = None, recorded_at: str | None = None) -> EntityVersion | None:
        tx = _norm_iso_utc(recorded_at)
        vt = _norm_iso_utc(valid_at)
        sql = f"SELECT {self._VERSION_COLS} FROM entity_versions WHERE type = ? AND id = ?"
        args: list[Any] = [ref.type, ref.id]
        if tx is not None:
            sql += " AND recorded_at <= ? AND (superseded_at IS NULL OR superseded_at > ?)"
            args.extend([tx, tx])
        else:
            sql += " AND superseded_at IS NULL"
        if vt is not None:
            sql += " AND op != 'delete' AND status = 'active' AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)"
            args.extend([vt, vt])
        sql += " ORDER BY version DESC LIMIT 1"
        with self._lock:
            row = self._connection.execute(sql, args).fetchone()
            return None if row is None else self._row_to_version(row)

    def versions(
        self,
        type: str,
        *,
        tier: AuthorityTier | None = None,
        min_tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        valid_at: str | None = None,
        recorded_at: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntityVersion]:
        tx = _norm_iso_utc(recorded_at)
        vt = _norm_iso_utc(valid_at)
        sql = f"SELECT {self._VERSION_COLS} FROM entity_versions WHERE type = ?"
        args: list[Any] = [type]
        if tx is not None:
            sql += " AND recorded_at <= ? AND (superseded_at IS NULL OR superseded_at > ?)"
            args.extend([tx, tx])
        else:
            sql += " AND superseded_at IS NULL"
        if scopes is not None:
            scope_list = list(scopes)
            if not scope_list:
                return []
            sql += f" AND scope IN ({', '.join('?' for _ in scope_list)})"
            args.extend(scope_list)
        if tier is not None:
            sql += " AND tier = ?"
            args.append(tier)
        if min_tier is not None:
            allowed = _TIERS_AT_LEAST[min_tier]
            sql += f" AND tier IN ({', '.join('?' for _ in allowed)})"
            args.extend(allowed)
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        if vt is not None:
            sql += " AND op != 'delete' AND status = 'active' AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)"
            args.extend([vt, vt])
        else:
            sql += " AND op != 'delete'"
        sql += " ORDER BY CASE tier WHEN 'gold' THEN 0 WHEN 'silver' THEN 1 ELSE 2 END, id ASC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        with self._lock:
            rows = self._connection.execute(sql, args)
            return [self._row_to_version(row) for row in rows]

    def history_since(
        self,
        after_seq: int = 0,
        *,
        types: Sequence[str] | None = None,
        tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 100,
    ) -> list[EntityVersion]:
        sql = f"SELECT {self._VERSION_COLS} FROM entity_versions WHERE seq > ? AND op != 'delete'"
        args: list[Any] = [after_seq]
        if types is not None:
            type_list = list(types)
            if not type_list:
                return []
            sql += f" AND type IN ({', '.join('?' for _ in type_list)})"
            args.extend(type_list)
        if scopes is not None:
            scope_list = list(scopes)
            if not scope_list:
                return []
            sql += f" AND scope IN ({', '.join('?' for _ in scope_list)})"
            args.extend(scope_list)
        if tier is not None:
            sql += " AND tier = ?"
            args.append(tier)
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        sql += " ORDER BY seq ASC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._connection.execute(sql, args)
            return [self._row_to_version(row) for row in rows]
