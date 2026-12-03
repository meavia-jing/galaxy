"""会话响应字段（I09-T01）。

只放「谁、关联哪一单、什么状态、有没有未读」这类摘要；消息正文与完整地址
不在会话摘要里出现。订单摘要按客服可读取的脱敏口径裁剪：单号、状态、
下单时间与应付金额，不含收货地址、手机号与用户 ID。
"""
from __future__ import annotations

from .models import Conversation


def order_summary(order) -> dict:
    return {
        "order_no": order.order_no,
        "status": order.status,
        "status_display": order.get_status_display(),
        "created_at": order.created_at,
        "payable_amount": order.payable_amount,
    }


def conversation_payload(
    conversation: Conversation,
    *,
    viewer_role: str,
    unread_count: int | None = None,
) -> dict:
    agent = conversation.assigned_agent
    if unread_count is None:
        unread_count = getattr(conversation, "unread_count", 0)
    return {
        "id": str(conversation.pk),
        "status": conversation.status,
        "status_display": conversation.get_status_display(),
        "viewer_role": viewer_role,
        "order": order_summary(conversation.order),
        "assigned_agent": agent.display_name if agent is not None else None,
        "unread_count": int(unread_count or 0),
        "last_message_at": getattr(conversation, "last_message_at", None),
        "created_at": conversation.created_at,
        "claimed_at": conversation.claimed_at,
        "closed_at": conversation.closed_at,
    }
