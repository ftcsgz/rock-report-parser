"""Offline schema tests. No network or MySQL instance needed."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Integer, UniqueConstraint
from sqlalchemy.dialects import mysql

from app import db_schema as schema
from app.models import Base


class Snapshot:
    """A small inspector double backed by generated MySQL column types."""

    def __init__(self):
        dialect = mysql.dialect()
        self.meta = {"app_id": schema.APP_ID, "schema_version": schema.SCHEMA_VERSION}
        self.info = {}
        self.lookups = 0
        self.columns = {
            table.name: [{"name": field.name, "nullable": field.nullable,
                          "type": field.type.dialect_impl(dialect)} for field in table.columns]
            for table in Base.metadata.tables.values()
        }

    def execute(self, query):
        assert query.is_select, "preflight must be read-only"
        return SimpleNamespace(all=lambda: list(self.meta.items()))

    def get_table_names(self):
        self.lookups += 1
        return list(self.columns)

    def get_view_names(self):
        return []

    def get_columns(self, name):
        return self.columns[name]

    def get_pk_constraint(self, name):
        return {"constrained_columns": Base.metadata.tables[name].primary_key.columns.keys()}

    def get_unique_constraints(self, name):
        return [{"column_names": item.columns.keys()} for item in Base.metadata.tables[name].constraints
                if isinstance(item, UniqueConstraint)]


@pytest.fixture
def snapshot(monkeypatch):
    monkeypatch.setattr(schema, "inspect", lambda conn: conn)
    return Snapshot()


def test_reference_is_generated_from_current_orm_and_cannot_be_imported_as_ddl():
    reference = (Path(__file__).parents[1] / "sql" / "schema.sql").read_text(encoding="utf-8")
    assert reference == schema.schema_reference()
    assert all(not line or line.startswith("-- ") for line in reference.splitlines())
    assert len(Base.metadata.tables) == reference.count("-- CREATE TABLE ") == 13
    assert {"record_corrections", "issue_reviews", "query_field_values_v2"} <= Base.metadata.tables.keys()


def test_fresh_database_plans_all_tables_in_dependency_order(snapshot):
    snapshot.columns.clear()
    current, missing = schema.schema_plan(snapshot)
    assert current is None
    assert missing == [table.name for table in Base.metadata.sorted_tables]


def test_current_schema_uses_one_table_check_per_connection(snapshot):
    assert schema.schema_plan(snapshot) == (schema.SCHEMA_VERSION, [])
    snapshot.lookups = 0
    schema.check_runtime_schema(snapshot)
    schema.check_runtime_schema(snapshot)
    assert snapshot.lookups == 1
    snapshot.meta["schema_version"] = "100"
    with pytest.raises(schema.DatabaseUnavailable):
        schema.check_runtime_schema(snapshot)


@pytest.mark.parametrize("version", ["2", "initializing"])
def test_only_explicit_setup_can_complete_known_legacy_or_interrupted_install(snapshot, version):
    snapshot.meta["schema_version"] = version
    del snapshot.columns["record_corrections"]
    assert schema.schema_plan(snapshot) == (version, ["record_corrections"])
    with pytest.raises(schema.DatabaseUnavailable):
        schema.check_runtime_schema(snapshot)


@pytest.mark.parametrize("case", ["other_owner", "future", "missing_version", "foreign_table",
                                  "missing_column", "wrong_type", "wrong_pk", "no_unique_hash"])
def test_incompatible_database_is_rejected_before_any_writes(snapshot, case):
    if case == "other_owner":
        snapshot.meta["app_id"] = "other"
    elif case == "future":
        snapshot.meta["schema_version"] = "999"
    elif case == "missing_version":
        del snapshot.meta["schema_version"]
    elif case == "foreign_table":
        snapshot.columns = {"foreign": []}
    elif case == "missing_column":
        snapshot.columns["reports"].pop()
    elif case == "wrong_type":
        snapshot.columns["reports"][0]["type"] = Integer()
    elif case == "wrong_pk":
        snapshot.get_pk_constraint = lambda name: {"constrained_columns": []}
    elif case == "no_unique_hash":
        snapshot.get_unique_constraints = lambda name: []
    with pytest.raises(schema.DatabaseUnavailable):
        schema.schema_plan(snapshot)


@pytest.mark.parametrize("leftover", ["ai_tasks", "field_reviews", "ai_result"])
def test_retired_structures_require_separate_migration(snapshot, leftover):
    if leftover == "ai_result":
        snapshot.columns["reports"].append({"name": leftover})
    else:
        snapshot.columns[leftover] = []
    for check in (schema.schema_plan, schema.check_runtime_schema):
        with pytest.raises(schema.DatabaseUnavailable, match="另选独立空库"):
            check(snapshot)
