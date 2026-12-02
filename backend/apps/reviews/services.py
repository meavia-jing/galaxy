"""评价服务：提交资格校验、唯一性兜底与响应字段（I08-T01）。

口径只在服务层写一次，视图不做业务判断：

* 他人订单与不存在订单同为 404 ``ORDER_NOT_FOUND``；
* 订单项必须属于该订单，否则 404 ``ORDER_ITEM_NOT_FOUND``；
* 只有 ``completed`` 订单可评价，其余状态 409 ``ORDER_NOT_COMPLETED``；
* 同一订单项只允许一条评价，数据库唯一键兜底，撞键翻译为 409 ``REVIEW_ALREADY_EXISTS``。

正文按**纯文本**处理：不解析 HTML，``<script>`` 原样保留，由前端文本插值显示。
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from rest_framework import status

from apps.orders.models import Order, OrderItem
from common.exceptions import BusinessError

from .models import REVIEW_CONTENT_MAX_LENGTH, Review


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
