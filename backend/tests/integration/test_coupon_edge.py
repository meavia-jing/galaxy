"""I06 优惠券边界：非法入参、模板状态与券状态的拒绝路径。"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.coupons.models import Coupon
from tests.support.coupon_fixtures import (
    make_address,
    make_coupon,
    make_sku,
    make_template,
    make_user,
)

pytestmark = pytest.mark.django_db

QUOTE_URL = "/api/v1/checkout/quote/"
CLAIM_URL = "/api/v1/coupon-templates/{pk}/claim/"
MY_COUPONS_URL = "/api/v1/coupons/"


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def quote_body(sku, address, coupon_id=None):
    body = {
        "items": [{"sku_id": str(sku.pk), "quantity": 1}],
        "address_id": str(address.pk),
    }
    if coupon_id is not None:
        body["coupon_id"] = coupon_id
    return body


def test_int_coupon_26_non_numeric_coupon_id_is_404():
    """[INT-COUPON-26][I06-T01] 券 id 非数字：按不存在处理，不抛 500。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")

    response = client_for(user).post(
        QUOTE_URL, quote_body(sku, address, coupon_id="abc"), format="json"
    )

    assert response.status_code == 404
    assert response.data["error"]["code"] == "COUPON_NOT_FOUND"


def test_int_coupon_27_claim_unknown_template_is_404():
    """[INT-COUPON-27][I06-T01] 模板不存在/非数字 id 都是 404，不抛 500。"""
    client = client_for(make_user())
    # 非数字 id 在路由层就被挡下，不会进入视图。
    assert client.post(CLAIM_URL.format(pk="abc")).status_code == 404

    response = client.post(CLAIM_URL.format(pk=999999))
    assert response.status_code == 404
    assert response.data["error"]["code"] == "COUPON_TEMPLATE_NOT_FOUND"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"is_active": False}, "活动已停用"),
        ({"claim_start": timezone.now() + timedelta(days=1)}, "活动尚未开始"),
        ({"claim_end": timezone.now() - timedelta(days=1)}, "活动已结束"),
        ({"total_quantity": 0}, "优惠券已领完"),
    ],
)
def test_int_coupon_28_template_state_blocks_claim(overrides, reason):
    """[INT-COUPON-28][I06-T01] 未生效/已过期/已停用/已领完都不能领，并带具体原因。"""
    template = make_template(**overrides)
    response = client_for(make_user()).post(CLAIM_URL.format(pk=template.pk))

    assert response.status_code == 409
    assert response.data["error"]["code"] in {"COUPON_NOT_CLAIMABLE", "COUPON_SOLD_OUT"}
    assert response.data["error"]["fields"]["reason"] == reason


@pytest.mark.parametrize("subtotal", ["abc", "-1"])
def test_int_coupon_29_invalid_subtotal_is_400(subtotal):
    """[INT-COUPON-29][I06-T02] 我的券的 subtotal 只接受非负数字，脏输入不参与判定。"""
    response = client_for(make_user()).get(MY_COUPONS_URL, {"subtotal": subtotal})

    assert response.status_code == 400
    assert response.data["error"]["code"] == "INVALID_AMOUNT"


@pytest.mark.parametrize(
    ("status_value", "code"),
    [
        (Coupon.Status.USED, "COUPON_ALREADY_USED"),
        (Coupon.Status.LOCKED, "COUPON_LOCKED"),
    ],
)
def test_int_coupon_30_unavailable_coupon_cannot_be_quoted(status_value, code):
    """[INT-COUPON-30][I06-T02] 已用/已被占用的券在报价阶段就被拒绝。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user, status=status_value)

    response = client_for(user).post(
        QUOTE_URL, quote_body(sku, address, coupon.pk), format="json"
    )

    assert response.status_code == 409
    assert response.data["error"]["code"] == code


def test_int_coupon_31_expired_coupon_cannot_be_quoted():
    """[INT-COUPON-31][I06-T02] 过期券即使状态仍是 unused 也不可用。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    now = timezone.now()
    coupon = make_coupon(
        user,
        valid_from=now - timedelta(days=2),
        valid_until=now - timedelta(days=1),
    )

    response = client_for(user).post(
        QUOTE_URL, quote_body(sku, address, coupon.pk), format="json"
    )

    assert response.status_code == 409
    assert response.data["error"]["code"] == "COUPON_EXPIRED"


def test_int_coupon_32_threshold_error_carries_min_spend():
    """[INT-COUPON-32][I06-T02] 未达门槛：409 并回带门槛与小计，便于前端解释。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="30.00")
    coupon = make_coupon(user, template=make_template(min_spend=Decimal("50.00")))

    response = client_for(user).post(
        QUOTE_URL, quote_body(sku, address, coupon.pk), format="json"
    )

    assert response.status_code == 409
    error = response.data["error"]
    assert error["code"] == "COUPON_THRESHOLD_NOT_MET"
    assert error["fields"] == {"min_spend": "50.00", "subtotal": "30.00"}
