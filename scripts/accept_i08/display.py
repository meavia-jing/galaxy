"""T03：订单评价入口与商品页展示（签署清单 §3 的 4 行）。"""
from __future__ import annotations

from apps.orders.models import Order
from apps.reviews.models import Review
from apps.reviews.services import ACTION_REJECT, submit_review

from .common import api, approve, approve_or_reject, code_of, make_order, make_product, make_user, operator_user, record


def _entry_checks(owner, operator) -> None:
    product, sku = make_product("t03")
    order = make_order(owner, sku, status=Order.Status.COMPLETED)
    item = order.items.first()
    detail_url = f"/api/v1/orders/{order.order_no}/"

    before_item = ((api(owner).get(detail_url).data or {}).get("items") or [{}])[0]
    submit = api(owner).post(
        f"/api/v1/orders/{order.order_no}/items/{item.pk}/reviews/",
        {"rating": 5, "content": "详情页提交"},
        format="json",
    )
    after_submit = ((api(owner).get(detail_url).data or {}).get("items") or [{}])[0]
    review = Review.objects.filter(pk=submit.data.get("id")).first()
    if review is not None:
        approve(review, operator)
    after_approve = ((api(owner).get(detail_url).data or {}).get("items") or [{}])[0]
    record(
        "T03-1 已购可提交并看到审核状态",
        before_item.get("can_review") is True
        and before_item.get("review") is None
        and after_submit.get("can_review") is False
        and (after_submit.get("review") or {}).get("status") == "pending"
        and (after_approve.get("review") or {}).get("status") == "approved",
        f"提交前 can_review={before_item.get('can_review')}；提交后 "
        f"{after_submit.get('can_review')}/{(after_submit.get('review') or {}).get('status')}；"
        f"通过后 {(after_approve.get('review') or {}).get('status_display')}",
    )

    snapshot = {}
    for state in ("pending", "approved", "rejected"):
        state_order = make_order(owner, sku, status=Order.Status.COMPLETED)
        state_item = state_order.items.first()
        row = submit_review(
            owner, state_order.order_no, state_item.pk, rating=5, content=f"{state} 行"
        )
        if state == "approved":
            approve(row, operator)
        elif state == "rejected":
            approve_or_reject(row, operator, ACTION_REJECT, "复核用拒绝")
        detail = api(owner).get(f"/api/v1/orders/{state_order.order_no}/").data or {}
        entry = (detail.get("items") or [{}])[0]
        dup = api(owner).post(
            f"/api/v1/orders/{state_order.order_no}/items/{state_item.pk}/reviews/",
            {"rating": 4, "content": "重复"},
            format="json",
        )
        snapshot[state] = (entry.get("can_review"), code_of(dup))
    record(
        "T03-2 已评订单项不再给入口",
        all(can is False and code == "REVIEW_ALREADY_EXISTS" for can, code in snapshot.values()),
        "；".join(f"{state}: can_review={can}/{code}" for state, (can, code) in snapshot.items()),
    )

    _page_checks(owner, operator)


def _page_checks(owner, operator) -> None:
    page_product, page_sku = make_product("page")
    page_order = make_order(owner, page_sku, status=Order.Status.COMPLETED, count=7)
    for index, page_item in enumerate(page_order.items.all(), start=1):
        approve(
            submit_review(
                owner, page_order.order_no, page_item.pk, rating=5, content=f"分页 {index}"
            ),
            operator,
        )
    first = api(None).get(f"/api/v1/products/{page_product.pk}/reviews/?page=1&page_size=5")
    second = api(None).get(f"/api/v1/products/{page_product.pk}/reviews/?page=2&page_size=5")
    first_data, second_data = first.data or {}, second.data or {}
    first_ids = [int(row["id"]) for row in first_data.get("items", [])]
    record(
        "T03-3 公开列表分页正确",
        len(first_data.get("items", [])) == 5
        and len(second_data.get("items", [])) == 2
        and first_data.get("total") == second_data.get("total") == 7
        and first_data.get("page") == 1
        and second_data.get("page") == 2
        and first_ids == sorted(first_ids, reverse=True),
        f"第 1 页 {len(first_data.get('items', []))} 条 / "
        f"第 2 页 {len(second_data.get('items', []))} 条，total={first_data.get('total')}，"
        f"页码={first_data.get('page')}/{second_data.get('page')}",
    )

    empty_product, empty_sku = make_product("empty")
    empty_summary = api(None).get(f"/api/v1/products/{empty_product.pk}/review-summary/").data or {}
    empty_list = api(None).get(f"/api/v1/products/{empty_product.pk}/reviews/").data or {}
    empty_order = make_order(owner, empty_sku, status=Order.Status.COMPLETED)
    submit_review(
        owner, empty_order.order_no, empty_order.items.first().pk, rating=5, content="待审内容"
    )
    still_summary = api(None).get(f"/api/v1/products/{empty_product.pk}/review-summary/").data or {}
    still_list = api(None).get(f"/api/v1/products/{empty_product.pk}/reviews/").data or {}
    record(
        "T03-4 无通过评价时为空态",
        empty_summary.get("rating_average") == "0.00"
        and empty_summary.get("review_count") == 0
        and empty_list.get("items") == []
        and empty_list.get("total") == 0
        and still_summary == empty_summary
        and still_list.get("items") == [],
        f"空商品 {empty_summary.get('rating_average')}/{empty_summary.get('review_count')}、"
        f"items={len(empty_list.get('items', []))}；补一条待审后 "
        f"{still_summary.get('rating_average')}/{still_summary.get('review_count')}、"
        f"items={len(still_list.get('items', []))}",
    )


def t03_checks(users: list) -> None:
    owner = make_user("t03")
    users.append(owner)
    _entry_checks(owner, operator_user(users))
