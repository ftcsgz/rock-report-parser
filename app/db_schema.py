"""MySQL 结构的只读检查。所有表名、列和约束以 ORM 元数据为准。"""
from sqlalchemy import Boolean, Numeric, String, Text, UniqueConstraint, inspect, select
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.models import AppMeta, Base

APP_ID = "rock-report-smart-parser-v1"
SCHEMA_VERSION = "3"
# Version 2 is accepted only by explicit setup after the retired structures
# have been archived and removed separately.
UPGRADABLE_VERSIONS = {"2", SCHEMA_VERSION}


class DatabaseUnavailable(RuntimeError):
    pass


def project_version(connection, *, allow_initializing=False):
    meta = dict(connection.execute(
        select(AppMeta.key, AppMeta.value).where(AppMeta.key.in_(("app_id", "schema_version")))
    ).all())
    if meta.get("app_id") != APP_ID:
        raise DatabaseUnavailable("数据库没有匹配的项目归属标记，已停止。请核对数据库名称。")
    version = meta.get("schema_version")
    if version == "initializing":
        if allow_initializing:
            return version
        raise DatabaseUnavailable("初次建表未完成，请重新运行 python scripts/init_db.py。")
    if version not in UPGRADABLE_VERSIONS:
        raise DatabaseUnavailable("数据库版本缺失或不受支持，已停止。请核对数据库与应用版本。")
    return version


def _compatible_type(expected, actual):
    # MySQL reflects BOOLEAN as TINYINT and does not preserve SQLAlchemy defaults.
    if isinstance(expected, Boolean):
        return isinstance(actual, (Boolean, mysql.TINYINT))
    if not isinstance(actual, type(expected)):
        return False
    if isinstance(expected, String) and not isinstance(expected, Text):
        return actual.length is not None and actual.length >= expected.length
    if type(expected) is Numeric:
        return (actual.precision, actual.scale) == (expected.precision, expected.scale)
    return True


def _validate_table(schema, table):
    columns = {c["name"]: c for c in schema.get_columns(table.name)}
    for field in table.columns:
        column = columns.get(field.name)
        if column is None or column["nullable"] != field.nullable or not _compatible_type(field.type, column["type"]):
            raise DatabaseUnavailable(f"{table.name}.{field.name} 缺失或结构不兼容。请备份后单独迁移。")
    pk = schema.get_pk_constraint(table.name)["constrained_columns"]
    if list(table.primary_key.columns.keys()) != list(pk):
        raise DatabaseUnavailable(f"{table.name} 主键不兼容。请备份后单独迁移。")
    unique = [set(u.columns.keys()) for u in table.constraints if isinstance(u, UniqueConstraint)]
    if unique:
        current = [set(u["column_names"]) for u in schema.get_unique_constraints(table.name)]
        if any(keys not in current for keys in unique):
            raise DatabaseUnavailable(f"{table.name} 缺少必要的唯一约束。请备份后单独迁移。")


def _check_retired(schema, current):
    if {"ai_tasks", "field_reviews"}.intersection(current) or (
            "reports" in current and any(c["name"] == "ai_result" for c in schema.get_columns("reports"))):
        raise DatabaseUnavailable("检测到旧版解读结构，已停止。请备份旧库并另选独立空库。本发行版不提供旧库迁移工具。")


def check_runtime_schema(connection):
    """Check version on each call, and inspect tables once per physical connection."""
    version = project_version(connection)
    if connection.info.get("verified_schema") != version:
        schema = inspect(connection)
        current = set(schema.get_table_names())
        _check_retired(schema, current)
        if version != SCHEMA_VERSION or set(Base.metadata.tables) - current:
            raise DatabaseUnavailable("数据库版本或表尚未就绪，请先运行 python scripts/init_db.py --check。")
        connection.info["verified_schema"] = version


def schema_plan(connection):
    """Return current version and missing tables. No DDL, probes or upgrades."""
    schema = inspect(connection)
    current = set(schema.get_table_names())
    views = set(schema.get_view_names())
    tables = Base.metadata.sorted_tables
    if not current and not views:
        return None, [table.name for table in tables]
    if AppMeta.__tablename__ not in current or views.intersection(Base.metadata.tables):
        raise DatabaseUnavailable("数据库已有其他内容或存在同名视图，已停止。请配置独立数据库。")
    _validate_table(schema, AppMeta.__table__)
    version = project_version(connection, allow_initializing=True)
    _check_retired(schema, current)
    missing = []
    for table in tables:
        if table.name not in current:
            missing.append(table.name)
        elif table is not AppMeta.__table__:
            _validate_table(schema, table)
    return version, missing


def schema_reference():
    """Generate non-executable MySQL DDL for review without connecting to a database."""
    dialect = mysql.dialect()
    lines = [f"Rock Report App schema v{SCHEMA_VERSION} · Generated from app/models.py.",
             "Read-only reference. Run python scripts/init_db.py --check before initialization.",
             "Use python scripts/init_db.py to initialize an owned project database.",
             "Refresh this reference with python scripts/init_db.py --print-schema."]
    for table in Base.metadata.sorted_tables:
        lines.append("")
        for statement in [CreateTable(table), *(CreateIndex(i) for i in sorted(table.indexes, key=lambda i: i.name))]:
            sql = str(statement.compile(dialect=dialect)).strip() + ";"
            lines.extend(line.rstrip().expandtabs(4) for line in sql.splitlines())
    return "\n".join("-- " + line if line else "" for line in lines) + "\n"
