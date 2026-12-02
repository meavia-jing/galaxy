"""I08-T01 评价提交与购买资格约束。

四条验收点对应关系：

* 只有本人 ``completed`` 订单项可评价 → ``INT-REVIEW-01/02/03/04``；
* 同订单项并发提交只有一条 → ``INT-REVIEW-05/12``（12 在并发文件）；
* 星级 1 至 5、正文最多 1000 字 → ``INT-REVIEW-06/07/09/11``；
* 未支付和他人订单项拒绝 → ``INT-REVIEW-02/03/04``；未登录 401 见 ``INT-REVIEW-08``。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderItem
from apps.reviews.models import Review

pytestmark = pytest.mark.django_db


def review_url(order_no: str, item_id: int) -> str:
    return f"/api/v1/orders/{order_no}/items/{item_id}/reviews/"


@pytest.fixture
def category(db):
    return Category.objects.create(name="评价分类", slug="test-cat-review")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="评价商品",
        slug="test-product-review",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="REVIEW-SKU-1", price=Decimal("30.00"), stock_total=20
    )


def make_order(user, sku, *, status=Order.Status.COMPLETED) -> tuple[Order, OrderItem]:
    """直接造「已完成订单 + 一行订单项」：本用例只验证评价资格，不重复支付链路。"""
    order = Order.objects.create(
        user=user,
        status=status,
        subtotal=Decimal("60.00"),
        payable_amount=Decimal("60.00"),
    )
    item = OrderItem.objects.create(
        order=order,
        sku=sku,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        attributes={"颜色": "黑"},
        unit_price=sku.price,
        quantity=2,
        line_amount=Decimal("60.00"),
    )
    return order, item


def test_owner_can_review_completed_item(auth_client, user, sku):
    """[INT-REVIEW-01][I08-T01] 本人已完成订单项可评价：201、待审、快照与状态正确。"""
    order, item = make_order(user, sku)

    response = auth_client.post(
        review_url(order.order_no, item.pk),
        {"rating": 5, "content": " 很好用，下次还买。 "},
        format="json",
    )

    assert response.status_code == 201, response.content
    body = response.data
    assert body["status"] == Review.Status.PENDING
    assert body["status_display"] == "待审核"
    assert body["rating"] == 5
    assert body["content"] == "很好用，下次还买。"
    assert body["order_no"] == order.order_no
    assert body["order_item_id"] == str(item.pk)
    assert body["product_id"] == str(sku.product_id)
    assert body["product_title"] == "评价商品"
    assert body["sku_code"] == "REVIEW-SKU-1"
    assert body["reject_reason"] == ""
    assert Review.objects.filter(order_item=item).count() == 1


@pytest.mark.parametrize(
    "status",
    [
        Order.Status.PENDING_PAYMENT,
        Order.Status.PAID,
        Order.Status.SHIPPED,
        Order.Status.CANCELLED,
        Order.Status.CLOSED,
    ],
)
def test_incomplete_order_is_rejected(auth_client, user, sku, status):
    """[INT-REVIEW-02][I08-T01] 未完成（含未支付、已取消、已关闭）订单项拒绝评价。"""
    order, item = make_order(user, sku, status=status)

    response = auth_client.post(
        review_url(order.order_no, item.pk), {"rating": 4}, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.data["error"]["code"] == "ORDER_NOT_COMPLETED"
    assert Review.objects.count() == 0


def test_other_users_order_is_not_found(auth_client, make_user, sku):
    """[INT-REVIEW-03][I08-T01] 他人订单与不存在订单同 404，不泄露单号是否存在。"""
    other = make_user()
    order, item = make_order(other, sku)

    response = auth_client.post(
        review_url(order.order_no, item.pk), {"rating": 5}, format="json"
    )
    missing = auth_client.post(
        review_url("20260101000000000000", item.pk), {"rating": 5}, format="json"
    )

    assert response.status_code == 404, response.content
    assert response.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert missing.status_code == 404
    assert missing.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert Review.objects.count() == 0


def test_item_must_belong_to_the_order(auth_client, user, sku):
    """[INT-REVIEW-04][I08-T01] 订单项不属于该订单（含不存在）返回 404 ORDER_ITEM_NOT_FOUND。"""
    order, _ = make_order(user, sku)
    _, other_item = make_order(user, sku)

    response = auth_client.post(
        review_url(order.order_no, other_item.pk), {"rating": 5}, format="json"
    )
    missing = auth_client.post(
        review_url(order.order_no, 999999), {"rating": 5}, format="json"
    )

    assert response.status_code == 404, response.content
    assert response.data["error"]["code"] == "ORDER_ITEM_NOT_FOUND"
    assert missing.status_code == 404
    assert missing.data["error"]["code"] == "ORDER_ITEM_NOT_FOUND"


def test_duplicate_submission_is_rejected(auth_client, user, sku):
    """[INT-REVIEW-05][I08-T01] 同订单项重复提交返回 409，库里仍只有一条。"""
    order, item = make_order(user, sku)
    url = review_url(order.order_no, item.pk)
    first = auth_client.post(url, {"rating": 5, "content": "第一次"}, format="json")
    second = auth_client.post(url, {"rating": 3, "content": "第二次"}, format="json")

    assert first.status_code == 201, first.content
    assert second.status_code == 409, second.content
    assert second.data["error"]["code"] == "REVIEW_ALREADY_EXISTS"
    review = Review.objects.get(order_item=item)
    assert review.rating == 5
    assert review.content == "第一次"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"rating": 0}, "rating"),
        ({"rating": 6}, "rating"),
        ({"rating": "abc"}, "rating"),
        ({"content": "没有星级"}, "rating"),
    ],
)
def test_rating_out_of_range_is_rejected(auth_client, user, sku, payload, field):
    """[INT-REVIEW-06][I08-T01] 星级必须是 1..5 的整数，越界/缺失为 400 且带字段错误。"""
    order, item = make_order(user, sku)

    response = auth_client.post(
        review_url(order.order_no, item.pk), payload, format="json"
    )

    assert response.status_code == 400, response.content
    assert field in response.data["error"]["fields"]
    assert Review.objects.count() == 0


def test_content_length_boundary(auth_client, user, sku):
    """[INT-REVIEW-07][I08-T01] 正文最多 1000 字：1000 字可提交，1001 字为 400。"""
    first_order, first_item = make_order(user, sku)
    second_order, second_item = make_order(user, sku)

    ok = auth_client.post(
        review_url(first_order.order_no, first_item.pk),
        {"rating": 5, "content": "字" * 1000},
        format="json",
    )
    too_long = auth_client.post(
        review_url(second_order.order_no, second_item.pk),
        {"rating": 5, "content": "字" * 1001},
        format="json",
    )

    assert ok.status_code == 201, ok.content
    assert len(ok.data["content"]) == 1000
    assert too_long.status_code == 400, too_long.content
    assert "content" in too_long.data["error"]["fields"]
    assert Review.objects.count() == 1


def test_anonymous_is_rejected(api_client, user, sku):
    """[INT-REVIEW-08][I08-T01] 未登录提交评价返回 401。"""
    order, item = make_order(user, sku)

    response = api_client.post(
        review_url(order.order_no, item.pk), {"rating": 5}, format="json"
    )

    assert response.status_code == 401, response.content
    assert Review.objects.count() == 0


def test_content_is_plain_text(auth_client, user, sku):
    """[INT-REVIEW-09][I08-T01] 恶意脚本按纯文本保存：标签原样保留、控制字符被清除。"""
    order, item = make_order(user, sku)
    # 用 BEL（\x07）而不是 NUL：NUL 会被 DRF 的 ProhibitNullCharactersValidator 直接拦成 400，
    # 这里要验证的是「服务层清掉控制字符、HTML 标签原样保留」。
    payload = "  <script>alert('x')</script>\x07\n第二行  "

    response = auth_client.post(
        review_url(order.order_no, item.pk),
        {"rating": 2, "content": payload},
        format="json",
    )

    assert response.status_code == 201, response.content
    stored = Review.objects.get(order_item=item).content
    assert stored == "<script>alert('x')</script>\n第二行"
    assert "\x07" not in stored
    assert response.data["content"] == stored


def test_rejected_review_cannot_be_resubmitted(auth_client, user, sku):
    """[INT-REVIEW-10][I08-T01] 已拒绝的评价仍占住订单项，不可重提或修改（本轮口径）。"""
    order, item = make_order(user, sku)
    Review.objects.create(
        order_item=item,
        order=order,
        user=user,
        product=sku.product,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        rating=1,
        content="不符合规范",
        status=Review.Status.REJECTED,
        reject_reason="包含广告",
    )

    response = auth_client.post(
        review_url(order.order_no, item.pk), {"rating": 5, "content": "改一下"}, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.data["error"]["code"] == "REVIEW_ALREADY_EXISTS"
    assert Review.objects.filter(order_item=item).count() == 1


def test_blank_content_is_allowed(auth_client, user, sku):
    """[INT-REVIEW-11][I08-T01] 正文允许为空（只打星级），不产生 400。"""
    order, item = make_order(user, sku)

    response = auth_client.post(
        review_url(order.order_no, item.pk), {"rating": 5}, format="json"
    )

    assert response.status_code == 201, response.content
    assert response.data["content"] == ""
