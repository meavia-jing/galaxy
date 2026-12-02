"""评价在其它模块里的展示口径（I08-T03）。

订单详情要回答三件事：这条订单项评价了没有、现在是什么状态、还能不能提交。
订单模块不该知道评价的状态机细节，所以统一从这里取：

* :func:`item_review_payload` —— 本人可见的评价摘要，无评价返回 ``None``；
* :func:`can_review_item` —— 能不能提交，口径与服务层 ``submit_review()`` 一一对应
  （本人 + ``completed`` + 尚未评价），避免出现「有按钮但提交必定被拒」。

前端只消费这两个字段，**不按订单状态自己猜**入口该不该出现。
"""
from __future__ import annotations

from django.core.exceptions import ObjectDoesNotExist


def item_review_payload(item) -> dict | None:
    """订单项的评价摘要；未评价返回 ``None``（不是空对象，前端判 null 即可）。"""
    try:
        review = item.review
    except ObjectDoesNotExist:
        return None
    return {
        "id": str(review.pk),
        "status": review.status,
        "status_display": review.get_status_display(),
        "rating": review.rating,
        "content": review.content,
        "reject_reason": review.reject_reason,
        "created_at": review.created_at,
        "reviewed_at": review.reviewed_at,
    }


def can_review_item(item, order, viewer) -> bool:
    """准入条件与服务层严格一致：本人订单、已完成、该订单项还没有评价。"""
    if order is None or viewer is None:
        return False
    if getattr(viewer, "id", None) != order.user_id:
        return False

    from apps.orders.models import Order  # 局部导入：本模块是 orders 的依赖，反向不能有

    if order.status != Order.Status.COMPLETED:
        return False
    return item_review_payload(item) is None
