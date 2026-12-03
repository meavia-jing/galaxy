"""客服会话用例的搭建工具（只给测试用）。

会话只要求「本人订单」，不依赖订单项与支付链路；这里直接造一张订单。
"""
from __future__ import annotations

from decimal import Decimal

from apps.orders.models import Order


def make_order(user, *, status: str = Order.Status.COMPLETED, amount: str = "30.00") -> Order:
    return Order.objects.create(
        user=user,
        status=status,
        subtotal=Decimal(amount),
        payable_amount=Decimal(amount),
    )
