"""会话查询出口（I09-T01）。

所有列表查询都在这里收口，视图不直接拼 ``Conversation.objects.filter(...)``：

* 本人列表固定 ``user=request.user``；
* 客服队列：``waiting`` 是公共待领取池，``active`` / ``closed`` 只返回自己领取的；
* 未读数用子查询一次算出（不是每行再查一次），避免列表 N+1。
"""
from __future__ import annotations

from django.db.models import (
    Count,
    F,
    IntegerField,
    Max,
    OuterRef,
    QuerySet,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce, Greatest
from rest_framework import status

from common.exceptions import BusinessError

from .models import Conversation, ConversationRead, Message

QUEUE_STATUSES = (
    Conversation.Status.WAITING,
    Conversation.Status.ACTIVE,
    Conversation.Status.CLOSED,
)


def _unread_subquery(user):
    """本人在该会话里「他人发送且超过游标」的消息数。

    没有游标行时 ``Subquery`` 是 NULL，直接比较会让 ``id > NULL`` 恒为假、
    未读数永远 0；这里用 ``Coalesce(..., 0)`` 把「没读过」当作游标 0。
    """
    cursor = Coalesce(
        Subquery(
            ConversationRead.objects.filter(
                conversation=OuterRef("pk"), user=user
            ).values("last_read_message_id")[:1],
            output_field=IntegerField(),
        ),
        Value(0),
    )
    return (
        Message.objects.filter(conversation=OuterRef("pk"))
        .exclude(sender=user)
        .filter(id__gt=cursor)
        .order_by()
        .values("conversation")
        .annotate(total=Count("pk"))
        .values("total")
    )


def with_counts(queryset: QuerySet, user) -> QuerySet:
    """给会话行补 ``last_message_at``、``last_activity`` 与 ``unread_count``。

    排序键取「最后一条消息时间 / 会话更新时间 / 创建时间」三者的最大值，
    因此新消息、领取、关闭都会把会话顶到列表最前，且不依赖额外的写放大。
    """
    return queryset.annotate(
        last_message_at=Max("messages__created_at"),
        unread_count=Coalesce(
            Subquery(_unread_subquery(user), output_field=IntegerField()), 0
        ),
    ).annotate(
        last_activity=Greatest(
            Coalesce(Max("messages__created_at"), F("created_at")),
            F("updated_at"),
        )
    )


def conversations_for_owner(user) -> QuerySet:
    """本人发起的全部会话（含已关闭），按最近活动排序。"""
    queryset = Conversation.objects.filter(user=user).select_related(
        "order", "assigned_agent"
    )
    return with_counts(queryset, user).order_by("-last_activity", "-id")


def queue_for_agent(agent, status_value: str = Conversation.Status.WAITING) -> QuerySet:
    """客服工作台：待领取池 + 自己领取的会话。"""
    if status_value not in QUEUE_STATUSES:
        raise BusinessError(
            "INVALID_CONVERSATION_STATUS",
            "会话状态不合法",
            status.HTTP_400_BAD_REQUEST,
            fields={"status": "只能是 waiting / active / closed"},
        )
    queryset = Conversation.objects.filter(status=status_value)
    if status_value != Conversation.Status.WAITING:
        # 处理中/已关闭只给自己看，不看其他客服的会话。
        queryset = queryset.filter(assigned_agent=agent)
    queryset = queryset.select_related("user", "order", "assigned_agent")
    return with_counts(queryset, agent).order_by("-last_activity", "-id")


def open_conversation_for_order(user, order) -> Conversation | None:
    """同一订单当前未关闭的会话（创建前置检查与前端跳转共用）。"""
    return (
        Conversation.objects.filter(
            user=user,
            order=order,
            status__in=(Conversation.Status.WAITING, Conversation.Status.ACTIVE),
        )
        .order_by("id")
        .first()
    )


MESSAGE_PAGE_DEFAULT = 50
MESSAGE_PAGE_MAX = 100


def parse_after_id(raw) -> int:
    """``after_id`` 只接受非负整数；缺省 0 表示从头拉。"""
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise BusinessError(
            "INVALID_REQUEST",
            "after_id 必须是非负整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"after_id": "after_id 必须是非负整数"},
        )
    if value < 0:
        raise BusinessError(
            "INVALID_REQUEST",
            "after_id 必须是非负整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"after_id": "after_id 必须是非负整数"},
        )
    return value


def parse_limit(raw) -> int:
    """``limit`` 默认 50、上限 100；非数字直接 400，避免静默降级。"""
    if raw is None or str(raw).strip() == "":
        return MESSAGE_PAGE_DEFAULT
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise BusinessError(
            "INVALID_REQUEST",
            "limit 必须是正整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"limit": "limit 必须是正整数"},
        )
    if value <= 0:
        raise BusinessError(
            "INVALID_REQUEST",
            "limit 必须是正整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"limit": "limit 必须是正整数"},
        )
    return min(value, MESSAGE_PAGE_MAX)


def messages_after(conversation, *, after_id: int = 0, limit: int = MESSAGE_PAGE_DEFAULT):
    """按 ``id`` 升序增量拉取；多取一行判断 ``has_more``，不用页码。"""
    rows = list(
        Message.objects.filter(conversation=conversation, id__gt=after_id)
        .select_related("sender")
        .order_by("id")[: limit + 1]
    )
    has_more = len(rows) > limit
    return rows[:limit], has_more


def unread_count_for(conversation_id: int, user) -> int:
    """单条会话的未读数（与列表口径一致：他人发送且 id 超过本人游标）。"""
    cursor = Coalesce(
        Subquery(
            ConversationRead.objects.filter(
                conversation_id=conversation_id, user=user
            ).values("last_read_message_id")[:1],
            output_field=IntegerField(),
        ),
        Value(0),
    )
    return (
        Message.objects.filter(conversation_id=conversation_id)
        .exclude(sender=user)
        .filter(id__gt=cursor)
        .count()
    )
