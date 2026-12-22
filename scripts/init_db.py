"""显式、可重复运行的项目 MySQL 初始化。"""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db import check_schema, initialize_database, safe_db_error
from app.db_schema import schema_reference

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="检查或显式初始化项目的独立 MySQL 数据库。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只读检查数据库归属、版本、表和关键约束")
    mode.add_argument("--print-schema", action="store_true", help="离线输出当前 ORM 的只读 SQL 参考")
    args = parser.parse_args()
    if args.print_schema:
        sys.stdout.buffer.write(schema_reference().encode("utf-8"))
        sys.exit(0)
    try:
        print((check_schema() if args.check else initialize_database())["message"])
    except Exception as exc:
        print(safe_db_error(exc))
        sys.exit(1)
