"""在本机终端安全保存项目配置；密码不会回显。"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "local_config.json"


def ask(label: str, old: str = "", secret: bool = False, required: bool = False) -> str:
    while True:
        hint = " [已保存，回车保留]" if secret and old else (f" [{old}]" if old else "")
        value = (getpass.getpass if secret else input)(label + hint + ": ")
        if not secret:
            value = value.strip()
        value = value or old
        if value or not required:
            return value
        print("此项不能为空。")


def main() -> None:
    parser = argparse.ArgumentParser(description="配置本机 MySQL，密码隐藏输入。")
    parser.add_argument("--db-only", action="store_true", help="只配置数据库（默认）")
    parser.parse_args()
    config = json.loads(CONFIG.read_text(encoding="utf-8-sig")) if CONFIG.exists() else {}
    print("仅保存到本项目 local_config.json；请勿把该文件发送到聊天或提交到 Git。")
    mysql = config.setdefault("mysql", {})
    mysql["host"] = ask("MySQL 主机", str(mysql.get("host", "127.0.0.1")), required=True)
    mysql["port"] = int(ask("MySQL 端口", str(mysql.get("port", 3306)), required=True))
    mysql["user"] = ask("MySQL 用户名（请填写你的实际账户）", mysql.get("user", ""), required=True)
    mysql["password"] = ask("MySQL 密码（隐藏输入，空密码直接回车）", mysql.get("password", ""), secret=True)
    mysql["database"] = ask("本项目独立数据库", mysql.get("database", "rock_report_app"), required=True)
    # Preserve any pre-existing settings, including unused legacy keys.
    config.setdefault("server", {"host": "127.0.0.1", "port": 8000})
    temporary = CONFIG.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, CONFIG)
    print("配置已保存，未输出任何密码。")
    try:
        from app.db import initialize_database
        result = initialize_database()
        print(result["message"])
    except ImportError:
        print("请先安装项目依赖，然后运行：python scripts/init_db.py")
        sys.exit(1)
    except Exception as exc:
        from app.db import safe_db_error
        print("配置已保留，数据库初始化未完成：" + safe_db_error(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
