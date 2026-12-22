"""运行时读取本机配置，不在日志或 API 中暴露凭据。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "local_config.json"


def qa_database_name():
    database = os.environ.get("ROCK_REPORT_QA_DATABASE")
    if database is not None and (len(database) > 64 or not re.fullmatch(r"rock_report_numeric_qa_[A-Za-z0-9_]+", database)):
        raise ValueError("请设置有效的隔离数据库名称，或移除 ROCK_REPORT_QA_DATABASE 环境变量。")
    return database


_QA_DATABASE = qa_database_name()
DATA_DIR = ROOT / "data"
if _QA_DATABASE:
    DATA_DIR = DATA_DIR / "numeric-qa" / _QA_DATABASE


def get_settings() -> dict:
    settings = {"mysql": {"host": "127.0.0.1", "port": 3306, "user": "", "password": "", "database": "rock_report_app"},
                "server": {"host": "127.0.0.1", "port": 8000}, "max_upload_mb": 512}
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(loaded, dict):
                raise ValueError("配置根节点必须是对象。")
            for section in ("mysql", "server"):
                if isinstance(loaded.get(section), dict):
                    settings[section].update(loaded[section])
            limit = loaded.get("max_upload_mb", 512)
            if isinstance(limit, int) and 1 <= limit <= 4096:
                settings["max_upload_mb"] = limit
        except (ValueError, OSError):
            settings["config_error"] = "local_config.json 无法读取或 JSON 格式不正确，请运行 setup_local.py。"
    if qa_database_name() != _QA_DATABASE:
        raise ValueError("隔离库环境已改变，请重新启动进程。")
    if _QA_DATABASE:
        settings["mysql"]["database"] = _QA_DATABASE
    return settings
