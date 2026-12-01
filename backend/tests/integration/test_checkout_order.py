"""I04-T03 创建订单：库存占用、快照、幂等、409、全链路回滚。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from apps.accounts.models import Address
from apps.cart.models import CartItem
from apps.catalog.models import Category, Product, SKU
from apps.orders.creation import create_order
from apps.orders.models import Order, OrderItem
from common.exceptions import BusinessError

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"


@pytest.fixture
def category(db):
    return Category.objects.create(name="下单分类", slug="test-cat-order")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="下单商品",
        slug="test-product-order",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="ORDER-SKU-1", price=Decimal("99.00"), stock_total=10
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="李四",
        phone="13800138001",
        province="浙江省",
        city="杭州市",
        district="西湖区",
        detail="文三路 2 号",
        is_default=True,
    )


def _reserved(sku) -> int:
    sku.refresh_from_db()
    return sku.stock_reserved


def test_create_order_from_cart_reserves_stock_and_clears_selected(auth_client, user, sku, address):
    """[INT-ORDER-01][I04-T03] 从购物车下单：占用库存、写快照、只清已勾选的行。"""
    CartItem.objects.create(user=user, sku=sku, quantity=2, selected=True)
    other = SKU.objects.create(
        product=sku.product, sku_code="ORDER-SKU-2", price=Decimal("10.00"), stock_total=5
    )
    CartItem.objects.create(user=user, sku=other, quantity=1, selected=False)

    response = auth_client.post(
        ORDER_URL, {"address_id": str(address.pk), "idempotency_key": "cart-01"}, format="json"
    )

    assert response.status_code == 201, response.content
    body = response.data
    assert body["status"] == "pending_payment"
    assert body["subtotal"] == "198.00"
    assert body["payable_amount"] == "198.00"
    assert body["replayed"] is False
    assert body["address"]["recipient"] == "李四"
    assert [line["product_title"] for line in body["items"]] == ["下单商品"]
    assert _reserved(sku) == 2
    assert _reserved(other) == 0
    # 未勾选的那行必须留在购物车里
    assert list(CartItem.objects.filter(user=user).values_list("sku_id", flat=True)) == [other.pk]
    # 订单项是快照：后续改价不影响已成交金额
    sku.price = Decimal("1.00")
    sku.save(update_fields=["price"])
    assert OrderItem.objects.get(order_id=body["id"]).unit_price == Decimal("99.00")


def test_create_order_ignores_client_price(auth_client, sku, address):
    """[INT-ORDER-02][I04-T03] 客户端提交的 unit_price/line_amount 不参与计算。"""
    response = auth_client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 3, "unit_price": "0.01", "line_amount": "0.03"}],
            "address_id": str(address.pk),
            "idempotency_key": "tamper-01",
        },
        format="json",
    )

    assert response.status_code == 201, response.content
    assert response.data["subtotal"] == "297.00"
    assert response.data["items"][0]["unit_price"] == "99.00"
    assert _reserved(sku) == 3


def test_expected_total_mismatch_rolls_everything_back(auth_client, user, sku, address):
    """[INT-ORDER-03][I04-T03] 预期金额不符返回 409 PRICE_CHANGED，且不留任何副作用。"""
    CartItem.objects.create(user=user, sku=sku, quantity=1, selected=True)

    response = auth_client.post(
        ORDER_URL,
        {"address_id": str(address.pk), "expected_total": "1.00", "idempotency_key": "price-01"},
        format="json",
    )

    assert response.status_code == 409, response.content
    error = response.data["error"]
    assert error["code"] == "PRICE_CHANGED"
    assert error["fields"]["payable_amount"] == "99.00"
    assert Order.objects.count() == 0
    assert _reserved(sku) == 0
    assert CartItem.objects.filter(user=user).count() == 1


def test_same_key_same_params_replays_the_same_order(auth_client, sku, address):
    """[INT-ORDER-04][I04-T03] 同幂等键同参数：第二次返回原订单且不重复占用库存。"""
    payload = {
        "items": [{"sku_id": str(sku.pk), "quantity": 2}],
        "address_id": str(address.pk),
        "idempotency_key": "same-01",
    }

    first = auth_client.post(ORDER_URL, payload, format="json")
    second = auth_client.post(ORDER_URL, payload, format="json")

    assert first.status_code == 201, first.content
    assert second.status_code == 200, second.content
    assert second.data["id"] == first.data["id"]
    assert second.data["order_no"] == first.data["order_no"]
    assert second.data["replayed"] is True
    assert Order.objects.count() == 1
    assert _reserved(sku) == 2


def test_same_key_different_params_conflicts(auth_client, sku, address):
    """[INT-ORDER-05][I04-T03] 同幂等键异参数返回 409 IDEMPOTENCY_CONFLICT，不覆盖原订单。"""
    first = auth_client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 1}],
            "address_id": str(address.pk),
            "idempotency_key": "diff-01",
        },
        format="json",
    )
    second = auth_client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 5}],
            "address_id": str(address.pk),
            "idempotency_key": "diff-01",
        },
        format="json",
    )

    assert first.status_code == 201, first.content
    assert second.status_code == 409, second.content
    assert second.data["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert Order.objects.count() == 1
    assert OrderItem.objects.get().quantity == 1
    assert _reserved(sku) == 1


def test_insufficient_stock_fails_without_side_effects(auth_client, user, sku, address):
    """[INT-ORDER-06][I04-T03] 库存不足返回 400 SKU_UNAVAILABLE，订单/库存/购物车均不变。"""
    CartItem.objects.create(user=user, sku=sku, quantity=9, selected=True)

    response = auth_client.post(
        ORDER_URL,
        {"items": [{"sku_id": str(sku.pk), "quantity": 11}], "address_id": str(address.pk)},
        format="json",
    )

    assert response.status_code == 400, response.content
    assert response.data["error"]["code"] == "SKU_UNAVAILABLE"
    assert Order.objects.count() == 0
    assert _reserved(sku) == 0
    assert CartItem.objects.filter(user=user).count() == 1


def test_address_must_exist_and_belong_to_user(auth_client, make_user, sku, address):
    """[INT-ORDER-07][I04-T03] 缺地址 400 ADDRESS_REQUIRED；他人地址 404 且不泄露存在性。"""
    missing = auth_client.post(
        ORDER_URL, {"items": [{"sku_id": str(sku.pk), "quantity": 1}]}, format="json"
    )
    assert missing.status_code == 400, missing.content
    assert missing.data["error"]["code"] == "ADDRESS_REQUIRED"

    stranger = Address.objects.create(
        user=make_user(),
        recipient="外人",
        phone="13900139001",
        province="江苏省",
        city="南京市",
        district="玄武区",
        detail="中山路 3 号",
    )
    foreign = auth_client.post(
        ORDER_URL,
        {"items": [{"sku_id": str(sku.pk), "quantity": 1}], "address_id": str(stranger.pk)},
        format="json",
    )
    assert foreign.status_code == 404, foreign.content
    assert foreign.data["error"]["code"] == "ADDRESS_NOT_FOUND"
    assert Order.objects.count() == 0


def test_requires_login_and_valid_cart(api_client, auth_client, user, address):
    """[INT-ORDER-08][I04-T03] 未登录 401；购物车为空且未传 items 返回 400 EMPTY_CHECKOUT。"""
    anonymous = api_client.post(ORDER_URL, {}, format="json")
    assert anonymous.status_code == 401, anonymous.content

    empty = auth_client.post(ORDER_URL, {"address_id": str(address.pk)}, format="json")
    assert empty.status_code == 400, empty.content
    assert empty.data["error"]["code"] == "EMPTY_CHECKOUT"


def test_failure_midway_rolls_back_order_stock_and_cart(monkeypatch, user, sku, address):
    """[INT-ORDER-09][I04-T03] 订单项写入失败时，订单行、库存占用与购物车全部回滚。"""
    from apps.orders import creation as creation_module

    CartItem.objects.create(user=user, sku=sku, quantity=2, selected=True)

    def boom(*args, **kwargs):
        raise RuntimeError("模拟写订单项失败")

    monkeypatch.setattr(creation_module.OrderItem.objects, "bulk_create", boom)

    with pytest.raises(RuntimeError):
        create_order(user, address_id=str(address.pk), idempotency_key="rollback-01")

    assert Order.objects.count() == 0
    assert _reserved(sku) == 0
    assert CartItem.objects.filter(user=user).count() == 1


def test_business_error_propagates_from_service(user, sku, address):
    """[INT-ORDER-10][I04-T03] 服务层直接调用也返回同一套错误码，便于前端复用。"""
    with pytest.raises(BusinessError) as excinfo:
        create_order(user, items=[{"sku_id": "999999", "quantity": 1}], address_id=str(address.pk))

    assert excinfo.value.detail["error"]["code"] == "SKU_NOT_FOUND"
