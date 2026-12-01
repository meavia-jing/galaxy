"""I04-T05 订单列表、详情与状态日志。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.lifecycle import cancel_order, close_expired_orders
from apps.orders.models import Order, OrderEvent

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"
LIST_URL = "/api/v1/orders/"


def detail_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/"


def cancel_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/cancel/"


@pytest.fixture
def category(db):
    return Category.objects.create(name="列表分类", slug="test-cat-order-list")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="列表商品",
        slug="test-product-order-list",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="LIST-SKU-1", price=Decimal("30.00"), stock_total=50
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="赵六",
        phone="13800138003",
        province="浙江省",
        city="杭州市",
        district="西湖区",
        detail="文三路 18 号",
    )


def place_order(client, sku, address, *, quantity: int = 1, key: str | None = None):
    """走真实接口下单，返回订单响应体。"""
    response = client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": quantity}],
            "address_id": str(address.pk),
            "idempotency_key": key,
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    return response.data


def test_int_order_24_list_only_returns_own_orders(auth_client, sku, address, make_user):
    """[INT-ORDER-24][I04-T05] 列表只含本人订单，分页结构与排序符合契约。"""
    mine = place_order(auth_client, sku, address, quantity=2, key="list-mine")

    other = make_user()
    other_address = Address.objects.create(
        user=other,
        recipient="他人",
        phone="13800138004",
        province="江苏省",
        city="南京市",
        district="鼓楼区",
        detail="中山路 1 号",
    )
    other_client = APIClient()
    other_client.force_authenticate(user=other)
    theirs = place_order(other_client, sku, other_address, key="list-theirs")

    response = auth_client.get(LIST_URL)
    assert response.status_code == 200
    body = response.data
    assert set(body) == {"items", "page", "page_size", "total"}
    assert body["total"] == 1
    assert [row["order_no"] for row in body["items"]] == [mine["order_no"]]
    assert theirs["order_no"] not in str(body)

    row = body["items"][0]
    assert row["item_count"] == 2
    assert row["titles"] == ["列表商品"]
    assert row["payable_amount"] == "60.00"


def test_int_order_25_list_filters_by_status_and_rejects_unknown(auth_client, sku, address):
    """[INT-ORDER-25][I04-T05] status 可筛选；非法状态 400 而不是静默返回空。"""
    kept = place_order(auth_client, sku, address, key="filter-keep")
    dropped = place_order(auth_client, sku, address, key="filter-drop")
    assert auth_client.post(cancel_url(dropped["order_no"]), {}, format="json").status_code == 200

    open_rows = auth_client.get(LIST_URL, {"status": "pending_payment"}).data
    assert [row["order_no"] for row in open_rows["items"]] == [kept["order_no"]]

    cancelled_rows = auth_client.get(LIST_URL, {"status": "cancelled"}).data
    assert [row["order_no"] for row in cancelled_rows["items"]] == [dropped["order_no"]]

    # 注：I05 引入 paid/shipped/completed 后，"paid" 已是合法状态，故这里改用真正的
    # 未知值 "refunded"（本系统不做退款）来验证「非法状态必须 400 而不是静默空列表」。
    bad = auth_client.get(LIST_URL, {"status": "refunded"})
    assert bad.status_code == 400
    assert bad.data["error"]["code"] == "INVALID_ORDER_STATUS"
    assert bad.data["error"]["fields"]["status"] == "refunded"


def test_int_order_26_detail_returns_snapshot_and_events(auth_client, sku, address):
    """[INT-ORDER-26][I04-T05] 详情带快照与状态日志，创建事件随下单落库。"""
    created = place_order(auth_client, sku, address, quantity=3, key="detail-1")

    response = auth_client.get(detail_url(created["order_no"]))
    assert response.status_code == 200
    body = response.data
    assert body["order_no"] == created["order_no"]
    assert body["items"][0]["unit_price"] == "30.00"
    assert body["items"][0]["quantity"] == 3
    assert body["address"]["recipient"] == "赵六"

    assert len(body["events"]) == 1
    event = body["events"][0]
    assert event["event_type"] == "created"
    assert event["from_status"] == ""
    assert event["to_status"] == "pending_payment"
    assert event["source"] == "user"

    # event_key 是确定性推导：订单号 + 事件类型
    assert OrderEvent.objects.filter(event_key=f"{created['order_no']}:created").exists()


def test_int_order_27_other_users_order_is_404(auth_client, sku, address, make_user):
    """[INT-ORDER-27][I04-T05] 他人订单与不存在的订单同为 404，不泄露单号存在性。"""
    mine = place_order(auth_client, sku, address, key="owner-1")

    other = make_user()
    other_client = APIClient()
    other_client.force_authenticate(user=other)

    theirs = other_client.get(detail_url(mine["order_no"]))
    assert theirs.status_code == 404
    assert theirs.data["error"]["code"] == "ORDER_NOT_FOUND"

    missing = other_client.get(detail_url("20260101000000ABCDEF"))
    assert missing.status_code == 404
    assert missing.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert theirs.data["error"] == missing.data["error"]


def test_int_order_28_snapshot_survives_product_and_address_edits(
    auth_client, sku, address, product
):
    """[INT-ORDER-28][I04-T05] 改商品标题/价格、改地址都不回溯历史订单。"""
    created = place_order(auth_client, sku, address, quantity=2, key="snapshot-1")

    product.title = "改名后的商品"
    product.save(update_fields=["title"])
    sku.price = Decimal("99.00")
    sku.save(update_fields=["price"])
    address.recipient = "改名后的收件人"
    address.detail = "改名后的详细地址"
    address.save(update_fields=["recipient", "detail"])

    body = auth_client.get(detail_url(created["order_no"])).data
    assert body["items"][0]["product_title"] == "列表商品"
    assert body["items"][0]["unit_price"] == "30.00"
    assert body["items"][0]["line_amount"] == "60.00"
    assert body["payable_amount"] == "60.00"
    assert body["address"]["recipient"] == "赵六"
    assert body["address"]["detail"] == "文三路 18 号"


def test_int_order_29_cancel_and_close_write_events_once(auth_client, sku, address):
    """[INT-ORDER-29][I04-T05] 取消/关闭各记一条事件，重复执行不追加。"""
    cancelled = place_order(auth_client, sku, address, key="evt-cancel")
    auth_client.post(cancel_url(cancelled["order_no"]), {"reason": "不想要了"}, format="json")
    # 重复取消
    again = auth_client.post(cancel_url(cancelled["order_no"]), {}, format="json")
    assert again.status_code == 200
    assert again.data["stock_released"] is False

    events = list(
        OrderEvent.objects.filter(order__order_no=cancelled["order_no"]).values_list(
            "event_type", flat=True
        )
    )
    assert events == ["created", "cancelled"]

    detail = auth_client.get(detail_url(cancelled["order_no"])).data
    cancelled_event = detail["events"][-1]
    assert cancelled_event["event_type"] == "cancelled"
    assert cancelled_event["from_status"] == "pending_payment"
    assert cancelled_event["to_status"] == "cancelled"
    assert cancelled_event["to_status_display"] == "已取消"
    assert cancelled_event["source"] == "user"

    # 超时关闭：系统任务记 system 来源
    expired = place_order(auth_client, sku, address, key="evt-close")
    Order.objects.filter(order_no=expired["order_no"]).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    assert close_expired_orders() == 1
    assert close_expired_orders() == 0

    closed_events = list(
        OrderEvent.objects.filter(order__order_no=expired["order_no"]).values_list(
            "event_type", "source"
        )
    )
    assert closed_events == [("created", "user"), ("closed", "system")]


def test_int_order_30_event_key_is_unique(auth_client, sku, address):
    """[INT-ORDER-30][I04-T05] 同一订单的同一类事件 event_key 唯一，重复写入被拒。"""
    created = place_order(auth_client, sku, address, key="uniq-1")
    order = Order.objects.get(order_no=created["order_no"])
    assert OrderEvent.objects.filter(order=order).count() == 1

    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderEvent.objects.create(
                order=order,
                event_key=f"{order.order_no}:created",
                event_type=OrderEvent.Type.CREATED,
                from_status="",
                to_status=order.status,
                source=OrderEvent.Source.USER,
            )
    # 被拒的那条没留痕
    assert OrderEvent.objects.filter(order=order).count() == 1


def test_int_order_31_event_rolls_back_with_order(auth_client, sku, address, monkeypatch):
    """[INT-ORDER-31][I04-T05] 下单中途异常时事件与订单一起回滚，不留孤立创建日志。"""
    from apps.orders import creation

    def boom(*args, **kwargs):
        raise RuntimeError("注入异常：模拟写订单项失败")

    monkeypatch.setattr(creation.OrderItem.objects, "bulk_create", boom)

    response = auth_client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 1}],
            "address_id": str(address.pk),
            "idempotency_key": "rollback-1",
        },
        format="json",
    )
    assert response.status_code == 500
    assert Order.objects.filter(user=address.user).count() == 0
    assert OrderEvent.objects.count() == 0


def test_int_order_32_anonymous_cannot_list_or_read(api_client, auth_client, sku, address):
    """[INT-ORDER-32][I04-T05] 列表与详情都需要登录。"""
    created = place_order(auth_client, sku, address, key="anon-1")

    assert api_client.get(LIST_URL).status_code == 401
    assert api_client.get(detail_url(created["order_no"])).status_code == 401


def test_int_order_33_service_cancel_writes_single_event(auth_client, sku, address, user):
    """[INT-ORDER-33][I04-T05] 直调服务层同样只写一条取消事件（接口层不是唯一入口）。"""
    created = place_order(auth_client, sku, address, key="svc-1")

    _, released = cancel_order(user, created["order_no"], reason="服务层直调")
    assert released is True

    _, released_again = cancel_order(user, created["order_no"])
    assert released_again is False

    assert (
        OrderEvent.objects.filter(
            order__order_no=created["order_no"], event_type=OrderEvent.Type.CANCELLED
        ).count()
        == 1
    )
