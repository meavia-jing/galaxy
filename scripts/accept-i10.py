"""I10 一键验收：结构 + 可复核数字，**只读取数**，不改任何业务数据。

它不重复跑压测/浏览器/双库（那要几分钟到十几分钟），而是：
  1. 校验交付文档是否齐备、任务登记是否完整；
  2. 从既有产物（`docs/testing/reports/*.json`、`coverage-i10.xml`）里复核门槛；
  3. 调用只读的仓库脚本（`trace-check.py`、`count-progress.py --check`）；
  4. 校验文档里引用的产物路径确实存在（防止「报告里写了个不存在的文件」）。

用法（仓库根目录）：

    python scripts/accept-i10.py
    python scripts/accept-i10.py --json-only     # 只写产物，不打印明细
    python scripts/accept-i10.py --strict        # 人工签署未完成也算失败（发布门禁用）

退出码：0 全部通过（--strict 下还需人工签署齐备）；1 有失败项。
产物：docs/testing/reports/accept-i10-<时间戳>.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs" / "testing" / "reports"
I10_DOCS = ROOT / "docs" / "acceptance" / "I10"

RESULTS: list[dict] = []
WARNINGS: list[str] = []


def add(check_id: str, group: str, ok: bool, detail: str, *, warn: bool = False) -> None:
    RESULTS.append({"id": check_id, "group": group, "ok": bool(ok), "detail": detail, "warn": warn})
    if warn and not ok:
        WARNINGS.append(f"{check_id}: {detail}")


def print_result(item: dict) -> None:
    if item["ok"]:
        mark = "PASS"
    else:
        mark = "WARN" if item["warn"] else "FAIL"
    print(f"[{mark}] {item['id']:<12} {item['detail']}")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def newest(pattern: str) -> Path | None:
    hits = sorted(REPORTS.glob(pattern), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


# --- 1 文档与登记 -----------------------------------------------------------
def check_docs() -> None:
    required = {
        "I10-T01": [I10_DOCS / "需求追踪表.md", I10_DOCS / "端到端回归.md"],
        "I10-T02": [ROOT / "docs" / "testing" / "性能报告.md", I10_DOCS / "性能复核.md"],
        "I10-T03": [I10_DOCS / "安全自查.md", I10_DOCS / "兼容性报告.md"],
        "I10-T04": [I10_DOCS / "部署演练.md"],
        "I10-T05": [ROOT / "docs" / "ops" / "告警与故障处置.md", I10_DOCS / "文档清单.md"],
    }
    missing = [str(p.relative_to(ROOT)) for paths in required.values() for p in paths if not p.is_file()]
    add("DOC-01", "docs", not missing, f"五个任务的交付文档齐备（缺：{missing or '无'}）")

    plan = read(ROOT / "docs" / "plans" / "I10.md")
    rows = re.findall(r"^\|\s*(I10-T0[1-5])\s*\|", plan, flags=re.M)
    add("DOC-02", "docs", sorted(set(rows)) == [f"I10-T0{i}" for i in range(1, 6)],
        f"docs/plans/I10.md §2 五个任务行（实际 {sorted(set(rows))}）")

    index = read(I10_DOCS / "index.md")
    add("DOC-03", "docs", index.count("| I10-T0") >= 5, "docs/acceptance/I10/index.md 五个任务行")

    deploy = read(ROOT / "docs" / "deployment.md")
    need = ["健康检查", "发布与回滚", "备份与恢复"]
    add("DOC-04", "docs", all(word in deploy for word in need),
        f"部署文档含 {'/'.join(need)} 章节")

    ops = read(ROOT / "docs" / "ops" / "告警与故障处置.md")
    runbooks = len(re.findall(r"^### F\d+", ops, flags=re.M))
    add("DOC-05", "ops", runbooks >= 8, f"告警手册 Runbook {runbooks} 条（≥8）")
    add("DOC-06", "ops", "P1" in ops and "P2" in ops and "P3" in ops, "告警分级 P1/P2/P3 已定义")


def check_registry() -> None:
    proc = subprocess.run(
        [sys.executable, "scripts/count-progress.py", "--check"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()
    summary = next((line for line in tail if "完成度" in line), "")
    add("REG-01", "registry", proc.returncode == 0,
        f"进度行与逐任务统计一致（{summary or '无输出'}）")

    plan = read(ROOT / "迭代计划文档.md")
    blocks = re.findall(r"^\| (✅|🚧|⬜) \| I10-T0[1-5] \|", plan, flags=re.M)
    add("REG-02", "registry", len(blocks) == 5,
        f"迭代计划文档 §15.10 I10 任务行 5 条（实际 {len(blocks)}：{''.join(blocks)}）")

    proc = subprocess.run(
        [sys.executable, "scripts/trace-check.py", "--quiet"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    summary = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else f"退出码 {proc.returncode}"
    add("REG-03", "registry", proc.returncode == 0, f"需求追踪表结构校验（{summary}）")

    index = read(I10_DOCS / "index.md")
    # 只数「任务状态表」的行：先前按全文计 "待判定"，正文里提一句就会被多算一次（实测踩过）。
    # 再修一次：只看「人工审核」列是否带 ✅。原先只判「有没有『待判定』字样」，把该格改成
    # 🚧（进行中）后字样消失，脚本就误判为已签署——2026-12-04 实测报出 19/19 假绿灯。
    signed: list[str] = []
    pending: list[str] = []
    for line in index.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells or not cells[0].startswith("I10-T0") or len(cells) < 4:
            continue
        # 列序：任务 | 名称 | AI 交付 | 人工审核 | 证据
        verdict = cells[3]
        (signed if verdict.startswith("✅") else pending).append(cells[0])
    add(
        "REG-04",
        "registry",
        not pending,
        f"人工签署：{len(signed)}/5 已签（{'、'.join(signed) or '无'}）；"
        f"待签 {len(pending)}（{'、'.join(pending) or '无'}）；AI 不预填，等人签",
        warn=True,
    )


# --- 2 数值证据 -------------------------------------------------------------
def check_perf() -> None:
    path = newest("perf-full-10w.json") or newest("perf-full.json")
    if path is None:
        add("PERF-01", "perf", False, "缺性能产物 perf-full-10w.json / perf-full.json")
        return
    data = json.loads(read(path))
    result = data.get("result", {})
    classes = result.get("classes", {})
    totals = result.get("totals", {})
    read_p95 = classes.get("read", {}).get("p95_ms")
    write_p95 = classes.get("write", {}).get("p95_ms")
    rate = totals.get("error_rate_pct")
    ok = (
        isinstance(read_p95, (int, float)) and read_p95 <= 500
        and isinstance(write_p95, (int, float)) and write_p95 <= 1000
        and isinstance(rate, (int, float)) and rate < 1
    )
    add("PERF-01", "perf", ok,
        f"{path.name}：读 P95 {read_p95} ms ≤500、写 P95 {write_p95} ms ≤1000、错误率 {rate}% <1")
    add("PERF-02", "perf", totals.get("requests", 0) >= 100000,
        f"压测请求量 {totals.get('requests')}（≥100k 才具备统计意义）")


def check_compat() -> None:
    for engine, threshold in (("mysql", "8.0"), ("mariadb", "10.11")):
        path = newest(f"compat-{engine}-*.json")
        if path is None:
            add(f"DB-{engine[:2].upper()}", "db", False, f"缺 compat-{engine}-*.json")
            continue
        data = json.loads(read(path))
        tests = data.get("tests") or {}
        ok = (
            data.get("ok") is True
            and threshold in (data.get("server") or "")
            and (data.get("migrations") or {}).get("pending") == 0
            and data.get("migrate_check") is True
            and data.get("tables", 0) >= 35
            and tests.get("exit_code") == 0
        )
        add(f"DB-{engine[:2].upper()}", "db", ok,
            f"{data.get('server')}：迁移 {data.get('migrations')}、表 {data.get('tables')}、"
            f"pytest {tests.get('summary', '未跑')}")

    path = newest("schema-diff.json")
    if path is None:
        add("DB-DIFF", "db", False, "缺 schema-diff.json")
        return
    data = json.loads(read(path))
    ok = (
        not data.get("only_in_mariadb") and not data.get("only_in_mysql")
        and not data.get("column_or_index_diffs")
        and data.get("tables", {}).get("mariadb") == data.get("tables", {}).get("mysql")
    )
    add("DB-DIFF", "db", ok,
        f"两库结构等价：表 {data.get('tables')}、列/唯一键差异 {len(data.get('column_or_index_diffs', []))}")


def check_browser() -> None:
    path = newest("browser-matrix.json")
    if path is None:
        add("UI-01", "browser", False, "缺 browser-matrix.json")
        return
    data = json.loads(read(path))
    results = data.get("results", [])
    rows = sum(len(item.get("pages", [])) for item in results)
    browsers = [item.get("browser") for item in results]
    ok = data.get("failures") == 0 and len(results) == 3 and rows == 96
    add("UI-01", "browser", ok,
        f"{' / '.join(f'{b}' for b in browsers)}：{rows} 个组合、失败 {data.get('failures')}")

    versions = {item.get("browser"): item.get("version") for item in results}
    add("UI-02", "browser", len(versions) == 3 and all(versions.values()),
        f"三类浏览器版本已登记：{versions}")


def check_coverage() -> None:
    path = newest("coverage*.xml")
    if path is None:
        add("COV-01", "coverage", False, "缺 coverage*.xml")
        return
    head = path.read_text(encoding="utf-8")[:2000]
    line = re.search(r'line-rate="([0-9.]+)"', head)
    branch = re.search(r'branch-rate="([0-9.]+)"', head)
    line_rate = float(line.group(1)) if line else 0.0
    branch_rate = float(branch.group(1)) if branch else 0.0
    add("COV-01", "coverage", line_rate >= 0.80,
        f"{path.name}：整体行覆盖 {line_rate * 100:.1f}% ≥ 80%（分支 {branch_rate * 100:.1f}%）")


# --- 3 引用完整性 -----------------------------------------------------------
def check_references() -> None:
    docs = list(I10_DOCS.glob("*.md")) + [ROOT / "docs" / "plans" / "I10.md"]
    pattern = re.compile(r"docs/testing/reports/([A-Za-z0-9._\-]+\.json)")
    missing: list[str] = []
    for doc in docs:
        for name in pattern.findall(read(doc)):
            if not (REPORTS / name).is_file():
                missing.append(f"{doc.name} → {name}")
    add("REF-01", "refs", not missing,
        f"文档引用的产物都存在（缺：{missing or '无'}）")


def main() -> int:
    parser = argparse.ArgumentParser(description="I10 一键验收（只读取数）")
    parser.add_argument("--json-only", action="store_true")
    parser.add_argument("--strict", action="store_true", help="人工签署未完成也算失败")
    args = parser.parse_args()

    check_docs()
    check_registry()
    check_perf()
    check_compat()
    check_browser()
    check_coverage()
    check_references()

    if not args.json_only:
        for item in RESULTS:
            print_result(item)

    failed = [item for item in RESULTS if not item["ok"] and not item["warn"]]
    signed = not any(item["id"] == "REG-04" and not item["ok"] for item in RESULTS)
    status = "pass" if not failed and (signed or not args.strict) else "fail"

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "git_commit": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout.strip(),
        "status": status,
        "strict": args.strict,
        "human_signed": signed,
        "counts": {
            "total": len(RESULTS),
            "passed": sum(1 for item in RESULTS if item["ok"]),
            "failed": len(failed),
            "warnings": len(WARNINGS),
        },
        "warnings": WARNINGS,
        "results": RESULTS,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"accept-i10-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    counts = report["counts"]
    print(
        f"\n{counts['passed']}/{counts['total']} 通过，失败 {counts['failed']}，"
        f"提示 {counts['warnings']}；人工签署：{'齐备' if signed else '未完成'}；结论 {status.upper()}"
    )
    print(f"产物：{out.relative_to(ROOT)}")
    return 0 if status == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
