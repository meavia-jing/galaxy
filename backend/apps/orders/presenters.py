"""订单的序列化视图数据（与 ``serializers`` 中的字段一一对应）。"""

from __future__ import annotations

from .models import Order


def _item_payload(item) -> dict:
    return {
        "id": item.pk,
        "sku_id": None if item.sku_id is None else str(item.sku_id),
        "product_title": item.product_title,
        "sku_code": item.sku_code,
        "attributes": item.attributes or {},
        "unit_price": item.unit_price,
        "quantity": item.quantity,
        "line_amount": item.line_amount,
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


def order_payload(
    order: Order,
    *,
    replayed: bool = False,
    stock_released: bool = False,
    with_events: bool = False,
) -> dict:
    """订单详情。``with_events`` 只在详情接口用，列表不带状态日志。"""
    items = [_item_payload(item) for item in order.items.all()]
    payload = {
        "id": str(order.pk),
        "order_no": order.order_no,
        "status": order.status,
        "status_display": order.get_status_display(),
        "subtotal": order.subtotal,
        "discount_amount": order.discount_amount,
        "shipping_amount": order.shipping_amount,
        "payable_amount": order.payable_amount,
        "address": order.address_snapshot or None,
        "items": items,
        "created_at": order.created_at,
        "expires_at": order.expires_at,
        "paid_at": order.paid_at,
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
        "cancel_reason": order.cancel_reason,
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
