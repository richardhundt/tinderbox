"""The SQLite grant store: the rules of every grant store, and what is its
own (``docs/gate.md``, GRANT-1 to GRANT-6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import grant_rules
import pytest

from tinderbox.gate import InvalidGrantStoreError, SqliteGrantStore


@pytest.fixture
def make(tmp_path: Path):  # type: ignore[no-untyped-def]
    made: list[SqliteGrantStore] = []

    def one() -> SqliteGrantStore:
        made.append(SqliteGrantStore.create(tmp_path / f"grants-{len(made)}.sqlite"))
        return made[-1]

    yield one
    for store in made:
        store.close()


@pytest.mark.parametrize("rule", [getattr(grant_rules, name) for name in sorted(dir(grant_rules)) if name.startswith("grant_")], ids=lambda rule: rule.__name__)
def test_the_sqlite_grant_store_holds_each_rule_of_a_grant_store(rule, make) -> None:  # type: ignore[no-untyped-def]
    rule(make)


def test_grant_4_a_store_that_is_opened_again_has_its_grants(tmp_path: Path) -> None:
    path = tmp_path / "grants.sqlite"
    with SqliteGrantStore.create(path) as store:
        grant_rules.seeded(lambda: store).learn("Refund", ["support"])
    with SqliteGrantStore.open(path) as again:
        assert again.scopes("Refund/support") == ["Customer:read", "Order:read"] and len(again.grants()) == 3
        assert again.roles() == [("Refund", "support")]
    with pytest.raises(FileExistsError):
        SqliteGrantStore.create(path)
    with pytest.raises(FileNotFoundError):
        SqliteGrantStore.open(tmp_path / "nowhere.sqlite")


def test_grant_5_the_file_is_the_stores_alone_and_another_file_is_refused(tmp_path: Path) -> None:
    with SqliteGrantStore.create(tmp_path / "grants.sqlite") as store:
        grant_rules.seeded(lambda: store)
    connection = sqlite3.connect(tmp_path / "grants.sqlite")
    assert [name for (name,) in connection.execute("select name from sqlite_master where type = 'table' order by name")] == ["grants", "roles"]
    connection.close()
    (tmp_path / "text.sqlite").write_text("not a database")
    with pytest.raises(InvalidGrantStoreError, match="is not a database"):
        SqliteGrantStore.open(tmp_path / "text.sqlite")
    # A database that is another's, with tables of the same names, is not this store's.
    other = sqlite3.connect(tmp_path / "other.sqlite")
    other.execute("create table grants (role, scope)")
    other.execute("pragma application_id = 1234")
    other.commit()
    other.close()
    with pytest.raises(InvalidGrantStoreError, match="is not a grant store of form 2"):
        SqliteGrantStore.open(tmp_path / "other.sqlite")
