"""会话服务：创建、领取与可见性判定（I09-T01）。

所有口径只在服务层写一次，视图不做业务判断：

* 创建只认本人订单；他人与不存在同 404 ``ORDER_NOT_FOUND``；
* 同一订单同时只允许一条未关闭会话，重复创建 409 ``CONVERSATION_ALREADY_OPEN``，
  并在 ``fields.conversation_id`` 带回既有会话，前端可直接跳转；
* 领取只允许客服（``role=agent``），并发靠 ``status=waiting`` 条件更新，
  只有一个调用方 ``updated == 1``；同一客服重复领取返回 ``changed=False``；
* 可读 = 发起人 / 已领取客服；管理员（``is_staff_allowed``）只读并写审计；
  其余人与不存在的会话同为 404，不泄露会话是否存在。
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.audit import record_audit
from apps.orders.models import Order
from common.exceptions import BusinessError

from .models import Conversation

OPEN_STATUSES = (Conversation.Status.WAITING, Conversation.Status.ACTIVE)
ACTION_ADMIN_VIEW = "conversation.admin_view"

ROLE_OWNER = "user"
ROLE_AGENT = "agent"
ROLE_ADMIN = "admin"


def create_conversation(user, order_no: str) -> Conversation:
    """为本人订单新建一条待领取会话。

    订单行锁让「查重 + 插入」在并发下也串行：两个标签页同时提交，第二个
    会看到第一个的未关闭会话，返回 409 而不是造出两条。
    """
    with transaction.atomic():
        order = (
            Order.objects.select_for_update()
            .filter(user=user, order_no=order_no)
            .first()
        )
        if order is None:
            # 他人订单与不存在订单同一响应。
            raise BusinessError(
                "ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND
            )
        existing = (
            Conversation.objects.filter(
                user=user, order=order, status__in=OPEN_STATUSES
            )
            .order_by("id")
            .first()
        )
        if existing is not None:
            raise BusinessError(
                "CONVERSATION_ALREADY_OPEN",
                "该订单已有进行中的会话",
                status.HTTP_409_CONFLICT,
                fields={"conversation_id": str(existing.pk)},
            )
        return Conversation.objects.create(
            user=user, order=order, status=Conversation.Status.WAITING
        )


def claim_conversation(conversation_id: int, *, agent) -> tuple[Conversation, bool]:
    """客服领取一条待领取会话；返回 ``(会话, 是否本次领取成功)``。

    条件更新是唯一判定：``filter(status=waiting).update(...)`` 影响 1 行才算领取成功。
    两个客服同时点只有一个成功，另一个拿到 409 并刷新队列；
    同一客服重复领取（双击）返回 200 且 ``changed=False``，不当作错误。
    """
    if not getattr(agent, "is_agent", False):
        raise BusinessError(
            "FORBIDDEN", "需要客服权限", status.HTTP_403_FORBIDDEN
        )

    now = timezone.now()
    updated = Conversation.objects.filter(
        pk=conversation_id, status=Conversation.Status.WAITING
    ).update(
        status=Conversation.Status.ACTIVE,
        assigned_agent=agent,
        claimed_at=now,
        updated_at=now,
    )

    row = (
        Conversation.objects.select_related("user", "order", "assigned_agent")
        .filter(pk=conversation_id)
        .first()
    )
    if row is None:
        raise BusinessError(
            "CONVERSATION_NOT_FOUND", "会话不存在", status.HTTP_404_NOT_FOUND
        )
    if updated == 1:
        row.refresh_from_db()
        return row, True
    if row.status == Conversation.Status.ACTIVE and row.assigned_agent_id == agent.pk:
        return row, False
    if row.status == Conversation.Status.ACTIVE:
        raise BusinessError(
            "CONVERSATION_ALREADY_CLAIMED",
            "该会话已被其他客服领取",
            status.HTTP_409_CONFLICT,
            fields={"assigned_agent": row.assigned_agent.display_name},
        )
    raise BusinessError(
        "CONVERSATION_NOT_CLAIMABLE",
        "该会话当前不可领取",
        status.HTTP_409_CONFLICT,
        fields={"status": row.status},
    )


def viewer_role(user, conversation: Conversation) -> str | None:
    """当前用户在这条会话里的身份；``None`` 表示不可见。"""
    if conversation.user_id == getattr(user, "pk", None):
        return ROLE_OWNER
    if (
        conversation.assigned_agent_id is not None
        and conversation.assigned_agent_id == getattr(user, "pk", None)
    ):
        return ROLE_AGENT
    if getattr(user, "is_staff_allowed", False):
        return ROLE_ADMIN
    return None


def conversation_for_read(
    user, conversation_id: int, *, request_id: str = ""
) -> tuple[Conversation, str]:
    """读取一条可见会话；管理员读取写审计，非成员与不存在同 404。"""
    row = (
        Conversation.objects.select_related("user", "order", "assigned_agent")
        .filter(pk=conversation_id)
        .first()
    )
    role = viewer_role(user, row) if row is not None else None
    if row is None or role is None:
        raise BusinessError(
            "CONVERSATION_NOT_FOUND", "会话不存在", status.HTTP_404_NOT_FOUND
        )
    if role == ROLE_ADMIN:
        # 管理员只读也留痕：动作、资源与请求 ID，不复制任何消息正文。
        record_audit(
            actor=user,
            action=ACTION_ADMIN_VIEW,
            resource_type="conversation",
            resource_id=row.pk,
            request_id=request_id,
            changes={"status": row.status, "order_no": row.order.order_no},
        )
    return row, role
