from __future__ import annotations

import pytest
from sqlalchemy import Table, inspect
from sqlalchemy.engine.reflection import Inspector

from src.shared.db import get_engine
from src.shared.models import Base

@pytest.fixture(scope="module")
def db_inspector() -> Inspector:
    try:
        inspector = inspect(get_engine())
        inspector.get_table_names()
    except Exception as exc:
        pytest.skip(f"БД недоступна: {exc}")
    return inspector

_TABLES = sorted(Base.metadata.tables.values(), key=lambda t: t.name)

@pytest.mark.parametrize("table", _TABLES, ids=lambda t: t.name)
def test_table_matches_db(db_inspector: Inspector, table: Table) -> None:
    db_columns = {c["name"]: c for c in db_inspector.get_columns(table.name)}

    assert set(db_columns) == {c.name for c in table.columns}
    for column in table.columns:
        assert db_columns[column.name]["nullable"] == column.nullable, column.name