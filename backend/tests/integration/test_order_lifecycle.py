"""I04-T04 订单生命周期：取消、超时关闭、清理幂等。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.lifecycle import close_expired_orders, count_expired_orders
from apps.orders.models import Order, OrderItem
from common.exceptions import BusinessError

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"


def cancel_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/cancel/"


@pytest.fixture
def category(db):
    return Category.objects.create(name="生命周期分类", slug="test-cat-lifecycle")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="生命周期商品",
        slug="test-product-lifecycle",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="LIFE-SKU-1", price=Decimal("50.00"), stock_total=20
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="王五",
        phone="13800138002",
        province="北京市",
        city="北京市",
        district="朝阳区",
        detail="建国路 5 号",
        is_default=True,
    )


def _reserved(sku) -> int:
    sku.refresh_from_db()
    return sku.stock_reserved


def _create_order(client, sku, address, *, quantity: int = 2, key: str = "") -> dict:
    """用真实下单接口造数据，保证库存占用与生产路径一致。"""
    response = client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": quantity}],
            "address_id": str(address.pk),
            "idempotency_key": key,
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.data


def _expire(order_id: str, *, minutes: int = 1) -> None:
    Order.objects.filter(pk=order_id).update(
        expires_at=timezone.now() - timedelta(minutes=minutes)
    )


def test_cancel_pending_order_releases_stock_once(auth_client, sku, address):
    """[INT-ORDER-13][I04-T04] 取消待支付订单：转 cancelled、记时间与原因、占用库存退回。"""
    created = _create_order(auth_client, sku, address, quantity=3, key="cancel-01")
    assert _reserved(sku) == 3

    response = auth_client.post(cancel_url(created["order_no"]), {"reason": "不想要了"}, format="json")

    assert response.status_code == 200, response.content
    assert response.data["status"] == "cancelled"
    assert response.data["status_display"] == "已取消"
    assert response.data["stock_released"] is True
    assert response.data["cancel_reason"] == "不想要了"
    assert response.data["cancelled_at"] is not None
    assert _reserved(sku) == 0

    order = Order.objects.get(order_no=created["order_no"])
    assert order.status == Order.Status.CANCELLED
    assert order.cancelled_at is not None


def test_repeated_cancel_does_not_release_twice(auth_client, sku, address):
    """[INT-ORDER-14][I04-T04] 重复取消：第二次 200 且 stock_released=false，库存不再变化。"""
    created = _create_order(auth_client, sku, address, quantity=2, key="cancel-02")

    first = auth_client.post(cancel_url(created["order_no"]), {}, format="json")
    second = auth_client.post(cancel_url(created["order_no"]), {}, format="json")

    assert first.status_code == 200, first.content
    assert second.status_code == 200, second.content
    assert first.data["stock_released"] is True
    assert second.data["stock_released"] is False
    # 关键的「只释放一次」：库存回到 0 而不是变成 -2（负数会被 CHECK 拦下，但更该根本不尝试）
    assert _reserved(sku) == 0
    assert Order.objects.get(order_no=created["order_no"]).status == Order.Status.CANCELLED


def test_cancel_closed_order_is_rejected(auth_client, sku, address):
    """[INT-ORDER-15][I04-T04] 已超时关闭的订单不能取消：409 ORDER_NOT_CANCELLABLE。"""
    created = _create_order(auth_client, sku, address, quantity=1, key="cancel-03")
    _expire(created["id"])
    assert close_expired_orders() == 1

    response = auth_client.post(cancel_url(created["order_no"]), {}, format="json")

    assert response.status_code == 409, response.content
    assert response.data["error"]["code"] == "ORDER_NOT_CANCELLABLE"
    assert _reserved(sku) == 0


def test_cancel_foreign_order_is_404(auth_client, make_user, sku, address):
    """[INT-ORDER-16][I04-T04] 他人的订单与不存在的订单同为 404，不泄露单号存在性。"""
    created = _create_order(auth_client, sku, address, quantity=1, key="cancel-04")

    stranger = APIClient()
    stranger.force_authenticate(make_user())
    foreign = stranger.post(cancel_url(created["order_no"]), {}, format="json")
    missing = auth_client.post(cancel_url("20260101000000NOPE"), {}, format="json")

    assert foreign.status_code == 404, foreign.content
    assert foreign.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert missing.status_code == 404, missing.content
    assert missing.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert Order.objects.get(order_no=created["order_no"]).status == Order.Status.PENDING_PAYMENT
    assert _reserved(sku) == 1


def test_cancel_requires_login(api_client, sku, address):
    """[INT-ORDER-17][I04-T04] 未登录取消返回 401。"""
    response = api_client.post(cancel_url("20260101000000NOPE"), {}, format="json")
    assert response.status_code == 401, response.content


def test_close_expired_only_touches_expired_orders(auth_client, sku, address):
    """[INT-ORDER-18][I04-T04] 清理命令只关闭过期单并释放其库存，未过期单保持待支付。"""
    expired = _create_order(auth_client, sku, address, quantity=2, key="close-01")
    alive = _create_order(auth_client, sku, address, quantity=1, key="close-02")
    _expire(expired["id"])
    assert _reserved(sku) == 3

    out = StringIO()
    call_command("close_expired_orders", stdout=out)

    assert "已关闭 1 单" in out.getvalue()
    expired_order = Order.objects.get(order_no=expired["order_no"])
    alive_order = Order.objects.get(order_no=alive["order_no"])
    assert expired_order.status == Order.Status.CLOSED
    assert expired_order.closed_at is not None
    assert alive_order.status == Order.Status.PENDING_PAYMENT
    # 2 件退回、1 件仍占用
    assert _reserved(sku) == 1


def test_repeated_sweep_does_not_release_twice(auth_client, sku, address):
    """[INT-ORDER-19][I04-T04] 清理命令重复执行：第二次关闭 0 单，库存不再变化。"""
    created = _create_order(auth_client, sku, address, quantity=4, key="close-03")
    _expire(created["id"])

    first = StringIO()
    call_command("close_expired_orders", stdout=first)
    second = StringIO()
    call_command("close_expired_orders", stdout=second)

    assert "已关闭 1 单" in first.getvalue()
    assert "没有需要关闭的超时订单" in second.getvalue()
    assert _reserved(sku) == 0
    assert Order.objects.get(order_no=created["order_no"]).status == Order.Status.CLOSED


def test_dry_run_reports_without_writing(auth_client, sku, address):
    """[INT-ORDER-20][I04-T04] --dry-run 只报数量，不改状态、不释放库存。"""
    created = _create_order(auth_client, sku, address, quantity=2, key="close-04")
    _expire(created["id"])
    assert count_expired_orders() == 1

    out = StringIO()
    call_command("close_expired_orders", "--dry-run", stdout=out)

    assert "待关闭 1 单" in out.getvalue()
    assert Order.objects.get(order_no=created["order_no"]).status == Order.Status.PENDING_PAYMENT
    assert _reserved(sku) == 2


def test_cleanup_continues_from_database_after_restart(auth_client, sku, address):
    """[INT-ORDER-21][I04-T04] 待办只存在库里：一轮只关一批，下一次调度（等价重启）继续关剩余。"""
    order_ids = [
        _create_order(auth_client, sku, address, quantity=1, key=f"close-batch-{index}")["id"]
        for index in range(3)
    ]
    for order_id in order_ids:
        _expire(order_id)

    # 第一轮被限流成「一批 1 单」，模拟进程在批次之间退出
    assert close_expired_orders(batch_size=1, max_batches=1) == 1
    assert _reserved(sku) == 2
    assert count_expired_orders() == 2

    # 新一次调度（新进程、无内存状态）读库里剩余待办继续处理
    assert close_expired_orders() == 2
    assert _reserved(sku) == 0
    assert Order.objects.filter(status=Order.Status.CLOSED).count() == 3


def test_cancel_reports_business_error_without_side_effects(user, sku, address):
    """[INT-ORDER-22][I04-T04] 服务层直接调用同样返回 ORDER_NOT_FOUND，不产生任何写入。"""
    with pytest.raises(BusinessError) as excinfo:
        from apps.orders.lifecycle import cancel_order

        cancel_order(user, "20260101000000NOPE")

    assert excinfo.value.detail["error"]["code"] == "ORDER_NOT_FOUND"
    assert Order.objects.count() == 0
    assert _reserved(sku) == 0


def test_cancel_order_with_deleted_sku_skips_stock_ops(auth_client, sku, address):
    """[INT-ORDER-34][I10-T01] 订单项 SKU 已删除（SET_NULL）：取消照常流转，不锁库存也不报错。"""
    created = _create_order(auth_client, sku, address, quantity=2, key="cancel-34")
    assert _reserved(sku) == 2
    # 模拟商品下架后 SKU 被删：历史订单保留行，但 sku 置空
    OrderItem.objects.filter(order_id=created["id"]).update(sku=None)

    response = auth_client.post(cancel_url(created["order_no"]), {}, format="json")

    assert response.status_code == 200, response.content
    assert response.data["status"] == "cancelled"
    assert response.data["stock_released"] is True
    # 没有可归属的行，因此不动任何 SKU（保持取消前的 2，而不是被误减或抛异常）
    assert _reserved(sku) == 2


def test_close_expired_rejects_non_positive_batch_size(db):
    """[INT-ORDER-35][I10-T01] 清理批大小守卫：0 与负数直接 ValueError，不进入查询。"""
    for bad in (0, -1):
        with pytest.raises(ValueError):
            close_expired_orders(batch_size=bad)


def test_ship_rejects_non_operator_before_lookup(user):
    """[INT-SHIP-13][I10-T01] 服务层权限兜底先于订单查询：普通用户直调 403，不泄露单号。"""
    from apps.orders.lifecycle import ship_order

    with pytest.raises(BusinessError) as excinfo:
        ship_order(user, "20260101000000NOPE")

    assert excinfo.value.detail["error"]["code"] == "FORBIDDEN"
    assert Order.objects.count() == 0
