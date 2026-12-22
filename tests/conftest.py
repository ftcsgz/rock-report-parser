"""Tests are offline by default, including during module import and fixture setup."""
import os
import re
from tempfile import TemporaryDirectory
from pathlib import Path

import httpx
import pytest


def pytest_addoption(parser):
    group = parser.getgroup("report fixtures")
    group.addoption("--mysql", action="store_true", help="允许访问显式指定的 MySQL 隔离测试库")


def _forbidden(*args, **kwargs):
    raise AssertionError("测试禁止连接外部 HTTP 服务或业务数据库。")


def pytest_configure(config):
    # Set isolation before importing any app module that binds config.DATA_DIR.
    patches = pytest.MonkeyPatch()
    config.add_cleanup(patches.undo)
    patches.setattr(httpx.HTTPTransport, "handle_request", _forbidden)
    patches.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _forbidden)
    database = None
    if config.getoption("--mysql"):
        database = os.environ.get("ROCK_REPORT_QA_DATABASE", "")
        if not re.fullmatch(r"rock_report_numeric_qa_[A-Za-z0-9_]+", database) or len(database) > 64:
            raise pytest.UsageError("--mysql 需要设置独立数据库 ROCK_REPORT_QA_DATABASE=rock_report_numeric_qa_<唯一后缀>。")
    else:
        patches.delenv("ROCK_REPORT_QA_DATABASE", raising=False)

    from app import config as app_config, db
    if database is None:
        # Even if a developer has local credentials, a normal run never loads them.
        workspace = TemporaryDirectory(prefix="rock-report-tests-")
        config.add_cleanup(workspace.cleanup)
        patches.setattr(app_config, "CONFIG_PATH", Path(workspace.name) / "unconfigured.json")
        patches.setattr(app_config, "DATA_DIR", Path(workspace.name) / "data")
        patches.setattr(db, "create_engine", _forbidden)
    else:
        if (app_config.DATA_DIR != app_config.ROOT / "data" / "numeric-qa" / database
                or app_config.get_settings()["mysql"]["database"] != database):
            raise pytest.UsageError("测试目录或数据库配置未隔离，已停止。")
        create_engine = db.create_engine

        def qa_engine(url, *args, **kwargs):
            # A changed environment must never silently redirect a fixture.
            if url.database != database:
                raise AssertionError("测试只允许连接启动时选定的隔离库，不能建库或切换目标。")
            return create_engine(url, *args, **kwargs)

        patches.setattr(db, "create_engine", qa_engine)


def pytest_collection_modifyitems(config, items):
    if config.getoption("--mysql"):
        return
    marker = pytest.mark.skip(reason="需显式启用 --mysql")
    for item in items:
        if item.get_closest_marker("mysql"):
            item.add_marker(marker)


@pytest.fixture(scope="session", autouse=True)
def verify_qa_database(request):
    """Validate ownership once before the first module fixture can write."""
    if request.config.getoption("--mysql"):
        from app.db import check_database
        result = check_database()
        if not result["connected"]:
            pytest.fail("请先显式初始化隔离库。" + result["message"], pytrace=False)
