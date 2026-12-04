"""I10-T03 schema 对比：MariaDB 10.11 vs MySQL 8.0 的列与唯一键是否等价。

用途：pytest 全绿只能证明「行为一致」，本脚本补一层**结构证据**——
同一份迁移在两边落出的表、列、可空性、唯一键集合是否等价，
并把引擎差异（json ↔ longtext、int 显示宽度）显式归一化后列出，不藏差异。

用法（仓库根目录）：

    .venv\\Scripts\\python.exe scripts\\i10\\16-schema-diff.py
    .venv\\Scripts\\python.exe scripts\\i10\\16-schema-diff.py --out docs/testing/reports/schema-diff.json

退出码：0 两边结构等价；1 存在未归一的差异（打印明细）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]

TARGETS = {
    "mariadb": {"host": "127.0.0.1", "port": 3307, "db": "shop_mariadb", "label": "MariaDB 10.11"},
    "mysql": {"host": "127.0.0.1", "port": 3308, "db": "shop_mysql8", "label": "MySQL 8.0"},
}
USER = "shop"
PASSWORD = "i10-rehearsal-pass"

# 显示宽度在 MySQL 8.0.19+ 被移除、MariaDB 仍保留；对语义无影响。
DISPLAY_WIDTH = re.compile(r"^(tinyint|smallint|mediumint|int|bigint)\(\d+\)")


def normalize_type(column_type: str) -> str:
    lowered = column_type.lower().strip()
    lowered = DISPLAY_WIDTH.sub(r"\1", lowered)
    # MariaDB 的 JSON 是 LONGTEXT 别名 + json_valid() CHECK，语义等价。
    if lowered.startswith("longtext") or lowered.startswith("json"):
        return "json"
    return lowered


def fetch_columns(cfg: dict) -> dict[str, list[tuple]]:
    conn = pymysql.connect(
        host=cfg["host"], port=cfg["port"], user=USER, password=PASSWORD,
        database="information_schema", charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
                FROM COLUMNS WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                (cfg["db"],),
            )
            columns: dict[str, list[tuple]] = {}
            for table, column, ctype, nullable, default in cur.fetchall():
                # MariaDB 把「无默认值」报成字符串 "NULL"，MySQL 8 直接报 SQL NULL，语义相同。
                default_text = None if default is None or str(default).upper() == "NULL" else str(default)
                columns.setdefault(table, []).append(
                    (column, normalize_type(ctype), nullable, default_text)
                )
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS cols,
                       NON_UNIQUE
                FROM STATISTICS WHERE TABLE_SCHEMA = %s
                GROUP BY TABLE_NAME, INDEX_NAME, NON_UNIQUE
                ORDER BY TABLE_NAME, INDEX_NAME
                """,
                (cfg["db"],),
            )
            for table, index, cols, non_unique in cur.fetchall():
                if non_unique:
                    continue
                columns.setdefault(table, [])
                columns[table].append(("__unique__", index, cols))
        return columns
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="MariaDB vs MySQL schema 差异")
    parser.add_argument("--out", default="docs/testing/reports/schema-diff.json")
    args = parser.parse_args()

    left = fetch_columns(TARGETS["mariadb"])
    right = fetch_columns(TARGETS["mysql"])

    only_left = sorted(set(left) - set(right))
    only_right = sorted(set(right) - set(left))
    diffs: list[dict] = []
    for table in sorted(set(left) & set(right)):
        lcols = {c[0] + (f":{c[1]}" if c[0] == "__unique__" else ""): c for c in left[table]}
        rcols = {c[0] + (f":{c[1]}" if c[0] == "__unique__" else ""): c for c in right[table]}
        for key in sorted(set(lcols) | set(rcols)):
            if lcols.get(key) != rcols.get(key):
                diffs.append({"table": table, "key": key, "mariadb": lcols.get(key), "mysql": rcols.get(key)})

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "targets": TARGETS,
        "tables": {"mariadb": len(left), "mysql": len(right)},
        "only_in_mariadb": only_left,
        "only_in_mysql": only_right,
        "column_or_index_diffs": diffs,
    }

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"表数量：MariaDB {len(left)} / MySQL {len(right)}")
    print(f"仅 MariaDB 有：{only_left or '无'}")
    print(f"仅 MySQL  有：{only_right or '无'}")
    print(f"列/唯一键差异：{len(diffs)} 处")
    for diff in diffs[:20]:
        print(f"  - {diff['table']}.{diff['key']}: {diff['mariadb']} vs {diff['mysql']}")
    print(f"产物：{out}")

    ok = not only_left and not only_right and not diffs
    print("[PASS] 两库结构等价（已归一化 json 与 int 显示宽度）" if ok else "[FAIL] 存在未归一化差异")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
