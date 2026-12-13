"""[I12-T04] 全接口权限矩阵与越权回归。

覆盖六种身份：匿名、普通用户 A、普通用户 B、运营、客服、管理员。
结构性覆盖全部 /api/v1/ 路由；资源级覆盖地址、购物车、订单、支付流水、
通知、优惠券、评价与客服会话，重点验证横向越权与角色边界。
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.cart.models import CartItem
from apps.coupons.models import Coupon, CouponTemplate
from apps.notifications.models import Notification
from apps.orders.models import Order
from apps.payments.models import PaymentAttempt
from tests.api_matrix import (
    PUBLIC_API_URL_NAMES,
    concrete_route,
    iter_api_patterns,
)
from tests.integration.review_factories import make_completed_order, make_product, make_sku
from tests.integration.support_factories import make_conversation, make_order

pytestmark = pytest.mark.django_db


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def matrix(make_user):
    owner = make_user()
    stranger = make_user()

    product = make_product(slug=unique("matrix-product"))
    sku = make_sku(product, code=unique("MATRIX-SKU"))
    address = Address.objects.create(
        user=owner,
        recipient="矩阵用户",
        phone="13800138000",
        province="浙江省",
        city="杭州市",
        district="西湖区",
        detail="矩阵路 1 号",
    )
    cart = CartItem.objects.create(user=owner, sku=sku, quantity=1)

    order, item = make_completed_order(owner, sku, status=Order.Status.COMPLETED)
    pending_order = make_order(owner, status=Order.Status.PENDING_PAYMENT)
    paid_order = make_order(owner, status=Order.Status.PAID)

    payment = PaymentAttempt.objects.create(
        order=order,
        result=PaymentAttempt.Result.SUCCESS,
        amount=order.payable_amount,
        unique_success_order=order,
    )
    notification = Notification.objects.create(
        user=owner,
        event_key=unique("matrix-event"),
        category=Notification.Category.ORDER,
        title="矩阵通知",
        body="矩阵测试通知",
    )
    template = CouponTemplate.objects.create(
        name="矩阵优惠券",
        discount_amount=Decimal("10.00"),
        total_quantity=10,
        valid_days=7,
    )
    coupon = Coupon.objects.create(
        user=owner,
        template=template,
        valid_until=timezone.now() + timedelta(days=7),
    )
    conversation = make_conversation(owner)

    return SimpleNamespace(
        owner=owner,
        stranger=stranger,
        product=product,
        sku=sku,
        address=address,
        cart=cart,
        order=order,
        item=item,
        pending_order=pending_order,
        paid_order=paid_order,
        payment=payment,
        notification=notification,
        coupon=coupon,
        conversation=conversation,
    )


def test_all_private_routes_reject_anonymous(client):
    """匿名访问必须 401；用 POST 统一触发权限检查，避免 405 掩盖。"""
    checked = 0
    for route, pattern in iter_api_patterns():
        if pattern.name in PUBLIC_API_URL_NAMES:
            continue
        url = "/api/v1/" + concrete_route(route)
        response = client.post(url, {}, format="json")
        assert response.status_code == 401, (
            f"{pattern.name} {url} 期望 401，实际 {response.status_code}"
        )
        checked += 1
    assert checked >= 30, f"只检查到 {checked} 条私有路由，路由枚举可能不完整"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("/api/v1/categories/", 200),
        ("/api/v1/products/", 200),
        ("/api/v1/products/0/", 404),
        ("/api/v1/banners/", 200),
        ("/api/v1/pages/missing/", 404),
        ("/api/v1/products/0/reviews/", 404),
        ("/api/v1/products/0/review-summary/", 404),
        ("/api/v1/coupon-templates/", 200),
        ("/api/v1/auth/csrf/", 200),
        ("/health/live/", 200),
        ("/health/ready/", 200),
    ],
)
def test_public_endpoints_remain_reachable(client, url, expected):
    """公开端点不能被默认权限误伤。"""
    assert client.get(url).status_code == expected


def test_lists_are_scoped_to_caller(matrix):
    stranger = client_for(matrix.stranger)

    assert stranger.get("/api/v1/addresses/").data == []
    assert stranger.get("/api/v1/cart-items/").data == []
    assert stranger.get("/api/v1/orders/").data["items"] == []
    assert stranger.get("/api/v1/payments/").data["items"] == []
    assert stranger.get("/api/v1/notifications/").data["items"] == []
    assert stranger.get("/api/v1/coupons/").data["items"] == []
    assert stranger.get("/api/v1/conversations/").data["items"] == []


def test_other_user_cannot_touch_address_or_cart(matrix):
    stranger = client_for(matrix.stranger)

    assert stranger.get(f"/api/v1/addresses/{matrix.address.pk}/").status_code == 404
    assert (
        stranger.patch(
            f"/api/v1/addresses/{matrix.address.pk}/",
            {"recipient": "越权修改"},
            format="json",
        ).status_code
        == 404
    )
    assert stranger.delete(f"/api/v1/addresses/{matrix.address.pk}/").status_code == 404

    assert (
        stranger.patch(
            f"/api/v1/cart-items/{matrix.cart.pk}/",
            {"quantity": 2},
            format="json",
        ).status_code
        == 404
    )
    assert stranger.delete(f"/api/v1/cart-items/{matrix.cart.pk}/").status_code == 404


def test_other_user_cannot_read_or_act_on_order(matrix):
    stranger = client_for(matrix.stranger)

    detail = stranger.get(f"/api/v1/orders/{matrix.order.order_no}/")
    missing = stranger.get("/api/v1/orders/DOES-NOT-EXIST/")
    assert detail.status_code == missing.status_code == 404
    assert detail.data["error"]["code"] == missing.data["error"]["code"]

    assert (
        stranger.post(
            f"/api/v1/orders/{matrix.order.order_no}/cancel/", {}, format="json"
        ).status_code
        == 404
    )
    assert (
        stranger.post(
            f"/api/v1/orders/{matrix.order.order_no}/confirm-receipt/"
        ).status_code
        == 404
    )

    # 交易流水同样只查本人；他人的单号与不存在单号一样 404。
    other_records = stranger.get(
        "/api/v1/payments/", {"order_no": matrix.order.order_no}
    )
    missing_records = stranger.get(
        "/api/v1/payments/", {"order_no": "DOES-NOT-EXIST"}
    )
    assert other_records.status_code == missing_records.status_code == 404
    assert (
        other_records.data["error"]["code"] == missing_records.data["error"]["code"]
    )


def test_other_user_cannot_read_notification_or_review(matrix):
    stranger = client_for(matrix.stranger)

    other_notification = stranger.post(
        f"/api/v1/notifications/{matrix.notification.pk}/read/"
    )
    missing_notification = stranger.post(
        "/api/v1/notifications/99999999/read/"
    )
    assert other_notification.status_code == missing_notification.status_code == 404
    assert (
        other_notification.data["error"]["code"]
        == missing_notification.data["error"]["code"]
    )

    review = stranger.post(
        f"/api/v1/orders/{matrix.order.order_no}/items/{matrix.item.pk}/reviews/",
        {"rating": 5, "content": "越权评价"},
        format="json",
    )
    assert review.status_code == 404
    assert review.data["error"]["code"] == "ORDER_NOT_FOUND"


def test_other_user_cannot_access_conversation(matrix):
    stranger = client_for(matrix.stranger)
    conversation = matrix.conversation

    assert (
        stranger.get(f"/api/v1/conversations/{conversation.pk}/").status_code == 404
    )
    assert (
        stranger.get(
            f"/api/v1/conversations/{conversation.pk}/messages/"
        ).status_code
        == 404
    )
    assert (
        stranger.post(
            f"/api/v1/conversations/{conversation.pk}/messages/",
            {"client_message_id": "matrix-msg", "body": "越权消息"},
            format="json",
        ).status_code
        == 404
    )
    assert (
        stranger.post(f"/api/v1/conversations/{conversation.pk}/close/").status_code
        == 404
    )


def test_operator_only_ship(matrix, make_user):
    operator = client_for(make_user(role="operator"))
    normal = client_for(matrix.stranger)
    url = f"/api/v1/orders/{matrix.paid_order.order_no}/ship/"

    assert normal.post(url, {}, format="json").status_code == 403
    response = operator.post(url, {}, format="json")
    assert response.status_code == 200


def test_support_queue_and_claim_role_boundary(matrix, make_user):
    agent = client_for(make_user(role="agent"))
    admin = client_for(make_user(role="admin"))
    normal = client_for(matrix.stranger)

    assert agent.get("/api/v1/support/conversations/").status_code == 200
    assert normal.get("/api/v1/support/conversations/").status_code == 403
    assert admin.get("/api/v1/support/conversations/").status_code == 403

    claim_url = (
        f"/api/v1/support/conversations/{matrix.conversation.pk}/claim/"
    )
    assert normal.post(claim_url).status_code == 403
    assert admin.post(claim_url).status_code == 403
    assert agent.post(claim_url).status_code == 200


def test_admin_conversation_is_read_only(matrix, make_user):
    admin = client_for(make_user(role="admin"))
    conversation = matrix.conversation

    assert admin.get(f"/api/v1/conversations/{conversation.pk}/").status_code == 200
    assert (
        admin.post(
            f"/api/v1/conversations/{conversation.pk}/messages/",
            {"client_message_id": "admin-msg", "body": "管理员不应发送"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        admin.post(
            f"/api/v1/conversations/{conversation.pk}/read/",
            {"message_id": "1"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        admin.post(f"/api/v1/conversations/{conversation.pk}/close/").status_code
        == 403
    )
