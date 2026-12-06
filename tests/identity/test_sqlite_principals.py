"""The SQLite principal store: the rules of every principal store, and
what is its own (``docs/identity.md``, PRINCIPAL-1 to PRINCIPAL-3)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import principal_rules
import pytest

from tinderbox.identity import InvalidPrincipalStoreError, SqlitePrincipalStore


@pytest.fixture
def make(tmp_path: Path):  # type: ignore[no-untyped-def]
    made: list[SqlitePrincipalStore] = []

    def one() -> SqlitePrincipalStore:
        made.append(SqlitePrincipalStore.create(tmp_path / f"principals-{len(made)}.sqlite"))
        return made[-1]

    yield one
    for store in made:
        store.close()


@pytest.mark.parametrize("rule", [getattr(principal_rules, name) for name in sorted(dir(principal_rules)) if name.startswith("principal_")], ids=lambda rule: rule.__name__)
def test_the_sqlite_principal_store_holds_each_rule_of_a_principal_store(rule, make) -> None:  # type: ignore[no-untyped-def]
    rule(make)


def test_principal_3_a_store_that_is_opened_again_has_what_it_had_and_the_file_is_its_alone(tmp_path: Path) -> None:
    path = tmp_path / "principals.sqlite"
    with SqlitePrincipalStore.create(path) as store:
        principal_rules.seeded(lambda: store)
    with SqlitePrincipalStore.open(path) as again:
        assert again.principals() == ["desk-agent", "loader"] and again.roles("desk-agent") == ["Order/seller", "Refund/support"]
    connection = sqlite3.connect(path)
    # No table of tokens: a token is kept nowhere.
    assert [name for (name,) in connection.execute("select name from sqlite_master where type = 'table' order by name")] == ["bindings", "principals"]
    connection.close()
    with pytest.raises(FileExistsError):
        SqlitePrincipalStore.create(path)
    with pytest.raises(FileNotFoundError):
        SqlitePrincipalStore.open(tmp_path / "nowhere.sqlite")
    (tmp_path / "text.sqlite").write_text("not a database")
    with pytest.raises(InvalidPrincipalStoreError, match="is not a database"):
        SqlitePrincipalStore.open(tmp_path / "text.sqlite")
    sqlite3.connect(tmp_path / "other.sqlite").execute("create table principals (name, key)").connection.close()
    with pytest.raises(InvalidPrincipalStoreError, match="is not a principal store of form 1"):
        SqlitePrincipalStore.open(tmp_path / "other.sqlite")
