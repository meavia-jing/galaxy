"""T02：后台审核、公开列表与汇总（签署清单 §2 的 4 行）。"""
from __future__ import annotations

from apps.accounts.models import AuditLog
from apps.orders.models import Order
from apps.reviews.models import Review
from apps.reviews.services import ACTION_REJECT, submit_review
from common.exceptions import BusinessError

from .common import (
    SCRIPT_TEXT,
    api,
    approve,
    approve_or_reject,
    make_order,
    make_product,
    make_user,
    operator_user,
    record,
)


def _public_checks(owner, operator) -> None:
    product, sku = make_product("t02")
    order = make_order(owner, sku, status=Order.Status.COMPLETED, count=3)
    pending_item, rejected_item, approved_item = list(order.items.all())

    pending = submit_review(owner, order.order_no, pending_item.pk, rating=5, content="待审内容")
    to_reject = submit_review(owner, order.order_no, rejected_item.pk, rating=1, content="拒绝内容")
    to_approve = submit_review(
        owner, order.order_no, approved_item.pk, rating=5, content="通过内容"
    )
    approve_or_reject(to_reject, operator, ACTION_REJECT, "含联系方式")
    approve(to_approve, operator)

    listing = api(None).get(f"/api/v1/products/{product.pk}/reviews/?page=1&page_size=20")
    ids = [row["id"] for row in (listing.data or {}).get("items", [])]
    summary_data = api(None).get(f"/api/v1/products/{product.pk}/review-summary/").data or {}
    record(
        "T02-1 待审/拒绝不公开",
        listing.status_code == 200
        and ids == [str(to_approve.pk)]
        and summary_data.get("review_count") == 1
        and "含联系方式" not in str(listing.data),
        f"{listing.status_code}，公开 ids={ids}（通过={to_approve.pk}，待审={pending.pk}，"
        f"拒绝={to_reject.pk}），count={summary_data.get('review_count')}",
    )

    blocked = None
    try:
        approve_or_reject(pending, operator, ACTION_REJECT, "")
    except BusinessError as exc:
        blocked = (exc.status_code, exc.detail)
    pending.refresh_from_db()
    try:
        approve_or_reject(pending, operator, ACTION_REJECT, "与商品描述不符")
    except BusinessError as exc:
        record("T02-2 拒绝须理由并留审计", False, f"填理由后仍被拒：{exc.detail}")
        return
    pending.refresh_from_db()
    audit = AuditLog.objects.filter(
        resource_type="review", resource_id=str(pending.pk), action="review.reject"
    ).first()
    record(
        "T02-2 拒绝须理由并留审计",
        blocked is not None
        and blocked[0] == 400
        and blocked[1]["error"]["code"] == "REVIEW_REJECT_REASON_REQUIRED"
        and pending.status == Review.Status.REJECTED
        and pending.reject_reason == "与商品描述不符"
        and audit is not None
        and (audit.changes or {}).get("status", {}).get("to") == "rejected",
        f"缺理由 {blocked[0] if blocked else '-'}/"
        f"{blocked[1]['error']['code'] if blocked else '-'}；"
        f"落库 status={pending.status} 理由={pending.reject_reason}；审计 {bool(audit)} "
        f"from→to={(audit.changes or {}).get('status') if audit else '-'}",
    )

    avg_product, avg_sku = make_product("avg")
    avg_order = make_order(owner, avg_sku, status=Order.Status.COMPLETED, count=4)
    avg_items = list(avg_order.items.all())
    for item, rating in zip(avg_items[:3], [5, 4, 4]):
        approve(
            submit_review(
                owner, avg_order.order_no, item.pk, rating=rating, content=f"{rating} 星"
            ),
            operator,
        )
    before = api(None).get(f"/api/v1/products/{avg_product.pk}/review-summary/").data or {}
    submit_review(owner, avg_order.order_no, avg_items[3].pk, rating=1, content="待审不影响")
    after = api(None).get(f"/api/v1/products/{avg_product.pk}/review-summary/").data or {}
    record(
        "T02-3 平均分与数量只算通过项",
        before.get("rating_average") == "4.33"
        and before.get("review_count") == 3
        and after == before,
        f"通过 5/4/4 → {before.get('rating_average')}/{before.get('review_count')}；"
        f"再提交待审 1 星 → {after.get('rating_average')}/{after.get('review_count')}",
    )

    script_product, script_sku = make_product("script")
    script_order = make_order(owner, script_sku, status=Order.Status.COMPLETED)
    script_review = submit_review(
        owner, script_order.order_no, script_order.items.first().pk, rating=5, content=SCRIPT_TEXT
    )
    approve(script_review, operator)
    script_list = api(None).get(f"/api/v1/products/{script_product.pk}/reviews/")
    content = ((script_list.data or {}).get("items") or [{}])[0].get("content", "")
    record(
        "T02-4 恶意脚本按文本原样返回",
        content == SCRIPT_TEXT and "&lt;" not in content,
        f"原样={content == SCRIPT_TEXT}，含 HTML 转义={'&lt;' in content}，内容={content!r}",
    )


def t02_checks(users: list) -> None:
    owner = make_user("t02")
    users.append(owner)
    _public_checks(owner, operator_user(users))
