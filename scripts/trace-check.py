#!/usr/bin/env python
"""I10-T01 需求追踪表结构校验。

用法：
    python scripts/trace-check.py                 # 结构校验（默认，门禁用）
    python scripts/trace-check.py --coverage      # 追加覆盖率口径核对
    python scripts/trace-check.py --scan-placeholders
    python scripts/trace-check.py --all

校验项：
1. 追踪表恰有 14 行，ID 为 R-01~R-14 且顺序正确；
2. 「原始需求」与《迭代计划文档》§13 首列逐字一致（不新增、不合并、不改写）；
3. 代码落点 / 用例编号 / 验收记录 / 证据 四列非空，且不含「待填」占位；
4. 状态只取 已覆盖 / 部分覆盖 / 缺口；非「已覆盖」时最后一列必须写明归属任务；
5. 前四列中反引号包裹的仓库路径必须真实存在；
6. --coverage：整体行覆盖 >= 80%，交易服务 service 层分支覆盖 >= 90%；
7. --scan-placeholders：扫描未实现标记（TODO/FIXME/NotImplementedError/占位等）。

退出码：0 全部通过；1 存在失败。
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACE_DOC = ROOT / "docs" / "acceptance" / "I10" / "需求追踪表.md"
PLAN_DOC = ROOT / "迭代计划文档.md"
COVERAGE_XML = ROOT / "docs" / "testing" / "reports" / "coverage.xml"

STATUSES = {"已覆盖", "部分覆盖", "缺口"}
REQUIRED_COLUMNS = ["代码落点", "用例编号", "验收记录", "证据"]
PLACEHOLDER_WORDS = ("待填", "TBD", "todo")

# 交易服务按 docs/plans/I10.md §3.3 定义为三个 app 的 service 层
TRADE_SERVICE_FILES = {
    "orders/services.py",
    "orders/creation.py",
    "orders/lifecycle.py",
    "payments/services.py",
    "coupons/services.py",
}

PLACEHOLDER_RE = re.compile(
    r"TODO|FIXME|XXX|NotImplementedError|not implemented|占位|敬请期待|未开放"
)
PLACEHOLDER_ALLOWLIST = {
    ("backend/common/images.py", "占位图"),  # 说明 seed_demo 生成占位图，不是未实现
}


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.passes: list[str] = []

    def ok(self, message: str) -> None:
        self.passes.append(message)

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def finish(self, title: str) -> int:
        print(f"== {title} ==")
        if self.passes:
            for item in self.passes:
                print(f"[PASS] {item}")
        if self.errors:
            for item in self.errors:
                print(f"[FAIL] {item}")
            print(f"\n结果：{len(self.errors)} 项失败")
            return 1
        print(f"\n结果：全部通过（{len(self.passes)} 项）")
        return 0


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_trace_rows(report: Report) -> list[list[str]]:
    if not TRACE_DOC.exists():
        report.fail(f"追踪表不存在：{TRACE_DOC.relative_to(ROOT)}")
        return []

    rows: list[list[str]] = []
    for line in read_text(TRACE_DOC).splitlines():
        stripped = line.strip()
        if not stripped.startswith("| R-"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 9:
            report.fail(f"行 {cells[0]} 应为 9 列，实际 {len(cells)} 列")
            continue
        rows.append(cells)
    return rows


def parse_plan_requirements(report: Report) -> list[str]:
    if not PLAN_DOC.exists():
        report.fail("找不到《迭代计划文档》（迭代计划文档.md）")
        return []

    lines = read_text(PLAN_DOC).splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("## 13 ")), None)
    if start is None:
        report.fail("《迭代计划文档》缺少「## 13 需求追踪矩阵」")
        return []

    requirements: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if cells[0] in ("原始需求", "") or set(cells[0]) <= {"-", ":"}:
            continue
        requirements.append(cells[0])
    return requirements


def iter_path_tokens(cell: str):
    for token in re.findall(r"`([^`]+)`", cell):
        token = token.strip().split("#", 1)[0]
        token = re.sub(r":\d+$", "", token).strip()
        if not token or "/" not in token:
            continue
        if token.startswith(("http://", "https://", "~")):
            continue
        yield token


def resolve_path(token: str) -> Path | None:
    candidates = [ROOT / token]
    if token.startswith(("apps/", "common/", "config/", "tests/")):
        candidates.append(ROOT / "backend" / token)
    if token.startswith("src/"):
        candidates.append(ROOT / "frontend" / token)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def check_structure(report: Report) -> None:
    rows = parse_trace_rows(report)
    if not rows:
        return

    requirements = parse_plan_requirements(report)
    if len(requirements) != 14:
        report.fail(f"《迭代计划文档》§13 应有 14 行原始需求，实际 {len(requirements)} 行")
    else:
        report.ok("§13 原始需求共 14 行")

    if len(rows) != 14:
        report.fail(f"追踪表应有 14 行（R-01~R-14），实际 {len(rows)} 行")
    else:
        report.ok("追踪表共 14 行")

    expected_ids = [f"R-{i:02d}" for i in range(1, 15)]
    actual_ids = [row[0] for row in rows]
    if actual_ids != expected_ids:
        report.fail(f"ID 序列不正确：{actual_ids}")
    else:
        report.ok("ID 序列 R-01~R-14 正确")

    for index, row in enumerate(rows, start=1):
        rid, requirement, tasks, code, cases, records, evidence, status, gap = row
        prefix = f"{rid}"

        if requirement in PLACEHOLDER_WORDS or not requirement:
            report.fail(f"{prefix} 原始需求为空或为占位")
        elif len(requirements) == 14 and requirement != requirements[index - 1]:
            report.fail(
                f"{prefix} 需求原文与 §13 不一致：{requirement!r} != {requirements[index - 1]!r}"
            )

        if not tasks:
            report.fail(f"{prefix} 主要任务为空")
        for column_name, value in zip(REQUIRED_COLUMNS, (code, cases, records, evidence)):
            if not value:
                report.fail(f"{prefix} {column_name}为空")
            elif any(word in value.lower() for word in PLACEHOLDER_WORDS):
                report.fail(f"{prefix} {column_name}仍含占位词")

        if status not in STATUSES:
            report.fail(f"{prefix} 状态非法：{status!r}（允许：{'/'.join(sorted(STATUSES))}）")
        if status != "已覆盖" and not gap:
            report.fail(f"{prefix} 状态为「{status}」但未写缺口与归属任务")

        for column_name, value in zip(REQUIRED_COLUMNS, (code, cases, records, evidence)):
            for token in iter_path_tokens(value):
                if "*" in token:
                    matches = list(ROOT.glob(token))
                    if not matches:
                        report.fail(f"{prefix} {column_name}路径无匹配：{token}")
                    continue
                if resolve_path(token) is None:
                    report.fail(f"{prefix} {column_name}路径不存在：{token}")

    covered = sum(1 for row in rows if row[7] == "已覆盖")
    partial = sum(1 for row in rows if row[7] == "部分覆盖")
    missing = sum(1 for row in rows if row[7] == "缺口")
    report.ok(f"状态统计：已覆盖 {covered} / 部分覆盖 {partial} / 缺口 {missing}")

    if len(rows) == 14 and covered + partial + missing == 14 and not report.errors:
        report.ok("四列非空、状态合法、引用路径全部存在")
    elif not report.errors:
        report.ok("四列非空、状态合法、引用路径全部存在（存在部分覆盖行）")


def check_coverage(report: Report) -> None:
    if not COVERAGE_XML.exists():
        report.fail(f"覆盖率报告不存在：{COVERAGE_XML.relative_to(ROOT)}")
        return

    root = ET.parse(COVERAGE_XML).getroot()
    line_rate = float(root.get("line-rate", "0")) * 100
    if line_rate >= 80:
        report.ok(f"后端整体行覆盖率 {line_rate:.1f}% >= 80%")
    else:
        report.fail(f"后端整体行覆盖率 {line_rate:.1f}% < 80%")

    covered = total = 0
    found: set[str] = set()
    for package in root.findall("packages/package"):
        for cls in package.findall("classes/class"):
            filename = (cls.get("filename") or "").replace("\\", "/")
            short = filename.split("/")[-2] + "/" + filename.split("/")[-1] if "/" in filename else filename
            if short not in TRADE_SERVICE_FILES:
                continue
            found.add(short)
            for line in cls.findall("lines/line"):
                condition = line.get("condition-coverage")
                if line.get("branch") == "true" and condition:
                    match = re.search(r"\((\d+)/(\d+)\)", condition)
                    if match:
                        covered += int(match.group(1))
                        total += int(match.group(2))

    missing = TRADE_SERVICE_FILES - found
    if missing:
        report.fail(f"覆盖率报告缺少交易服务文件：{', '.join(sorted(missing))}")
        return
    if total == 0:
        report.fail("交易服务分支覆盖无数据（coverage.xml 是否用 --cov-branch 生成？）")
        return

    rate = covered / total * 100
    if rate >= 90:
        report.ok(f"交易服务分支覆盖率 {rate:.1f}% ({covered}/{total}) >= 90%")
    else:
        report.fail(f"交易服务分支覆盖率 {rate:.1f}% ({covered}/{total}) < 90%")


def iter_scan_files():
    roots = [ROOT / "backend", ROOT / "frontend" / "src"]
    extensions = {".py", ".ts", ".vue", ".js"}
    excluded_parts = {"__pycache__", "node_modules", "dist", ".venv", "migrations"}
    for base in roots:
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in extensions:
                continue
            if any(part in excluded_parts for part in path.parts):
                continue
            if ".spec." in path.name or ".test." in path.name:
                continue
            yield path


def check_placeholders(report: Report) -> None:
    hits: list[str] = []
    for path in iter_scan_files():
        try:
            text = read_text(path)
        except UnicodeDecodeError:
            continue
        relative = path.relative_to(ROOT).as_posix()
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = PLACEHOLDER_RE.search(line)
            if not match:
                continue
            if any(relative == name and keyword in line for name, keyword in PLACEHOLDER_ALLOWLIST):
                continue
            hits.append(f"{relative}:{lineno}: {match.group(0)}")

    if hits:
        for hit in hits:
            report.fail(f"未实现标记：{hit}")
    else:
        report.ok("未发现未实现占位功能")


def main() -> int:
    parser = argparse.ArgumentParser(description="I10-T01 需求追踪表校验")
    parser.add_argument("--coverage", action="store_true", help="追加覆盖率口径核对")
    parser.add_argument("--scan-placeholders", action="store_true", help="扫描未实现占位标记")
    parser.add_argument("--all", action="store_true", help="等价于 --coverage --scan-placeholders")
    args = parser.parse_args()

    report = Report()
    check_structure(report)
    if args.coverage or args.all:
        check_coverage(report)
    if args.scan_placeholders or args.all:
        check_placeholders(report)
    return report.finish("trace-check")


if __name__ == "__main__":
    sys.exit(main())
