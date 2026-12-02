"""I06 人工复核脚本：L2 只读复核 + L3 负向实验。

把 `docs/acceptance/I06/复核指南.md` 的 L2/L3 变成一条命令，输出 PASS/FAIL 表供项目所有者
对照判定。它不是 pytest：断言独立写在这里，且跑完**自清理**临时数据（见 cleanup）。

用法（任意目录）：

    backend\\.venv\\Scripts\\python.exe scripts\\accept-i06.py             # L2 + L3
    backend\\.venv\\Scripts\\python.exe scripts\\accept-i06.py --read-only  # 只跑 L2，不写库

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from apps.accounts.models import Address, AuditLog  # noqa: E402
from apps.catalog.models import Category, Product, SKU  # noqa: E402
from apps.coupons.models import Coupon, CouponTemplate  # noqa: E402
from apps.orders.models import Order, OrderEvent  # noqa: E402
from apps.payments.models import PaymentAttempt  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
SKU_CODE = f"ACC-{uuid.uuid4().hex[:8]}"

# DRF 的 APIClient 走 ``testserver`` 主机名；开发设置默认不含它（pytest 用 settings.test）。
if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]


def record(check_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((check_id, ok, detail))


def code_of(response) -> str:
    data = getattr(response, "data", None) or {}
    return (data.get("error") or {}).get("code", "")


def api(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def l2_checks() -> None:
    """四项只读复核，不依赖任何 pytest 断言。"""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
        ).stdout.strip()

    changed = git(
        "diff", "--name-only", "baseline-008", "--",
        "backend/apps/orders/migrations", "backend/apps/payments/migrations",
    ).splitlines()
    legacy = [n for n in changed if "/0003_" in n or "/0004_" in n or "payments/migrations/0001" in n]
    added = [n for n in changed if n not in legacy]
    record(
        "L2-1 既有迁移未被改写",
        not legacy and any("0005_order_coupon_no" in n for n in added),
        f"0003/0004/0001 改动={legacy or '无'}；新增={added or '无'}",
    )

    sources = [p for p in (ROOT / "backend" / "apps").rglob("*.py") if "migrations" not in p.parts]
    minus = sorted(p.name for p in sources if "subtotal - " in p.read_text(encoding="utf-8"))
    record("L2-2 金额只有两处算式", minus == ["creation.py", "services.py"], f"含算式文件={minus}")

    external = []
    for app in ("coupons", "payments"):
        for path in (ROOT / "backend" / "apps" / app).rglob("*.py"):
            if "migrations" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            if any(token in text for token in ("requests.", "httpx", "urllib", "aiohttp")):
                external.append(path.name)
    record("L2-3 券/支付侧无外部调用", not external, f"命中={external or '无'}")

    view = (ROOT / "frontend" / "src" / "views" / "OrderDetailView.vue").read_text(encoding="utf-8")
    guards = view.count('v-if="allows(')
    record(
        "L2-4 按钮只认 allowed_actions",
        "allowed_actions" in view and guards >= 4,
        f"allows(...) 守卫={guards} 处",
    )


def l3_checks() -> None:
    """六个负向实验：故意破坏前提，看是否按预期拒绝。写完自清理。"""
    User = get_user_model()
    suffix = uuid.uuid4().hex[:8]
    now = timezone.now()

    user_a = User.objects.create_user(username=f"acc_a_{suffix}", password="Pass2026!")
    user_b = User.objects.create_user(username=f"acc_b_{suffix}", password="Pass2026!")
    users = [user_a, user_b]
    address_a = Address.objects.create(
        user=user_a, recipient="复核 A", phone="13700137000",
        province="广东省", city="深圳市", district="南山区", detail="复核 1 号",
    )
    address_b = Address.objects.create(
        user=user_b, recipient="复核 B", phone="13700137001",
        province="广东省", city="深圳市", district="南山区", detail="复核 2 号",
    )
    category = Category.objects.create(name=f"复核分类{suffix}", slug=f"acc-cat-{suffix}")
    product = Product.objects.create(
        category=category, title=f"复核商品{suffix}", slug=f"acc-prod-{suffix}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product, sku_code=SKU_CODE, price=Decimal("100.00"), stock_total=10
    )
    # 零元单需要「面额 > 小计」：50 元小计配 100 元券。
    sku_cheap = SKU.objects.create(
        product=product, sku_code=f"{SKU_CODE}-50", price=Decimal("50.00"), stock_total=10
    )

    def template(name: str, **overrides) -> CouponTemplate:
        values = {
            "name": f"{name}-{suffix}", "discount_amount": Decimal("10.00"),
            "min_spend": Decimal("50.00"), "total_quantity": 2, "valid_days": 7,
        }
        values.update(overrides)
        return CouponTemplate.objects.create(**values)

    t_future = template("复核未开始", claim_start=now + timedelta(days=1))
    t_main = template("复核主用")
    t_lock = template("复核释放")
    t_pay = template("复核先到期")
    templates = [t_future, t_main, t_lock, t_pay]

    client_a, client_b = api(user_a), api(user_b)

    def claim(client, tpl):
        return client.post(f"/api/v1/coupon-templates/{tpl.pk}/claim/", {}, format="json")

    def create_order(client, coupon, key: str, address=None, sku_obj=None):
        payload = {
            "items": [{"sku_id": str((sku_obj or sku).pk), "quantity": 1}],
            "address_id": str((address or address_a).pk),
            "coupon_id": str(coupon.pk) if coupon is not None else None,
            "idempotency_key": key,
        }
        return client.post("/api/v1/checkout/orders/", payload, format="json")

    try:
        # L3-1 未生效模板不能领
        blocked = claim(client_a, t_future)
        record(
            "L3-1 未生效模板领取被拒",
            blocked.status_code == 409 and code_of(blocked) == "COUPON_NOT_CLAIMABLE",
            f"{blocked.status_code} / {code_of(blocked) or '-'}",
        )

        # L3-2 同用户同模板限领一次（同时让 t_main 的 issued_count>0，供 L3-3 用）
        first = claim(client_a, t_main)
        second = claim(client_a, t_main)
        coupon_a1 = Coupon.objects.filter(user=user_a, template=t_main).first()
        record(
            "L3-2 重复领取被拒",
            first.status_code == 201 and second.status_code == 409
            and code_of(second) == "COUPON_ALREADY_CLAIMED",
            f"首次 {first.status_code}，再次 {second.status_code} / {code_of(second) or '-'}",
        )

        # L3-3 已发券模板关键规则不可改，is_active 仍可改
        frozen_ok = False
        t_main.refresh_from_db()
        t_main.discount_amount = Decimal("99.00")
        try:
            t_main.save()
        except ValidationError as exc:
            frozen_ok = "不可修改" in str(exc)
        t_main.refresh_from_db()
        t_main.is_active = False
        t_main.save()
        t_main.refresh_from_db()
        toggle_ok = t_main.is_active is False
        t_main.is_active = True
        t_main.save()
        record(
            "L3-3 已发券模板规则冻结", frozen_ok and toggle_ok,
            f"改面额被拒={frozen_ok}，改 is_active 可存={toggle_ok}",
        )

        # L3-4 他人券与不存在的券：同为 404 且响应体一致
        foreign = create_order(client_b, coupon_a1, f"acc-b-{suffix}", address=address_b)
        missing = client_b.post(
            "/api/v1/checkout/orders/",
            {
                "items": [{"sku_id": str(sku.pk), "quantity": 1}],
                "address_id": str(address_b.pk),
                "coupon_id": "999999999",
                "idempotency_key": f"acc-m-{suffix}",
            },
            format="json",
        )
        record(
            "L3-4 他人券不泄露归属",
            foreign.status_code == 404 and code_of(foreign) == "COUPON_NOT_FOUND"
            and missing.status_code == 404
            and foreign.data.get("error") == missing.data.get("error"),
            f"他人券 {foreign.status_code}/{code_of(foreign)}，不存在 {missing.status_code}/{code_of(missing)}，error 体相同={foreign.data.get('error') == missing.data.get('error')}",
        )

        # L3-5 券在挂单期间过期 → 取消释放后应为 expired，不能再用
        coupon_a2 = Coupon.objects.filter(user=user_a, template=t_lock).first()
        if coupon_a2 is None:
            claim(client_a, t_lock)
            coupon_a2 = Coupon.objects.get(user=user_a, template=t_lock)
        locked = create_order(client_a, coupon_a2, f"acc-l5-{suffix}")
        Coupon.objects.filter(pk=coupon_a2.pk).update(
            valid_from=now - timedelta(hours=2), valid_until=now - timedelta(minutes=1)
        )
        order_no = (locked.data or {}).get("order_no", "")
        cancelled = client_a.post(f"/api/v1/orders/{order_no}/cancel/", {}, format="json")
        coupon_a2.refresh_from_db()
        again = create_order(client_a, coupon_a2, f"acc-l5b-{suffix}")
        record(
            "L3-5 过期券释放后不可复用",
            locked.status_code == 201 and cancelled.status_code == 200
            and coupon_a2.status == Coupon.Status.EXPIRED
            and again.status_code == 409 and code_of(again) == "COUPON_EXPIRED",
            f"下单 {locked.status_code}，取消 {cancelled.status_code}，释放后 {coupon_a2.status}，复用 {again.status_code}/{code_of(again)}",
        )

        # L3-6 券先到期、订单未到期：支付仍应成功
        coupon_a3 = Coupon.objects.filter(user=user_a, template=t_pay).first()
        if coupon_a3 is None:
            claim(client_a, t_pay)
            coupon_a3 = Coupon.objects.get(user=user_a, template=t_pay)
        pending = create_order(client_a, coupon_a3, f"acc-l6-{suffix}")
        Coupon.objects.filter(pk=coupon_a3.pk).update(
            valid_from=now - timedelta(hours=2), valid_until=now - timedelta(minutes=1)
        )
        pay_no = (pending.data or {}).get("order_no", "")
        paid = client_a.post(
            f"/api/v1/orders/{pay_no}/mock-payments/",
            {"result": "success"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"acc-pay-{suffix}",
        )
        coupon_a3.refresh_from_db()
        paid_order = Order.objects.filter(order_no=pay_no).first()
        record(
            "L3-6 券先到期仍可核销",
            pending.status_code == 201 and paid.status_code == 201
            and coupon_a3.status == Coupon.Status.USED
            and paid_order is not None and paid_order.status == Order.Status.PAID,
            f"下单 {pending.status_code}，支付 {paid.status_code}，券 {coupon_a3.status}，订单 {getattr(paid_order, 'status', '-')}",
        )

        # L3-7 未达门槛：列表标不可用并给原因；硬塞进报价/下单都被 409 拦住
        t_high = template("复核高门槛", discount_amount=Decimal("300.00"),
                          min_spend=Decimal("2000.00"))
        templates.append(t_high)
        claim(client_a, t_high)
        coupon_high = Coupon.objects.get(user=user_a, template=t_high)
        listed = client_a.get("/api/v1/coupons/?subtotal=100.00")
        rows = (listed.data or {}).get("items") or []
        high_option = next(
            (o for o in rows if str(o.get("id")) == str(coupon_high.pk)), {}
        )
        quote = client_a.post(
            "/api/v1/checkout/quote/",
            {"items": [{"sku_id": str(sku.pk), "quantity": 1}],
             "address_id": str(address_a.pk), "coupon_id": str(coupon_high.pk)},
            format="json",
        )
        below = create_order(client_a, coupon_high, f"acc-l7-{suffix}")
        fields = ((below.data or {}).get("error") or {}).get("fields") or {}
        record(
            "L3-7 未达门槛不可用",
            listed.status_code == 200 and high_option.get("usable") is False
            and "未达到使用门槛" in (high_option.get("unusable_reason") or "")
            and quote.status_code == 409 and code_of(quote) == "COUPON_THRESHOLD_NOT_MET"
            and below.status_code == 409 and code_of(below) == "COUPON_THRESHOLD_NOT_MET"
            and fields.get("min_spend") == "2000.00" and fields.get("subtotal") == "100.00",
            f"列表 {listed.status_code} 行数={len(rows)} 可用={high_option.get('usable')} 原因={high_option.get('unusable_reason') or '-'}；报价 {quote.status_code}/{code_of(quote)}；下单 {below.status_code}/{code_of(below)} 回带={fields or '-'}",
        )

        # L3-8 零元单：折扣封顶到小计，应付 0.00 且仍可模拟确认
        t_zero = template("复核零元", discount_amount=Decimal("100.00"),
                          min_spend=Decimal("0.00"))
        templates.append(t_zero)
        claim(client_a, t_zero)
        coupon_zero = Coupon.objects.get(user=user_a, template=t_zero)
        quote_zero = client_a.post(
            "/api/v1/checkout/quote/",
            {"items": [{"sku_id": str(sku_cheap.pk), "quantity": 1}],
             "address_id": str(address_a.pk), "coupon_id": str(coupon_zero.pk)},
            format="json",
        )
        quoted = quote_zero.data or {}
        zero_order = create_order(client_a, coupon_zero, f"acc-l8-{suffix}", sku_obj=sku_cheap)
        zero_no = (zero_order.data or {}).get("order_no", "")
        zero_paid = client_a.post(
            f"/api/v1/orders/{zero_no}/mock-payments/",
            {"result": "success"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"acc-pay0-{suffix}",
        )
        coupon_zero.refresh_from_db()
        zero_row = Order.objects.filter(order_no=zero_no).first()
        record(
            "L3-8 零元单应付 0.00 可确认",
            quoted.get("subtotal") == "50.00" and quoted.get("discount_amount") == "50.00"
            and quoted.get("payable_amount") == "0.00"
            and zero_order.status_code == 201
            and str((zero_order.data or {}).get("payable_amount")) == "0.00"
            and zero_paid.status_code == 201
            and coupon_zero.status == Coupon.Status.USED
            and zero_row is not None and zero_row.status == Order.Status.PAID,
            f"报价 小计={quoted.get('subtotal')} 优惠={quoted.get('discount_amount')} 应付={quoted.get('payable_amount')}；下单 {zero_order.status_code}，支付 {zero_paid.status_code}，券 {coupon_zero.status}，订单 {getattr(zero_row, 'status', '-')}",
        )
    finally:
        cleanup(users, templates)


def cleanup(users, templates) -> None:
    """按外键依赖顺序删除本次写入；单条失败只告警，不掩盖复核结果。"""

    def safe(label: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 清理失败必须显式暴露
            print(f"[WARN] 清理 {label} 失败：{exc}")

    safe("流水", lambda: PaymentAttempt.objects.filter(order__user__in=users).delete())
    safe("订单事件", lambda: OrderEvent.objects.filter(order__user__in=users).delete())
    safe("订单", lambda: Order.objects.filter(user__in=users).delete())
    safe("用户券", lambda: Coupon.objects.filter(user__in=users).delete())
    safe("审计", lambda: AuditLog.objects.filter(actor__in=users).delete())
    safe("地址", lambda: Address.objects.filter(user__in=users).delete())
    safe("SKU", lambda: SKU.objects.filter(sku_code__startswith=SKU_CODE).delete())
    safe("商品", lambda: Product.objects.filter(slug__startswith="acc-prod-").delete())
    safe("分类", lambda: Category.objects.filter(slug__startswith="acc-cat-").delete())
    safe("模板", lambda: CouponTemplate.objects.filter(pk__in=[t.pk for t in templates]).delete())
    safe("用户", lambda: get_user_model().objects.filter(pk__in=[u.pk for u in users]).delete())

    leftover = {
        "用户": get_user_model().objects.filter(pk__in=[u.pk for u in users]).count(),
        "订单": Order.objects.filter(user__in=users).count(),
        "用户券": Coupon.objects.filter(user__in=users).count(),
        "模板": CouponTemplate.objects.filter(pk__in=[t.pk for t in templates]).count(),
        "SKU": SKU.objects.filter(sku_code__startswith=SKU_CODE).count(),
    }
    remaining = {k: v for k, v in leftover.items() if v}
    if remaining:
        print(f"[WARN] 临时数据残留：{remaining}（请手工清理，勿留到演示库）")


def sweep_stale() -> None:
    """清理历史上被中断的复核运行（用户名固定前缀），保证重复执行不留痕。"""
    User = get_user_model()
    stale = list(
        User.objects.filter(username__startswith="acc_a_")
        | User.objects.filter(username__startswith="acc_b_")
    )
    if stale:
        cleanup(stale, [])


def main() -> int:
    parser = argparse.ArgumentParser(description="I06 人工复核：L2 只读 + L3 负向实验")
    parser.add_argument("--read-only", action="store_true", help="只跑 L2，不写库")
    args = parser.parse_args()

    started = time.perf_counter()
    l2_checks()
    if not args.read_only:
        sweep_stale()
        try:
            l3_checks()
        except Exception as exc:  # noqa: BLE001 - 脚本自身异常也要进表
            record("L3-0 脚本执行异常", False, f"{type(exc).__name__}: {exc}")

    print()
    for check_id, ok, detail in RESULTS:
        print(f"  [{'PASS' if ok else 'FAIL'}] {check_id}  {detail}")
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    elapsed = time.perf_counter() - started
    print()
    print(f"汇总：{passed}/{len(RESULTS)} 通过，用时 {elapsed:.1f}s"
          + ("（--read-only，未写库）" if args.read_only else "（L3 临时数据已清理）"))
    print("判定仍由你写：本表只提供你要求的可复核证据。")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
