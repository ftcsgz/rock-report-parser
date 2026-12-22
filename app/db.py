"""仅使用真实 MySQL；建库限显式初始化入口。"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from app.config import get_settings
from app.db_schema import APP_ID, SCHEMA_VERSION, DatabaseUnavailable, check_runtime_schema, project_version, schema_plan
from app.models import AppMeta, Base

_engine = None
_signature = None
_lock = threading.RLock()


def safe_db_error(exc: Exception) -> str:
    if isinstance(exc, DatabaseUnavailable):
        return str(exc)
    original = getattr(exc, "orig", exc)
    args = getattr(original, "args", ())
    code = args[0] if args and isinstance(args[0], int) else None
    return {1045: "MySQL 用户名或密码验证失败，请在本机运行 setup_local.py 修正。",
            1049: "项目数据库不存在，请在本机运行 scripts/init_db.py。",
            1044: "MySQL 账户没有访问项目数据库的权限。",
            1146: "项目数据表尚未初始化，请运行 scripts/init_db.py。",
            2003: "无法连接 MySQL 服务，请检查服务、主机与端口。",
            2006: "MySQL 连接已断开，请重试。",
            2013: "MySQL 连接中断，请重试。"}.get(code, "数据库操作失败，请检查本机配置与 MySQL 状态；敏感连接信息已隐藏。")


def connection_url(include_database: bool = True):
    settings = get_settings()
    if settings.get("config_error"):
        raise DatabaseUnavailable(settings["config_error"])
    config = settings["mysql"]
    if not config.get("user"):
        raise DatabaseUnavailable("尚未配置 MySQL 用户名和密码。请在本机终端运行 python setup_local.py。")
    database = str(config.get("database", "rock_report_app"))
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", database):
        raise DatabaseUnavailable("项目数据库名称仅允许英文字母开头的字母、数字和下划线。")
    try:
        port = int(config.get("port", 3306))
        if not 1 <= port <= 65535:
            raise ValueError()
    except (TypeError, ValueError):
        raise DatabaseUnavailable("MySQL 端口必须为 1–65535 的整数。")
    return URL.create("mysql+pymysql", username=config["user"], password=config.get("password", ""),
                      host=config.get("host", "127.0.0.1"), port=port,
                      database=database if include_database else None, query={"charset": "utf8mb4"})


def get_engine():
    return _engine_for(connection_url())


def _engine_for(url):
    global _engine, _signature
    with _lock:
        if _engine is None or url != _signature:
            if _engine is not None:
                _engine.dispose()
            _engine = create_engine(url, pool_pre_ping=True, pool_recycle=1800,
                                    connect_args={"connect_timeout": 4, "read_timeout": 30, "write_timeout": 30},
                                    hide_parameters=True)
            _signature = url
        return _engine


def check_database() -> dict:
    configured = bool(get_settings()["mysql"].get("user"))
    try:
        with get_engine().connect() as conn:
            check_runtime_schema(conn)
        return {"configured": configured, "connected": True, "message": "MySQL 已连接，项目数据表已初始化。"}
    except Exception as exc:
        return {"configured": configured, "connected": False, "message": safe_db_error(exc)}


@contextmanager
def session_scope():
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_schema() -> dict:
    """Explicit read-only audit, separate from the frequent lightweight health check."""
    with get_engine().connect() as conn:
        version, missing = schema_plan(conn)
    if missing or version != SCHEMA_VERSION:
        detail = "缺少表 " + "、".join(missing) if missing else "需要升级版本标记"
        raise DatabaseUnavailable(f"{detail}。请先备份，运行 python scripts/init_db.py 后复查。")
    return {"message": f"MySQL 结构核对通过，版本 {version}，共 {len(Base.metadata.tables)} 张项目表。"}


def _verify_write(conn):
    conn.execute(text("CREATE TEMPORARY TABLE _rock_report_write_probe (label VARCHAR(200), value DECIMAL(14,6)) CHARACTER SET utf8mb4"))
    try:
        conn.execute(text("INSERT INTO _rock_report_write_probe (label, value) VALUES (:label, :value)"),
                     {"label": "中文数值 ' % 🪨", "value": 1.345678})
        row = conn.execute(text("SELECT label, value FROM _rock_report_write_probe")).one()
        if row[0] != "中文数值 ' % 🪨" or str(row[1]) != "1.345678":
            raise DatabaseUnavailable("MySQL 中文或数值读写验证未通过。")
    finally:
        conn.execute(text("DROP TEMPORARY TABLE _rock_report_write_probe"))


def initialize_database() -> dict:
    # Keep one immutable target for the entire operation, even if configuration
    # is saved from another terminal in the meantime.
    url = connection_url()
    database = url.database
    server = create_engine(url._replace(database=None), connect_args={"connect_timeout": 4}, hide_parameters=True)
    try:
        with server.begin() as conn:
            exists = conn.execute(text("SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = :name"),
                                  {"name": database}).scalar()
            if not exists:
                conn.execute(text(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
    finally:
        server.dispose()

    engine = _engine_for(url)
    encoding = "岩心报告：中文、'引号'、百分号% 和 emoji 🪨"
    with engine.begin() as conn:
        version, missing = schema_plan(conn)
        _verify_write(conn)
        if version is None:
            # MySQL DDL commits implicitly. Persist ownership before creating
            # the remaining tables so an interrupted first install can resume.
            AppMeta.__table__.create(conn)
            conn.execute(AppMeta.__table__.insert(), [{"key": "app_id", "value": APP_ID},
                                                      {"key": "schema_version", "value": "initializing"}])
        Base.metadata.create_all(conn, tables=[Base.metadata.tables[name] for name in missing])
        _, remaining = schema_plan(conn)
        if remaining:
            raise DatabaseUnavailable("数据库建表未完成，请重新运行 python scripts/init_db.py。")
        for key, value in {"schema_version": SCHEMA_VERSION, "encoding_check": encoding}.items():
            statement = insert(AppMeta).values(key=key, value=value)
            conn.execute(statement.on_duplicate_key_update(value=value))
    with engine.connect() as conn:
        written = conn.execute(select(AppMeta.value).where(AppMeta.key == "encoding_check")).scalar_one()
        if written != encoding or project_version(conn) != SCHEMA_VERSION:
            raise DatabaseUnavailable("MySQL 版本或中文读写复查未通过。")
    return {"message": f"MySQL 独立数据库 {database} 已就绪，版本 {SCHEMA_VERSION}，补建 {len(missing)} 张表。"}
