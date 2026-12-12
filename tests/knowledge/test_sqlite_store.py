"""The SQLite store: the rules of every store, and what is its own."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import store_rules

from tinderbox.knowledge import InvalidStoreError, Ref, SqliteStore


@pytest.fixture
def make(tmp_path: Path):  # type: ignore[no-untyped-def]
    made: list[SqliteStore] = []

    def one() -> SqliteStore:
        made.append(SqliteStore.create(tmp_path / f"store-{len(made)}.sqlite"))
        return made[-1]

    yield one
    for store in made:
        store.close()


@pytest.mark.parametrize("rule", [getattr(store_rules, name) for name in sorted(dir(store_rules)) if name.startswith("store_")], ids=lambda rule: rule.__name__)
def test_the_sqlite_store_holds_each_rule_of_a_store(rule, make) -> None:  # type: ignore[no-untyped-def]
    rule(make)


def test_store_6_a_store_that_is_opened_again_has_what_was_written_and_a_file_that_is_no_store_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "knowledge.sqlite"
    with SqliteStore.create(path) as store:
        store_rules.seeded(lambda: store)
    with SqliteStore.open(path) as again:
        assert again.entity(Ref(type="Order", id="O-1")) == {"note": "Trail shoes", "price": 89.9}
        assert len(again.links(None, None, None)) == 2 and len(again.candidates(["sho"], None, 10)) == 1
    with pytest.raises(FileExistsError):
        SqliteStore.create(path)
    with pytest.raises(FileNotFoundError):
        SqliteStore.open(tmp_path / "nowhere.sqlite")
    (tmp_path / "text.sqlite").write_text("not a database")
    with pytest.raises(InvalidStoreError, match="is not a database"):
        SqliteStore.open(tmp_path / "text.sqlite")
    sqlite3.connect(tmp_path / "other.sqlite").execute("create table t (x)").connection.close()
    with pytest.raises(InvalidStoreError, match="is not a knowledge store of form 5"):
        SqliteStore.open(tmp_path / "other.sqlite")


def test_store_7_the_store_has_three_tables_and_the_index_whatever_the_ontology_says(tmp_path: Path) -> None:
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        store_rules.seeded(lambda: store)
    connection = sqlite3.connect(tmp_path / "knowledge.sqlite")
    tables = [name for (name,) in connection.execute("select name from sqlite_master where type = 'table' and name not like 'search_%' order by name")]
    connection.close()
    # No table for an entity type.  The ontology and the marks are documents that the store keeps and does not read.
    assert tables == ["attributes", "entities", "entity_versions", "links", "marks", "ontology", "search"]


def test_store_8_what_is_no_write_is_refused_and_the_writes_before_it_are_not_made(tmp_path: Path) -> None:
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        store_rules.seeded(lambda: store)
        with pytest.raises(TypeError, match="is not a write"):
            store.apply([store_rules.entity("Order", "O-8", price=store_rules.number(1.0)), "drop everything"])  # type: ignore[list-item]
        assert store.entity(Ref(type="Order", id="O-8")) is None
