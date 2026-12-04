"""I10-T03 安全自查：把验收清单第一条变成一条可复现命令。

覆盖 `docs/plans/I10.md` §2 I10-T03 的安全四项：
  对象级权限 / CSRF / 上传 / XSS / 失效令牌（外加生产配置自检）。

28 条检查的实现在 `scripts/i10/security_checks.py`（拆开是为了守住单文件 400 行上限），
这里只做「造数 → 跑组 → 清理 → 报表」的编排。

用法（仓库根目录）：

    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py
    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py --markdown
    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py --only authz

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from security_checks import (  # noqa: E402
    GROUPS,
    RESULTS,
    SUFFIX,
    Address,
    CartItem,
    Conversation,
    ContentPage,
    Notification,
    Order,
    Product,
    User,
    CREATED_USERS,
    make_catalog,
    make_user,
)


def cleanup() -> None:
    """按造数顺序反着删；单步失败只告警，不让收尾掩盖检查结论。"""
    pks = [u.pk for u in CREATED_USERS if u.pk]
    safe_ops = [
        ("会话", lambda: Conversation.objects.filter(user_id__in=pks).delete()),
        ("通知", lambda: Notification.objects.filter(user_id__in=pks).delete()),
        ("购物车", lambda: CartItem.objects.filter(user_id__in=pks).delete()),
        ("订单", lambda: Order.objects.filter(user_id__in=pks).delete()),
        ("地址", lambda: Address.objects.filter(user_id__in=pks).delete()),
        ("商品", lambda: Product.objects.filter(slug__endswith=SUFFIX).delete()),
        ("页面", lambda: ContentPage.objects.filter(slug__endswith=SUFFIX).delete()),
        ("用户", lambda: User.objects.filter(pk__in=pks).delete()),
    ]
    for label, fn in safe_ops:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] 清理{label}失败：{exc}")
    leftover = User.objects.filter(username__startswith=f"i10sec_{SUFFIX}").count()
    if leftover:
        print(f"[WARN] 仍有 {leftover} 个自查用户残留，请手工清理")


def run(only: str | None = None) -> tuple[int, int]:
    """跑一遍（或只跑一组）检查，返回 ``(通过数, 总数)``。"""
    owner = make_user("owner")
    stranger = make_user("stranger")
    product, sku = make_catalog()
    try:
        for name, fn in GROUPS.items():
            if only and only != name:
                continue
            if name == "authz":
                fn(owner, stranger, product, sku)
            else:
                fn()
    finally:
        cleanup()
    passed = sum(1 for *_, ok, _ in RESULTS if ok)
    return passed, len(RESULTS)


def main() -> int:
    parser = argparse.ArgumentParser(description="I10-T03 安全自查")
    parser.add_argument("--markdown", action="store_true", help="按 Markdown 表格输出")
    parser.add_argument("--only", choices=list(GROUPS), help="只跑某一组")
    args = parser.parse_args()

    passed, total = run(args.only)
    print()
    print(f"安全自查 {passed}/{total} 通过")
    if args.markdown:
        print()
        print("| 编号 | 分组 | 结论 | 证据 |")
        print("| --- | --- | --- | --- |")
        for cid, group, ok, detail in RESULTS:
            print(f"| {cid} | {group} | {'通过' if ok else '失败'} | {detail} |")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
