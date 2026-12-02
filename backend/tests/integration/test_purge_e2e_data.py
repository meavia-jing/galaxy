"""purge_e2e_data 命令：清理 E2E 痕迹并还原库存与券发放量（INT-PURGE-01~06）。"""
from __future__ import annotations

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.cart.models import CartItem
from apps.coupons.models import Coupon, CouponEvent
from apps.orders.models import Order
from apps.payments.models import PaymentAttempt
from tests.support.coupon_fixtures import (
    make_address,
    make_coupon,
    make_sku,
    make_template,
    make_user,
)

pytestmark = pytest.mark.django_db
User = get_user_model()
ORDER_URL = "/api/v1/checkout/orders/"
PAY_URL = "/api/v1/orders/{order_no}/mock-payments/"


def run(*args) -> str:
    out, err = StringIO(), StringIO()
    call_command("purge_e2e_data", *args, stdout=out, stderr=err)
    return out.getvalue() + err.getvalue()


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def create_order(user, sku, address, coupon=None, key="purge-key"):
    body = {
        "items": [{"sku_id": str(sku.pk), "quantity": 1}],
        "address_id": str(address.pk),
        "idempotency_key": key,
    }
    if coupon is not None:
        body["coupon_id"] = str(coupon.pk)
    return client_for(user).post(ORDER_URL, body, format="json")


def pay(user, order_no, key="purge-pay"):
    return client_for(user).post(
        PAY_URL.format(order_no=order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


def test_int_purge_01_dry_run_reports_without_writing():
    """[INT-PURGE-01][I06-T04] 默认只统计：打印将清理的数量，不删任何数据。"""
    user = make_user(prefix="coupon")
    make_address(user)

    output = run()

    assert "dry-run" in output
    assert User.objects.filter(pk=user.pk).exists()


def test_int_purge_02_confirm_deletes_e2e_children():
    """[INT-PURGE-02][I06-T04] --confirm 删除用户及其订单、券、地址、购物车行。"""
    user = make_user(prefix="coupon")
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user)
    CartItem.objects.create(user=user, sku=sku, quantity=1)
    created = create_order(user, sku, address, coupon)

    assert created.status_code == 201, created.data

    run("--confirm")

    assert not User.objects.filter(pk=user.pk).exists()
    assert not Order.objects.filter(user_id=user.pk).exists()
    assert not Coupon.objects.filter(user_id=user.pk).exists()
    assert not CartItem.objects.filter(user_id=user.pk).exists()
    assert not PaymentAttempt.objects.filter(order__user_id=user.pk).exists()


def test_int_purge_03_restores_stock_by_order_status():
    """[INT-PURGE-03][I06-T04] 待支付单还占用、已支付单还总量，跑完库存回到原点。"""
    user = make_user(prefix="pay")
    address = make_address(user)
    sku_pending = make_sku(price="100.00", stock=10)
    sku_paid = make_sku(price="100.00", stock=10)

    pending = create_order(user, sku_pending, address, key="purge-p")
    assert pending.status_code == 201, pending.data
    paid_order = create_order(user, sku_paid, address, key="purge-q")
    assert paid_order.status_code == 201, paid_order.data
    assert pay(user, paid_order.data["order_no"]).status_code == 201

    sku_pending.refresh_from_db()
    sku_paid.refresh_from_db()
    assert (sku_pending.stock_total, sku_pending.stock_reserved) == (10, 1)
    assert (sku_paid.stock_total, sku_paid.stock_reserved) == (9, 0)

    run("--confirm")

    sku_pending.refresh_from_db()
    sku_paid.refresh_from_db()
    assert (sku_pending.stock_total, sku_pending.stock_reserved) == (10, 0)
    assert (sku_paid.stock_total, sku_paid.stock_reserved) == (10, 0)


def test_int_purge_04_restores_issued_count():
    """[INT-PURGE-04][I06-T04] 删券后把模板 issued_count 减回去，配额不被测试跑空。"""
    template = make_template(total_quantity=10)
    user = make_user(prefix="coupon")
    make_coupon(user, template=template)
    template.refresh_from_db()
    assert template.issued_count == 1

    run("--confirm")

    template.refresh_from_db()
    assert template.issued_count == 0


def test_int_purge_05_leaves_real_users_alone():
    """[INT-PURGE-05][I06-T04] 前缀不匹配的真实用户与数据一律不动。"""
    real = make_user(prefix="demo")
    e2e = make_user(prefix="coupon")
    make_address(real)
    make_address(e2e)

    run("--confirm")

    assert User.objects.filter(pk=real.pk).exists()
    assert not User.objects.filter(pk=e2e.pk).exists()


def test_int_purge_06_second_run_is_noop():
    """[INT-PURGE-06][I06-T04] 没有可删数据时只打印提示，不报错也不重复还原。"""
    user = make_user(prefix="cart")
    make_address(user)

    run("--confirm")
    output = run("--confirm")

    assert "没有匹配" in output
    assert not User.objects.filter(pk=user.pk).exists()


def test_int_purge_07_unknown_prefix_is_rejected():
    """[INT-PURGE-07][I06-T04] 未登记前缀直接拒绝，避免命令变成按任意字符串删用户。"""
    user = make_user(prefix="coupon")

    output = run("--prefix", "someone", "--confirm")

    assert "未登记的前缀" in output
    assert User.objects.filter(pk=user.pk).exists()


def test_int_purge_09_every_spec_prefix_is_registered():
    """[INT-PURGE-09][I08-T03] e2e 里用的用户名前缀都已登记白名单。

    `review.spec.ts` 最初用了 `review` 前缀而没登记，跑完 E2E 会留下账号；
    这条用例直接扫 spec 文件，新增用例忘了改白名单就会被挡住。
    """
    import re
    from pathlib import Path

    from apps.core.management.commands.purge_e2e_data import E2E_PREFIXES

    e2e_dir = Path(__file__).resolve().parents[3] / "frontend" / "e2e"
    used: set[str] = set()
    for path in e2e_dir.glob("*.ts"):
        used |= set(
            re.findall(
                r"uniqueUsername\(\s*['\"]([a-z0-9]+)['\"]", path.read_text(encoding="utf-8")
            )
        )

    assert used, "没有扫到任何 uniqueUsername('...') 前缀，正则或目录结构变了"
    assert used <= set(E2E_PREFIXES), f"未登记的前缀：{sorted(used - set(E2E_PREFIXES))}"


def test_int_purge_08_clears_notifications_and_coupon_events():
    """[INT-PURGE-08][I07-T02] 通知、投递任务、领券事件随 E2E 用户一起清干净。"""
    from apps.coupons.services import claim_coupon
    from apps.notifications.models import Notification, NotificationOutbox
    from apps.notifications.services import consume

    user = make_user(prefix="notif")
    template = make_template()
    claim_coupon(user, template.pk)
    Order.objects.create(
        user=user,
        subtotal="10.00",
        discount_amount="0.00",
        shipping_amount="0.00",
        payable_amount="10.00",
    )
    consume(now=timezone.now())
    assert Notification.objects.filter(user=user).exists()
    assert NotificationOutbox.objects.filter(user=user).exists()

    output = run("--confirm")

    assert "通知 1" in output
    assert not Notification.objects.filter(user_id=user.pk).exists()
    assert not NotificationOutbox.objects.filter(user_id=user.pk).exists()
    assert not CouponEvent.objects.filter(user_id=user.pk).exists()
    template.refresh_from_db()
    assert template.issued_count == 0
