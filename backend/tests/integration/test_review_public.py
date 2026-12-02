"""I08-T02 公开评价列表与汇总：只有已通过的评价对外可见。

对应用户验收点：

* 待审与拒绝内容不公开 → ``INT-REVIEW-13``（列表）/ ``14``（汇总不计入）；
* 平均分及评价数只统计通过项 → ``INT-REVIEW-14/15``；
* 恶意脚本按文本显示 → ``INT-REVIEW-23``（后端原样返回，前端文本插值在 T03 断言）。

公开端点必须能匿名访问；商品不存在或已下架时与商品详情同样 404，不泄露评价存在性。
"""
from __future__ import annotations

import json

import pytest

from apps.catalog.models import Product
from apps.reviews.models import Review

from .review_factories import make_product, make_review, make_sku

pytestmark = pytest.mark.django_db


@pytest.fixture
def sku(db):
    return make_sku(make_product())


def list_url(product_id: int) -> str:
    return f"/api/v1/products/{product_id}/reviews/"


def summary_url(product_id: int) -> str:
    return f"/api/v1/products/{product_id}/review-summary/"


def unwrap(response) -> dict:
    """成功响应统一包在 ``{"data": ..., "request_id": ...}`` 里。"""
    return response.json()["data"]


def test_only_approved_reviews_are_public(api_client, user, sku):
    """[INT-REVIEW-13][I08-T02] 列表只含已通过：待审与已拒绝都不出现。"""
    approved = make_review(user, sku, content="很好用", status=Review.Status.APPROVED)
    make_review(user, sku, content="待审内容", status=Review.Status.PENDING)
    make_review(
        user,
        sku,
        content="拒绝内容",
        status=Review.Status.REJECTED,
        reject_reason="含广告",
    )

    response = api_client.get(list_url(sku.product_id))

    assert response.status_code == 200
    body = unwrap(response)
    assert body["total"] == 1
    assert [row["id"] for row in body["items"]] == [str(approved.pk)]
    assert [row["content"] for row in body["items"]] == ["很好用"]


def test_summary_counts_only_approved(api_client, user, sku):
    """[INT-REVIEW-14][I08-T02] 平均分与数量只统计通过项，平均保留两位小数。"""
    for rating in (5, 4, 4):  # 13/3 = 4.333… → 4.33
        make_review(user, sku, rating=rating, status=Review.Status.APPROVED)
    make_review(user, sku, rating=1, status=Review.Status.PENDING)
    make_review(user, sku, rating=1, status=Review.Status.REJECTED)

    body = unwrap(api_client.get(summary_url(sku.product_id)))

    assert body == {"rating_average": "4.33", "review_count": 3}


def test_summary_without_approved_reviews(api_client, user, sku):
    """[INT-REVIEW-15][I08-T02] 没有通过评价时返回 0.00 / 0，而不是空值或 404。"""
    make_review(user, sku, rating=5, status=Review.Status.PENDING)

    response = api_client.get(summary_url(sku.product_id))

    assert response.status_code == 200
    assert unwrap(response) == {"rating_average": "0.00", "review_count": 0}


def test_public_list_paginates(api_client, user, sku):
    """[INT-REVIEW-21][I08-T02] 分页参数生效：第 2 页 10 条、total 25、倒序。"""
    first = None
    for index in range(25):
        row = make_review(
            user, sku, content=f"第{index}条", status=Review.Status.APPROVED
        )
        first = first or row

    body = unwrap(api_client.get(f"{list_url(sku.product_id)}?page=2&page_size=10"))

    assert body["page"] == 2
    assert body["page_size"] == 10
    assert body["total"] == 25
    assert len(body["items"]) == 10
    assert body["items"][0]["content"] == "第14条"  # 按提交时间倒序，第 2 页从第 15 条起
    assert body["items"][0]["id"] != str(first.pk)


def test_public_fields_are_minimal_and_masked(api_client, user, sku):
    """[INT-REVIEW-22][I08-T02] 只返回展示所需字段；用户名脱敏，不泄露订单号与用户 ID。"""
    make_review(user, sku, content="公开评价", status=Review.Status.APPROVED)

    raw = api_client.get(list_url(sku.product_id)).content.decode()
    row = json.loads(raw)["data"]["items"][0]

    assert set(row) == {
        "id",
        "rating",
        "content",
        "product_title",
        "sku_code",
        "reviewer",
        "created_at",
    }
    assert row["reviewer"] == f"{user.username[0]}**"
    row_json = json.dumps(row)
    assert user.username not in row_json
    assert "order_no" not in row_json


def test_script_content_is_returned_as_plain_text(api_client, user, sku):
    """[INT-REVIEW-23][I08-T02] 正文原样返回：不转义、不剥标签，前端按文本插值显示。"""
    content = "<script>alert('x')</script>\n第二行"
    make_review(user, sku, content=content, status=Review.Status.APPROVED)

    raw = api_client.get(list_url(sku.product_id)).content.decode()

    assert json.loads(raw)["data"]["items"][0]["content"] == content
    assert "&lt;script&gt;" not in raw  # 没有被转义成实体
    assert "<script>" in raw  # 原样出现在 JSON 字符串里


@pytest.mark.parametrize("status", [Product.Status.ARCHIVED, Product.Status.DRAFT])
def test_hidden_product_is_not_found(api_client, status):
    """[INT-REVIEW-24][I08-T02] 下架/草稿商品的评价列表与汇总都 404 NOT_FOUND。"""
    sku = make_sku(make_product(slug=f"hidden-{status}", status=status))

    for url in (list_url(sku.product_id), summary_url(sku.product_id)):
        response = api_client.get(url)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_missing_product_is_not_found(api_client):
    """[INT-REVIEW-24][I08-T02] 不存在的商品 id 同样 404，与「存在但下架」同信封。"""
    response = api_client.get(list_url(10**9))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
