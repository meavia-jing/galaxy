"""订单的序列化视图数据（与 ``serializers.OrderSerializer`` 字段一一对应）。"""

from __future__ import annotations

from .models import Order


def order_payload(order: Order, *, replayed: bool = False, stock_released: bool = False) -> dict:
    items = [
        {
            "id": item.pk,
            "sku_id": None if item.sku_id is None else str(item.sku_id),
            "product_title": item.product_title,
            "sku_code": item.sku_code,
            "attributes": item.attributes or {},
            "unit_price": item.unit_price,
            "quantity": item.quantity,
            "line_amount": item.line_amount,
        }
        for item in order.items.all()
    ]
    return {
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
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
        "cancel_reason": order.cancel_reason,
        "replayed": replayed,
        "stock_released": stock_released,
    }
