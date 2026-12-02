"""订单的序列化视图数据（与 ``serializers`` 中的字段一一对应）。"""

from __future__ import annotations

from django.utils import timezone

from apps.reviews.presenters import can_review_item, item_review_payload

from .models import Order


def _item_payload(item, *, order=None, viewer=None) -> dict:
    return {
        "id": item.pk,
        "sku_id": None if item.sku_id is None else str(item.sku_id),
        "product_title": item.product_title,
        "sku_code": item.sku_code,
        "attributes": item.attributes or {},
        "unit_price": item.unit_price,
        "quantity": item.quantity,
        "line_amount": item.line_amount,
        # 评价入口与状态一律由服务端给出（I08-T03）：前端不按订单状态猜按钮。
        "review": item_review_payload(item),
        "can_review": can_review_item(item, order, viewer),
    }


def _event_payload(event) -> dict:
    # to_status 存的是 Order.status 的值，不是独立 choices，所以显示名从 Order.Status 取。
    status_labels = dict(Order.Status.choices)
    return {
        "id": event.pk,
        "event_type": event.event_type,
        "event_type_display": event.get_event_type_display(),
        "from_status": event.from_status,
        "to_status": event.to_status,
        "to_status_display": status_labels.get(event.to_status, ""),
        "source": event.source,
        "source_display": event.get_source_display(),
        "created_at": event.created_at,
    }


def allowed_actions(order: Order, viewer=None) -> list[str]:
    """当前操作者在这个订单上能做的动作，是「按钮该不该出现」的唯一口径。

    前端**不得**自己按状态猜按钮（I05-T03 的「``paid`` 后不出现取消入口」就靠这一条）：
    状态机只在这里写一份，改状态机不会漏改页面。规则与 :mod:`orders.lifecycle`
    的迁移条件严格对应：

    * ``pending_payment`` 且未过期 → ``pay`` / ``cancel``（到期后连支付按钮也不给）；
    * ``paid`` 且操作者是运营 → ``ship``；普通用户在这里**拿不到 ``cancel``**；
    * ``shipped`` 且操作者是本单用户 → ``confirm_receipt``；
    * 其余（含 ``completed`` / ``cancelled`` / ``closed``）→ 空列表。
    """
    actions: list[str] = []
    status = order.status
    if status in Order.Status.terminal():
        # 已完成 / 已取消 / 已关闭之后没有任何可用动作（按钮全隐藏）。
        return actions
    if status == Order.Status.PENDING_PAYMENT:
        if order.expires_at is None or order.expires_at > timezone.now():
            actions.extend(["pay", "cancel"])
    elif status == Order.Status.PAID:
        if bool(getattr(viewer, "is_operator", False)):
            actions.append("ship")
    elif status == Order.Status.SHIPPED:
        if viewer is not None and getattr(viewer, "id", None) == order.user_id:
            actions.append("confirm_receipt")
    return actions


def order_payload(
    order: Order,
    *,
    viewer=None,
    changed: bool = False,
    replayed: bool = False,
    stock_released: bool = False,
    with_events: bool = False,
) -> dict:
    """订单详情。``with_events`` 只在详情接口用，列表不带状态日志。

    ``viewer`` 只影响 ``allowed_actions``，不影响任何金额或状态字段。
    """
    items = [
        _item_payload(item, order=order, viewer=viewer) for item in order.items.all()
    ]
    payload = {
        "id": str(order.pk),
        "order_no": order.order_no,
        "status": order.status,
        "status_display": order.get_status_display(),
        "subtotal": order.subtotal,
        "discount_amount": order.discount_amount,
        "shipping_amount": order.shipping_amount,
        "payable_amount": order.payable_amount,
        "coupon_no": order.coupon_no,
        "coupon_title": order.coupon_title,
        "address": order.address_snapshot or None,
        "items": items,
        "created_at": order.created_at,
        "expires_at": order.expires_at,
        "paid_at": order.paid_at,
        "shipped_at": order.shipped_at,
        "completed_at": order.completed_at,
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
        "cancel_reason": order.cancel_reason,
        "allowed_actions": allowed_actions(order, viewer),
        "changed": changed,
        "replayed": replayed,
        "stock_released": stock_released,
    }
    if with_events:
        payload["events"] = [_event_payload(event) for event in order.events.all()]
    return payload


def order_summary_payload(order: Order) -> dict:
    """订单列表行：只给「一眼看得出是哪一单」的字段，快照明细走详情。"""
    items = list(order.items.all())
    return {
        "id": str(order.pk),
        "order_no": order.order_no,
        "status": order.status,
        "status_display": order.get_status_display(),
        "payable_amount": order.payable_amount,
        "item_count": sum(int(item.quantity) for item in items),
        "titles": [item.product_title for item in items[:3]],
        "created_at": order.created_at,
        "expires_at": order.expires_at,
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
    }
