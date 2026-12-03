"""客服会话用例的搭建工具（只给测试用）。

会话只要求「本人订单」，不依赖订单项与支付链路；这里直接造一张订单。
"""
from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from apps.orders.models import Order
from apps.support.models import Conversation


def make_order(user, *, status: str = Order.Status.COMPLETED, amount: str = "30.00") -> Order:
    return Order.objects.create(
        user=user,
        status=status,
        subtotal=Decimal(amount),
        payable_amount=Decimal(amount),
    )


def make_conversation(
    user, *, status: str = Conversation.Status.WAITING, agent=None
) -> Conversation:
    """造一条会话；有领取客服时把 ``claimed_at`` 一并写实（状态 CHECK 要求）。"""
    return Conversation.objects.create(
        user=user,
        order=make_order(user),
        status=status,
        assigned_agent=agent,
        claimed_at=None if agent is None else timezone.now(),
    )
