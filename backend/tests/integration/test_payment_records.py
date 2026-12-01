"""I05-T04 交易记录查询：只查本人、可按订单筛选、金额与状态与数据库一致。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order
from apps.payments.models import PaymentAttempt

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"
RECORD_URL = "/api/v1/payments/"


def pay_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/mock-payments/"


def new_key() -> str:
    return f"pay-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def category(db):
    return Category.objects.create(name="交易记录分类", slug="test-cat-records")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="交易记录商品",
        slug="test-product-records",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="REC-SKU-1", price=Decimal("19.90"), stock_total=20
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="钱七",
        phone="13800138007",
        province="江苏省",
        city="南京市",
        district="鼓楼区",
        detail="中山路 1 号",
        is_default=True,
    )


def _make_order(client, sku, address, *, quantity: int = 2) -> str:
    response = client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": quantity}],
            "address_id": str(address.pk),
            "idempotency_key": f"order-{uuid.uuid4().hex[:10]}",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.data["order_no"]


def _pay(client, order_no: str, result: str = "success", **extra):
    return client.post(
        pay_url(order_no),
        {"result": result, **extra},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key(),
    )


def test_order_records_only_own_attempts_and_amounts_match_db(auth_client, sku, address):
    """[INT-PAY-18][I05-T04] 按订单查流水：只含本人流水，金额与状态和数据库一致。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    assert _pay(auth_client, order_no, "failed").status_code == 201
    assert _pay(auth_client, order_no, "success").status_code == 201

    response = auth_client.get(RECORD_URL, {"order_no": order_no})

    assert response.status_code == 200, response.content
    body = response.data
    assert body["total"] == 2
    # 倒序：成功流水在前，失败流水在后。
    assert [row["result"] for row in body["items"]] == ["success", "failed"]
    order = Order.objects.get(order_no=order_no)
    assert order.status == Order.Status.PAID
    assert order.payable_amount == Decimal("39.80")
    for row in body["items"]:
        assert row["order_no"] == order_no
        assert row["is_mock"] is True
        assert row["amount"] == "39.80"
        assert row["amount"] == str(order.payable_amount)
        attempt = PaymentAttempt.objects.get(attempt_no=row["attempt_no"])
        assert attempt.order_id == order.pk
        assert attempt.amount == order.payable_amount
        # 订单当前状态随流水一起回带，页面不需要再拼一次状态机。
        assert row["order_status"] == Order.Status.PAID
    assert PaymentAttempt.objects.filter(order__order_no=order_no).count() == 2


def test_other_users_order_records_are_not_found(auth_client, make_user, sku, address):
    """[INT-PAY-19][I05-T04] 他人订单与不存在订单的流水查询同样 404，且错误体一致。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    assert _pay(auth_client, order_no, "success").status_code == 201

    stranger = APIClient()
    stranger.force_authenticate(user=make_user())
    other = stranger.get(RECORD_URL, {"order_no": order_no})
    missing = stranger.get(RECORD_URL, {"order_no": "20261201000000ZZZZZZ"})

    assert other.status_code == 404
    assert missing.status_code == 404
    assert other.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert other.data["error"] == missing.data["error"]
    # 本人的查询不受影响。
    assert auth_client.get(RECORD_URL, {"order_no": order_no}).data["total"] == 1


def test_list_excludes_other_users_attempts(auth_client, make_user, sku, address):
    """[INT-PAY-20][I05-T04] 交易列表只返回本人流水：他人流水不进列表，越权参数被忽略。"""
    mine = _make_order(auth_client, sku, address, quantity=1)
    assert _pay(auth_client, mine, "success").status_code == 201

    stranger = APIClient()
    stranger_user = make_user()
    stranger.force_authenticate(user=stranger_user)
    theirs_address = Address.objects.create(
        user=stranger_user,
        recipient="外人",
        phone="13800138008",
        province="江苏省",
        city="南京市",
        district="鼓楼区",
        detail="中山路 2 号",
        is_default=True,
    )
    theirs = _make_order(stranger, sku, theirs_address, quantity=1)
    assert _pay(stranger, theirs, "failed").status_code == 201

    mine_body = auth_client.get(RECORD_URL).data
    assert mine_body["total"] == 1
    assert [row["order_no"] for row in mine_body["items"]] == [mine]

    # 试图通过 user_id 参数看别人的流水：参数不被采用，仍只有本人一条。
    sneaky = auth_client.get(RECORD_URL, {"user_id": str(stranger_user.pk)})
    assert sneaky.status_code == 200
    assert sneaky.data["total"] == 1
    assert [row["order_no"] for row in sneaky.data["items"]] == [mine]

    theirs_body = stranger.get(RECORD_URL).data
    assert theirs_body["total"] == 1
    assert [row["order_no"] for row in theirs_body["items"]] == [theirs]


def test_list_is_paginated_and_scoped(auth_client, sku, address):
    """[INT-PAY-21][I05-T04] 交易列表分页字段齐备，失败/中止流水也计入本人记录。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    assert _pay(auth_client, order_no, "failed").status_code == 201
    assert _pay(auth_client, order_no, "cancelled").status_code == 201

    response = auth_client.get(RECORD_URL, {"page_size": 1})

    assert response.status_code == 200, response.content
    body = response.data
    assert body["page"] == 1
    assert body["page_size"] == 1
    assert body["total"] == 2
    assert len(body["items"]) == 1
    assert Order.objects.get(order_no=order_no).status == Order.Status.PENDING_PAYMENT
