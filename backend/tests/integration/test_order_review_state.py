"""I08-T03 订单详情里的评价状态与入口资格。

订单详情不只要能读评价，还要告诉前端「这条订单项现在能不能提交」。
判定全在服务端（`reviews.presenters`），前端只消费 `can_review`：

* 本人 + 已完成 + 尚未评价 → `can_review=true`、`review=null`；
* 已有评价（待审 / 通过 / 拒绝）→ `can_review=false`，并回显状态与拒绝理由；
* 未支付 / 已取消 / 已关闭 → `can_review=false`；
* 详情接口一次取回评价，订单项再多也不产生 N+1。
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.orders.models import Order
from apps.reviews.models import Review
from apps.reviews.presenters import can_review_item, item_review_payload
from apps.reviews.services import ACTION_APPROVE, moderate_review

from .review_factories import (
    make_completed_order,
    make_product,
    make_review_for_item,
    make_sku,
)

pytestmark = pytest.mark.django_db


def detail_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/"


@pytest.fixture
def sku(db):
    return make_sku(make_product(slug="order-review-product"))


@pytest.fixture
def completed(user, sku):
    return make_completed_order(user, sku)


def items_of(response) -> list[dict]:
    return response.json()["data"]["items"]


def test_completed_item_exposes_review_entry(auth_client, completed, sku):
    """[INT-REVIEW-30][I08-T03] 已完成且未评价：review=null、can_review=true。"""
    order, item = completed

    body = items_of(auth_client.get(detail_url(order.order_no)))

    assert len(body) == 1
    assert body[0]["id"] == item.pk
    assert body[0]["review"] is None
    assert body[0]["can_review"] is True


@pytest.mark.parametrize(
    ("status", "status_display"),
    [
        (Review.Status.PENDING, "待审核"),
        (Review.Status.APPROVED, "已通过"),
        (Review.Status.REJECTED, "已拒绝"),
    ],
)
def test_existing_review_hides_entry_and_shows_status(
    auth_client, user, sku, completed, status, status_display
):
    """[INT-REVIEW-31][I08-T03] 已评价（三种状态）：can_review=false，回显状态与理由。"""
    order, item = completed
    make_review_for_item(
        user,
        item,
        status=status,
        rating=4,
        content="已经评过",
        reject_reason="含广告" if status == Review.Status.REJECTED else "",
    )

    body = items_of(auth_client.get(detail_url(order.order_no)))

    review = body[0]["review"]
    assert body[0]["can_review"] is False
    assert review["status"] == status
    assert review["status_display"] == status_display
    assert review["rating"] == 4
    assert review["content"] == "已经评过"
    assert review["reject_reason"] == ("含广告" if status == Review.Status.REJECTED else "")
    assert review["reviewed_at"] is None  # 造的数据未经审核


def test_reviewed_status_follows_moderation(auth_client, user, sku, completed, make_user):
    """[INT-REVIEW-31][I08-T03] 审核通过后详情随即回显「已通过」与审核时间。"""
    from django.contrib.auth import get_user_model

    order, item = completed
    review = make_review_for_item(user, item, rating=5, content="审核前")
    operator = make_user(role=get_user_model().Role.OPERATOR)
    moderate_review(review, moderator=operator, action=ACTION_APPROVE)

    body = items_of(auth_client.get(detail_url(order.order_no)))

    assert body[0]["review"]["status"] == Review.Status.APPROVED
    assert body[0]["review"]["status_display"] == "已通过"
    assert body[0]["review"]["reviewed_at"] is not None
    assert body[0]["can_review"] is False


@pytest.mark.parametrize(
    "status",
    [Order.Status.PENDING_PAYMENT, Order.Status.PAID, Order.Status.CANCELLED, Order.Status.CLOSED],
)
def test_unfinished_order_has_no_review_entry(auth_client, user, sku, status):
    """[INT-REVIEW-32][I08-T03] 非 completed 订单一律 can_review=false，前端不出现入口。"""
    order, _item = make_completed_order(user, sku, status=status)

    body = items_of(auth_client.get(detail_url(order.order_no)))

    assert body[0]["can_review"] is False
    assert body[0]["review"] is None


def test_detail_query_count_does_not_grow_with_items(auth_client, user, sku):
    """[INT-REVIEW-33][I08-T03] 详情一次取回评价：3 条订单项与 1 条订单项查询次数相同。"""
    order, _item = make_completed_order(user, sku)

    with CaptureQueriesContext(connection) as single:
        assert auth_client.get(detail_url(order.order_no)).status_code == 200

    # 再给同一订单追加两条订单项（各带一条评价），查询次数不应变化。
    from apps.orders.models import OrderItem

    extra_items = [
        OrderItem.objects.create(
            order=order,
            sku=sku,
            product_title=sku.product.title,
            sku_code=sku.sku_code,
            unit_price=Decimal("30.00"),
            quantity=1,
            line_amount=Decimal("30.00"),
        )
        for _ in range(2)
    ]
    for offset, item in enumerate(extra_items, start=1):
        Review.objects.create(
            order_item=item,
            order=order,
            user=user,
            product=sku.product,
            product_title=sku.product.title,
            sku_code=sku.sku_code,
            rating=5,
            content=f"第 {offset} 条",
        )

    with CaptureQueriesContext(connection) as many:
        response = auth_client.get(detail_url(order.order_no))

    assert response.status_code == 200
    assert len(items_of(response)) == 3
    assert len(many.captured_queries) == len(single.captured_queries)


def test_presenters_only_allow_owner(user, sku, completed, make_user):
    """[INT-REVIEW-33][I08-T03] 口径函数本身也只认本人：他人看到 can_review=false。"""
    order, item = completed
    stranger = make_user()

    assert can_review_item(item, order, user) is True
    assert can_review_item(item, order, stranger) is False
    assert can_review_item(item, None, user) is False
    assert can_review_item(item, order, None) is False
    assert item_review_payload(item) is None
