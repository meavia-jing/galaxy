"""I08 人工复核入口：把 `docs/acceptance/I08/签署清单.md` 的 12 行变成一条命令。

L0 只读（表结构/约束/迁移），T01~T03 用临时数据实跑并**自清理**。
它不替代 pytest：断言独立写在这里，输出 PASS/FAIL 供项目所有者对照判定。

用法（任意目录）：

    backend\\.venv\\Scripts\\python.exe scripts\\accept-i08.py             # L0 + T01~T03
    backend\\.venv\\Scripts\\python.exe scripts\\accept-i08.py --read-only  # 只跑 L0，不写库
    backend\\.venv\\Scripts\\python.exe scripts\\accept-i08.py --verbose    # 连 Django 请求日志一起看

默认屏蔽 ``django.request`` 的 WARNING：本脚本会**故意**制造 409/400/404（并发、越权、
参数边界），那些 `Conflict:` / `Bad Request:` 行会把 [PASS] 表埋掉。真出问题时 Django
仍会打 ERROR，脚本自己的异常也会进表，所以静默只影响这些「预期内的失败请求」。

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import logging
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

# 只压「请求被业务规则拒绝」这一类日志；ERROR 及以上照常输出。
NOISY_LOGGERS = ("django.request",)


def silence_expected_failures() -> None:
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.ERROR)


def main() -> int:
    parser = argparse.ArgumentParser(description="I08 人工复核：L0 只读 + T01~T03 写临时数据")
    parser.add_argument("--read-only", action="store_true", help="只跑 L0，不写库")
    parser.add_argument(
        "--verbose", action="store_true", help="保留 Django 请求日志（默认只显示 ERROR）"
    )
    args = parser.parse_args()
    if not args.verbose:
        silence_expected_failures()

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
