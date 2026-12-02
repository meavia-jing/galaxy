"""评价服务：提交资格、唯一性兜底、审核状态机与响应字段（I08-T01/T02）。

口径只在服务层写一次，视图不做业务判断：

* 他人订单与不存在订单同为 404 ``ORDER_NOT_FOUND``；
* 订单项必须属于该订单，否则 404 ``ORDER_ITEM_NOT_FOUND``；
* 只有 ``completed`` 订单可评价，其余状态 409 ``ORDER_NOT_COMPLETED``；
* 同一订单项只允许一条评价，数据库唯一键兜底，撞键翻译为 409 ``REVIEW_ALREADY_EXISTS``；
* 审核只有 ``pending -> approved / rejected`` 两条边，终态再审核 409 ``REVIEW_ALREADY_REVIEWED``；
  拒绝必须给理由，且每次审核都写一条 ``AuditLog``。

正文按**纯文本**处理：不解析 HTML，``<script>`` 原样保留，由前端文本插值显示。
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.audit import record_audit
from apps.orders.models import Order, OrderItem
from common.exceptions import BusinessError

from .models import (
    REVIEW_CONTENT_MAX_LENGTH,
    REVIEW_REJECT_REASON_MAX_LENGTH,
    Review,
)

ACTION_APPROVE = "approve"
ACTION_REJECT = "reject"
MODERATE_ACTIONS = {ACTION_APPROVE: Review.Status.APPROVED, ACTION_REJECT: Review.Status.REJECTED}


def _clean_text(raw) -> str:
    """统一换行并去掉控制字符；不做 HTML 解析，也不转义（前端按文本显示）。"""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return cleaned.strip()


def _validate_rating(rating) -> int:
    try:
        value = int(rating)
    except (TypeError, ValueError):
        raise BusinessError(
            "INVALID_RATING",
            "星级必须是 1 至 5 的整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"rating": "星级必须是 1 至 5 的整数"},
        )
    if not 1 <= value <= 5:
        raise BusinessError(
            "INVALID_RATING",
            "星级必须是 1 至 5 的整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"rating": "星级必须是 1 至 5 的整数"},
        )
    return value


def _validate_content(content) -> str:
    text = _clean_text(content)
    if len(text) > REVIEW_CONTENT_MAX_LENGTH:
        raise BusinessError(
            "INVALID_REVIEW_CONTENT",
            f"评价正文最多 {REVIEW_CONTENT_MAX_LENGTH} 字",
            status.HTTP_400_BAD_REQUEST,
            fields={"content": f"评价正文最多 {REVIEW_CONTENT_MAX_LENGTH} 字"},
        )
    return text


def submit_review(user, order_no: str, item_id: int, *, rating, content=""):
    """提交一条订单项评价；返回新建的 ``Review``。

    并发下「先查后插」可能都通过，真正拦住第二条的是 ``order_item`` 的一对一唯一键。
    """
    order = Order.objects.filter(user=user, order_no=order_no).first()
    if order is None:
        # 他人订单与不存在订单同一响应：不泄露单号是否存在。
        raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND)

    item = (
        OrderItem.objects.select_related("sku__product")
        .filter(pk=item_id, order=order)
        .first()
    )
    if item is None:
        raise BusinessError(
            "ORDER_ITEM_NOT_FOUND", "订单项不存在", status.HTTP_404_NOT_FOUND
        )

    if order.status != Order.Status.COMPLETED:
        raise BusinessError(
            "ORDER_NOT_COMPLETED",
            "只有已完成的订单才能评价",
            status.HTTP_409_CONFLICT,
            fields={"status": order.status},
        )

    if Review.objects.filter(order_item=item).exists():
        raise BusinessError(
            "REVIEW_ALREADY_EXISTS", "该订单项已评价", status.HTTP_409_CONFLICT
        )

    rating_value = _validate_rating(rating)
    content_value = _validate_content(content)

    product = None
    if item.sku_id is not None and item.sku is not None:
        product = item.sku.product

    try:
        with transaction.atomic():
            return Review.objects.create(
                order_item=item,
                order=order,
                user=user,
                product=product,
                product_title=item.product_title,
                sku_code=item.sku_code,
                rating=rating_value,
                content=content_value,
            )
    except IntegrityError as exc:
        # 并发提交撞唯一键：翻译成稳定业务码，而不是 500。
        raise BusinessError(
            "REVIEW_ALREADY_EXISTS", "该订单项已评价", status.HTTP_409_CONFLICT
        ) from exc


def review_payload(review: Review) -> dict:
    """评价行 → 响应字段；``reject_reason`` 只在这个本人接口返回。"""
    return {
        "id": str(review.pk),
        "order_no": review.order.order_no,
        "order_item_id": str(review.order_item_id),
        "product_id": None if review.product_id is None else str(review.product_id),
        "product_title": review.product_title,
        "sku_code": review.sku_code,
        "rating": review.rating,
        "content": review.content,
        "status": review.status,
        "status_display": review.get_status_display(),
        "reject_reason": review.reject_reason,
        "created_at": review.created_at,
        "reviewed_at": review.reviewed_at,
    }


def mask_reviewer(username: str) -> str:
    """公开列表不显示登录名全文：用户名就是登录凭据，只留首字符。"""
    name = (username or "").strip()
    if not name:
        return "匿名用户"
    return f"{name[0]}**"


def public_review_payload(review: Review) -> dict:
    """公开列表字段：不含订单号、用户 ID、拒绝理由等只对本人/运营可见的信息。"""
    return {
        "id": str(review.pk),
        "rating": review.rating,
        "content": review.content,
        "product_title": review.product_title,
        "sku_code": review.sku_code,
        "reviewer": mask_reviewer(getattr(review.user, "username", "")),
        "created_at": review.created_at,
    }


def moderate_review(
    review: Review,
    *,
    moderator,
    action: str,
    reason: str = "",
    request_id: str = "",
) -> Review:
    """通过或拒绝一条待审评价；返回更新后的行。

    并发兜底：``select_for_update()`` 加行锁、并且只在 ``status=pending`` 时更新，
    两个运营同时点、后台与脚本同时跑都只会留下第一条结论，第二条 409。
    """
    target = MODERATE_ACTIONS.get(action)
    if target is None:
        raise BusinessError(
            "INVALID_REVIEW_ACTION",
            "审核动作只能是 approve 或 reject",
            status.HTTP_400_BAD_REQUEST,
            fields={"action": "审核动作只能是 approve 或 reject"},
        )

    # 审核权限只在服务层判一次：后台的 has_change_permission 是同一口径的入口拦截，
    # 将来若加运营 API，也必须经过这里。
    if not getattr(moderator, "is_operator", False):
        raise BusinessError(
            "FORBIDDEN", "需要运营权限", status.HTTP_403_FORBIDDEN
        )

    reason_text = _clean_text(reason)
    if action == ACTION_REJECT:
        if not reason_text:
            raise BusinessError(
                "REVIEW_REJECT_REASON_REQUIRED",
                "拒绝评价必须填写理由",
                status.HTTP_400_BAD_REQUEST,
                fields={"reason": "拒绝评价必须填写理由"},
            )
        if len(reason_text) > REVIEW_REJECT_REASON_MAX_LENGTH:
            raise BusinessError(
                "INVALID_REVIEW_REJECT_REASON",
                f"拒绝理由最多 {REVIEW_REJECT_REASON_MAX_LENGTH} 字",
                status.HTTP_400_BAD_REQUEST,
                fields={"reason": f"拒绝理由最多 {REVIEW_REJECT_REASON_MAX_LENGTH} 字"},
            )
    else:
        # 通过时不保留任何拒绝理由，避免「通过」行残留上一次的文案。
        reason_text = ""

    with transaction.atomic():
        row = Review.objects.select_for_update().filter(pk=review.pk).first()
        if row is None:
            raise BusinessError(
                "REVIEW_NOT_FOUND", "评价不存在", status.HTTP_404_NOT_FOUND
            )
        if row.status != Review.Status.PENDING:
            raise BusinessError(
                "REVIEW_ALREADY_REVIEWED",
                "该评价已审核，不能重复审核",
                status.HTTP_409_CONFLICT,
                fields={"status": row.status},
            )

        from_status = row.status
        row.status = target
        row.reject_reason = reason_text
        row.reviewed_by = moderator
        row.reviewed_at = timezone.now()
        row.save(
            update_fields=[
                "status",
                "reject_reason",
                "reviewed_by",
                "reviewed_at",
                "updated_at",
            ]
        )
        # 审计只记状态迁移与理由，不复制正文（评价正文属于用户内容，不必进审计表）。
        record_audit(
            actor=moderator,
            action=f"review.{action}",
            resource_type="review",
            resource_id=row.pk,
            request_id=request_id,
            changes={
                "status": {"from": from_status, "to": row.status},
                "reject_reason": row.reject_reason,
            },
        )
    return row
