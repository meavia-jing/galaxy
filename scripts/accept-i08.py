"""I08 人工复核入口：把 `docs/acceptance/I08/签署清单.md` 的 12 行变成一条命令。

L0 只读（表结构/约束/迁移），T01~T03 用临时数据实跑并**自清理**。
它不替代 pytest：断言独立写在这里，输出 PASS/FAIL 供项目所有者对照判定。

用法（任意目录）：

    backend\\.venv\\Scripts\\python.exe scripts\\accept-i08.py             # L0 + T01~T03
    backend\\.venv\\Scripts\\python.exe scripts\\accept-i08.py --read-only  # 只跑 L0，不写库

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from accept_i08 import common, display, moderation, structure, submission  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="I08 人工复核：L0 只读 + T01~T03 写临时数据")
    parser.add_argument("--read-only", action="store_true", help="只跑 L0，不写库")
    args = parser.parse_args()

    started = time.perf_counter()
    structure.l0_checks()
    users: list = []
    if not args.read_only:
        common.sweep_stale()
        try:
            submission.t01_checks(users)
            moderation.t02_checks(users)
            display.t03_checks(users)
        except Exception as exc:  # noqa: BLE001 - 脚本自身异常也要进表
            common.record("T01~T03-0 脚本执行异常", False, f"{type(exc).__name__}: {exc}")
        finally:
            common.cleanup(users)

    print()
    for check_id, ok, detail in common.RESULTS:
        print(f"  [{'PASS' if ok else 'FAIL'}] {check_id}  {detail}")
    passed = sum(1 for _, ok, _ in common.RESULTS if ok)
    elapsed = time.perf_counter() - started
    print()
    print(
        f"汇总：{passed}/{len(common.RESULTS)} 通过，用时 {elapsed:.1f}s"
        + ("（--read-only，未写库）" if args.read_only else "（临时数据已清理）")
    )
    print("判定仍由你写：本表只提供可复核证据。")
    return 0 if passed == len(common.RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
