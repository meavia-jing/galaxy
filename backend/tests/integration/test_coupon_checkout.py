"""I06-T02 我的优惠券、报价适用性与金额计算。"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.coupons.models import Coupon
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

QUOTE_URL = "/api/v1/checkout/quote/"
ORDER_URL = "/api/v1/checkout/orders/"
PAY_URL = "/api/v1/orders/{order_no}/mock-payments/"


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def quote(client, sku, address, coupon=None, expected_total=None):
    body = {
        "items": [{"sku_id": str(sku.pk), "quantity": 1}],
        "address_id": str(address.pk),
    }
    if coupon is not None:
        body["coupon_id"] = str(coupon.pk)
    if expected_total is not None:
        body["expected_total"] = str(expected_total)
    return client.post(QUOTE_URL, body, format="json")


def create_order(client, sku, address, coupon=None, key="cp-order"):
    body = {
        "items": [{"sku_id": str(sku.pk), "quantity": 1}],
        "address_id": str(address.pk),
        "idempotency_key": key,
    }
    if coupon is not None:
        body["coupon_id"] = str(coupon.pk)
    return client.post(ORDER_URL, body, format="json")


def test_int_coupon_10_quote_applies_coupon_discount():
    """[INT-COUPON-10][I06-T02] 达门槛可用：报价扣减券面额，应付 = 小计 - 优惠。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user, template=make_template(discount_amount=Decimal("10.00"), min_spend=Decimal("50.00")))

    response = quote(client_for(user), sku, address, coupon)

    assert response.status_code == 200, response.data
    assert response.data["subtotal"] == "100.00"
    assert response.data["discount_amount"] == "10.00"
    assert response.data["payable_amount"] == "90.00"
    assert response.data["coupon"]["id"] == str(coupon.pk)
    assert response.data["coupon"]["usable"] is True
    assert response.data["coupon_options"][0]["discount_preview"] == "10.00"


def test_int_coupon_11_quote_rejects_below_threshold():
    """[INT-COUPON-11][I06-T02] 未达门槛不可用，并给出具体门槛与小计。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="30.00")
    coupon = make_coupon(user, template=make_template(min_spend=Decimal("50.00")))

    response = quote(client_for(user), sku, address, coupon)

    assert response.status_code == 409, response.data
    assert response.data["error"]["code"] == "COUPON_THRESHOLD_NOT_MET"
    assert response.data["error"]["fields"]["min_spend"] == "50.00"
    assert response.data["error"]["fields"]["subtotal"] == "30.00"

    options = client_for(user).get("/api/v1/coupons/?subtotal=30.00")
    assert options.status_code == 200, options.data
    row = options.data["items"][0]
    assert row["usable"] is False
    assert "未达到使用门槛" in row["unusable_reason"]


def test_int_coupon_12_discount_never_exceeds_subtotal():
    """[INT-COUPON-12][I06-T02] 券面额大于小计时，优惠封顶到小计，应付 0.00。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="20.00")
    coupon = make_coupon(user, template=make_template(discount_amount=Decimal("50.00"), min_spend=Decimal("0.00")))

    response = quote(client_for(user), sku, address, coupon)

    assert response.status_code == 200, response.data
    assert response.data["discount_amount"] == "20.00"
    assert response.data["payable_amount"] == "0.00"
    assert response.data["coupon"]["discount_preview"] == "20.00"


def test_int_coupon_13_other_users_coupon_not_usable():
    """[INT-COUPON-13][I06-T02] 非本人券不可用，且与不存在同 404。"""
    owner = make_user()
    stranger = make_user()
    address = make_address(stranger)
    sku = make_sku(price="100.00")
    coupon = make_coupon(owner)

    response = quote(client_for(stranger), sku, address, coupon)

    assert response.status_code == 404, response.data
    assert response.data["error"]["code"] == "COUPON_NOT_FOUND"


def test_int_coupon_14_create_order_snapshots_coupon_and_locks_it():
    """[INT-COUPON-14][I06-T02] 下单锁定一张券：金额、券快照与锁定状态一致。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user, template=make_template(discount_amount=Decimal("10.00"), min_spend=Decimal("50.00")))

    response = create_order(client_for(user), sku, address, coupon, key="cp-lock-1")

    assert response.status_code == 201, response.data
    assert response.data["subtotal"] == "100.00"
    assert response.data["discount_amount"] == "10.00"
    assert response.data["payable_amount"] == "90.00"
    assert response.data["coupon_no"] == coupon.coupon_no
    assert response.data["coupon_title"] == coupon.template.name
    order = Order.objects.get(order_no=response.data["order_no"])
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.LOCKED
    assert coupon.locked_order_id == order.pk
    sku.refresh_from_db()
    assert sku.stock_reserved == 1


def test_int_coupon_15_zero_yuan_order_can_still_be_paid():
    """[INT-COUPON-15][I06-T02] 零元订单金额 0.00，仍可模拟确认并核销券。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="30.00")
    coupon = make_coupon(user, template=make_template(discount_amount=Decimal("30.00"), min_spend=Decimal("0.00")))
    client = client_for(user)
    created = create_order(client, sku, address, coupon, key="cp-zero-1")
    assert created.status_code == 201, created.data
    assert created.data["payable_amount"] == "0.00"

    paid = client.post(
        PAY_URL.format(order_no=created.data["order_no"]),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="cp-zero-pay-1",
    )

    assert paid.status_code == 201, paid.data
    assert paid.data["order_status"] == "paid"
    attempt = PaymentAttempt.objects.get(order__order_no=created.data["order_no"])
    assert attempt.amount == Decimal("0.00")
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.USED


def test_int_coupon_16_my_coupons_reasons_for_each_status():
    """[INT-COUPON-16][I06-T02] 我的券按状态与有效期给出具体不可用原因。"""
    user = make_user()
    now = timezone.now()
    unused = make_coupon(user)
    used = make_coupon(user, status=Coupon.Status.USED)
    locked = make_coupon(user, status=Coupon.Status.LOCKED)
    expired = make_coupon(
        user, valid_from=now - timedelta(days=2), valid_until=now - timedelta(days=1)
    )

    response = client_for(user).get("/api/v1/coupons/?subtotal=100.00")

    assert response.status_code == 200, response.data
    rows = {row["id"]: row for row in response.data["items"]}
    assert rows[str(unused.pk)]["usable"] is True
    assert rows[str(used.pk)]["unusable_reason"] == "该券已使用"
    assert rows[str(locked.pk)]["unusable_reason"] == "该券已被待支付订单占用"
    assert rows[str(expired.pk)]["status"] == Coupon.Status.EXPIRED
    assert rows[str(expired.pk)]["unusable_reason"] == "该券已过期"


def test_int_coupon_17_expected_total_uses_coupon_amount():
    """[INT-COUPON-17][I06-T02] 409 PRICE_CHANGED 回带优惠后金额，而不是只回小计。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user, template=make_template(discount_amount=Decimal("10.00")))

    response = quote(client_for(user), sku, address, coupon, expected_total="100.00")

    assert response.status_code == 409, response.data
    assert response.data["error"]["code"] == "PRICE_CHANGED"
    assert response.data["error"]["fields"]["discount_amount"] == "10.00"
    assert response.data["error"]["fields"]["payable_amount"] == "90.00"
