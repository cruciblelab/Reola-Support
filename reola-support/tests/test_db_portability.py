"""
Tests for CompatPooledMySQLDatabase (server/database.py): the codebase's
19 on_conflict(conflict_target=..., update=...) upsert call sites must
generate valid SQL on every supported backend. Plain peewee raises
ValueError for explicit conflict targets on MySQL, so config.database.type
= "mysql" would crash on the very first settings write without the compat
subclass. SQL generation needs no live server, so this runs everywhere.
"""
import peewee
import pytest

from server.database import CompatPooledMySQLDatabase


class _S(peewee.Model):
    key = peewee.CharField(unique=True)
    value = peewee.TextField()

    class Meta:
        table_name = "settings"


def _upsert_query():
    return _S.insert(key="k", value="v").on_conflict(
        conflict_target=[_S.key], update={_S.value: "v2"},
    )


def test_plain_mysql_rejects_conflict_target():
    """Documents WHY the compat subclass exists: stock peewee MySQL raises
    on the exact query shape every upsert call site in this codebase uses."""
    db = peewee.MySQLDatabase("dummy")
    _S._meta.database = db
    with pytest.raises(ValueError, match="conflict target"):
        db.get_sql_context().sql(_upsert_query()).query()


def test_compat_mysql_generates_on_duplicate_key_update():
    db = CompatPooledMySQLDatabase("dummy")
    _S._meta.database = db
    sql, params = db.get_sql_context().sql(_upsert_query()).query()
    assert "ON DUPLICATE KEY UPDATE" in sql
    assert params == ["k", "v", "v2"]


def test_compat_mysql_still_rejects_conflict_where():
    """A conflict WHERE clause can't be silently dropped without changing
    semantics — that must keep raising loudly, not get eaten."""
    db = CompatPooledMySQLDatabase("dummy")
    _S._meta.database = db
    q = _S.insert(key="k", value="v").on_conflict(
        conflict_target=[_S.key], update={_S.value: "v2"},
        where=(_S.key == "k"),
    )
    with pytest.raises(ValueError):
        db.get_sql_context().sql(q).query()


def test_sqlite_unchanged():
    """The compat class only exists for MySQL — the default SQLite path
    still emits Postgres-style ON CONFLICT with the explicit target."""
    db = peewee.SqliteDatabase(":memory:")
    _S._meta.database = db
    sql, _ = db.get_sql_context().sql(_upsert_query()).query()
    assert 'ON CONFLICT ("key") DO UPDATE' in sql
