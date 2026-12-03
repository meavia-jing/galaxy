"""I10-T01 需求追踪表结构校验（标准库实现，无第三方依赖）。

校验 `docs/acceptance/I10/需求追踪表.md`：
  1. 恰好 14 行需求（R-01~R-14），编号连续无重复；
  2. 每行 7 列非空：需求 / 任务 / 代码落点 / 用例与测试 / 验收记录 / 证据 / 状态；
  3. 状态只能是 已覆盖 / 部分覆盖 / 缺口；
  4. 「部分覆盖」与「缺口」必须在最后一列写明归属任务（如 `I10-T04`）；
  5. 反引号里出现的仓库路径必须真实存在（支持 `path#symbol` 与 `dir/`）。

用法：
    python scripts/trace-check.py             # 校验，退出码 0/1
    python scripts/trace-check.py --quiet     # 只输出结论
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "acceptance" / "I10" / "需求追踪表.md"

STATUSES = {"已覆盖", "部分覆盖", "缺口"}
ROW_RE = re.compile(r"^\|\s*(R-\d{2})\s*\|(.+)\|\s*$")
TOKEN_RE = re.compile(r"`([^`]+)`")
PATH_PREFIXES = ("backend/", "frontend/", "docs/", "scripts/", "deploy/", "config/")


def cells(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [c.strip() for c in body.split("|")]


def candidate_paths(token: str) -> list[str]:
    raw = token.split("#", 1)[0].strip()
    raw = raw.replace("\\", "/")
    if raw.endswith("/"):
        return [raw]
    return [raw]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    def say(msg: str) -> None:
        if not args.quiet:
            print(msg)

    if not DOC.exists():
        print(f"[FAIL] 缺少追踪表：{DOC.relative_to(ROOT)}")
        return 1

    lines = DOC.read_text(encoding="utf-8").splitlines()
    rows: dict[str, list[str]] = {}
    for line in lines:
        m = ROW_RE.match(line)
        if not m:
            continue
        rid = m.group(1)
        if rid in rows:
            print(f"[FAIL] 重复编号：{rid}")
            return 1
        rows[rid] = cells(line)

    expected = [f"R-{i:02d}" for i in range(1, 15)]
    missing = [r for r in expected if r not in rows]
    extra = [r for r in rows if r not in expected]
    problems: list[str] = []
    if missing:
        problems.append(f"缺少行：{','.join(missing)}")
    if extra:
        problems.append(f"多余行：{','.join(extra)}")

    checked_paths = 0
    for rid in expected:
        row = rows.get(rid)
        if not row:
            continue
        if len(row) != 8:  # 首列 R-xx + 7 列
            problems.append(f"{rid} 列数 {len(row)} != 8")
            continue
        _, need, task, code, tests, record, evidence, status = row
        for name, value in (
            ("需求", need),
            ("任务", task),
            ("代码落点", code),
            ("用例与测试", tests),
            ("验收记录", record),
            ("证据", evidence),
            ("状态", status),
        ):
            if not value or value in {"-", "—"}:
                problems.append(f"{rid} 的「{name}」为空")
        if status not in STATUSES:
            problems.append(f"{rid} 状态非法：{status}")
        elif status != "已覆盖" and not re.search(r"I10-T\d{2}", evidence):
            problems.append(f"{rid} 为「{status}」但证据列未写归属任务（I10-Txx）")

        for field in (code, tests, record, evidence):
            for token in TOKEN_RE.findall(field):
                if not token.startswith(PATH_PREFIXES):
                    continue
                for rel in candidate_paths(token):
                    target = ROOT / rel
                    checked_paths += 1
                    if not target.exists():
                        problems.append(f"{rid} 证据路径不存在：{rel}")

    if problems:
        for p in problems:
            print(f"[FAIL] {p}")
        return 1

    say(f"[PASS] 14 行需求齐全，状态枚举合法，{checked_paths} 个路径均存在")
    say(f"       已覆盖 {sum(1 for r in expected if rows[r][7] == '已覆盖')} / "
        f"部分覆盖 {sum(1 for r in expected if rows[r][7] == '部分覆盖')} / "
        f"缺口 {sum(1 for r in expected if rows[r][7] == '缺口')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
