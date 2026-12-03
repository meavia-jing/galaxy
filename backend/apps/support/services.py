"""会话服务：创建、领取、消息写入与可见性判定（I09-T01/T02）。

所有口径只在服务层写一次，视图不做业务判断：

* 创建只认本人订单；他人与不存在同 404 ``ORDER_NOT_FOUND``；
* 同一订单同时只允许一条未关闭会话，重复创建 409 ``CONVERSATION_ALREADY_OPEN``，
  并在 ``fields.conversation_id`` 带回既有会话，前端可直接跳转；
* 领取只允许客服（``role=agent``），并发靠 ``status=waiting`` 条件更新，
  只有一个调用方 ``updated == 1``；同一客服重复领取返回 ``changed=False``；
* 消息只追加：同 ``client_message_id`` 同正文返回原消息（``created=False``）且 200，
  同 ID 异正文 409 ``CLIENT_MESSAGE_ID_CONFLICT``；已关闭会话 409
  ``CONVERSATION_CLOSED``；发送者恒为 ``request.user``，请求体不能指定；
* 可读 = 发起人 / 已领取客服；管理员（``is_staff_allowed``）只读并写审计；
  其余人与不存在的会话同为 404，不泄露会话是否存在；管理员发送 403（只读角色）。
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.audit import record_audit
from apps.orders.models import Order
from common.exceptions import BusinessError

from .models import (
    CLIENT_MESSAGE_ID_MAX_LENGTH,
    MESSAGE_BODY_MAX_LENGTH,
    Conversation,
    ConversationRead,
    Message,
)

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


def _clean_body(raw) -> str:
    """纯文本口径：统一换行、去控制字符、trim；不解析 HTML、不转义。"""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return cleaned.strip()


def _validate_body(raw) -> str:
    text = _clean_body(raw)
    if not text:
        raise BusinessError(
            "INVALID_MESSAGE_BODY",
            "消息内容不能为空",
            status.HTTP_400_BAD_REQUEST,
            fields={"body": "消息内容不能为空"},
        )
    if len(text) > MESSAGE_BODY_MAX_LENGTH:
        message = f"消息最多 {MESSAGE_BODY_MAX_LENGTH} 字"
        raise BusinessError(
            "INVALID_MESSAGE_BODY",
            message,
            status.HTTP_400_BAD_REQUEST,
            fields={"body": message},
        )
    return text


def _validate_client_message_id(raw) -> str:
    """客户端消息 ID 是去重键：必填、≤64、去掉首尾空白。"""
    value = str(raw or "").strip()
    if not value:
        raise BusinessError(
            "CLIENT_MESSAGE_ID_REQUIRED",
            "缺少客户端消息 ID",
            status.HTTP_400_BAD_REQUEST,
            fields={"client_message_id": "缺少客户端消息 ID"},
        )
    if len(value) > CLIENT_MESSAGE_ID_MAX_LENGTH:
        message = f"客户端消息 ID 最多 {CLIENT_MESSAGE_ID_MAX_LENGTH} 字符"
        raise BusinessError(
            "INVALID_CLIENT_MESSAGE_ID",
            message,
            status.HTTP_400_BAD_REQUEST,
            fields={"client_message_id": message},
        )
    return value


def post_message(
    user, conversation_id: int, *, client_message_id, body
) -> tuple[Message, bool]:
    """写入一条消息；返回 ``(消息, 是否本次新建)``。

    去重判定以 ``(conversation, sender, client_message_id)`` 为准：
    同 ID 同正文返回原消息（重发/超时重试拿到 200 且不新增行），
    同 ID 异正文 409；并发下唯一键是最终兜底，撞键后回读比较。
    """
    conversation = Conversation.objects.filter(pk=conversation_id).first()
    role = viewer_role(user, conversation) if conversation is not None else None
    if conversation is None or role is None:
        raise BusinessError(
            "CONVERSATION_NOT_FOUND", "会话不存在", status.HTTP_404_NOT_FOUND
        )
    if role == ROLE_ADMIN:
        # 管理员是只读角色：可看不可发。
        raise BusinessError(
            "FORBIDDEN", "管理员只读，不能发送消息", status.HTTP_403_FORBIDDEN
        )
    if conversation.status == Conversation.Status.CLOSED:
        raise BusinessError(
            "CONVERSATION_CLOSED",
            "会话已关闭，不能继续发送",
            status.HTTP_409_CONFLICT,
            fields={"status": conversation.status},
        )

    text = _validate_body(body)
    message_id = _validate_client_message_id(client_message_id)

    existing = Message.objects.filter(
        conversation=conversation, sender=user, client_message_id=message_id
    ).first()
    if existing is not None:
        if existing.body == text:
            return existing, False
        raise BusinessError(
            "CLIENT_MESSAGE_ID_CONFLICT",
            "同一客户端消息 ID 已用于另一条不同内容的消息",
            status.HTTP_409_CONFLICT,
            fields={"client_message_id": message_id},
        )

    try:
        with transaction.atomic():
            message = Message.objects.create(
                conversation=conversation,
                sender=user,
                sender_role=role,
                client_message_id=message_id,
                body=text,
            )
            # 会话列表按「最后消息时间 / updated_at」取最大值排序，
            # 这里不再回写 conversation 行：并发重发时多一把行锁只会引入死锁。
            return message, True
    except IntegrityError as exc:
        # 并发重发撞唯一键：回读后按「同正文返回原消息 / 异正文 409」翻译。
        existing = Message.objects.filter(
            conversation=conversation, sender=user, client_message_id=message_id
        ).first()
        if existing is not None and existing.body == text:
            return existing, False
        raise BusinessError(
            "CLIENT_MESSAGE_ID_CONFLICT",
            "同一客户端消息 ID 已用于另一条不同内容的消息",
            status.HTTP_409_CONFLICT,
            fields={"client_message_id": message_id},
        ) from exc


def advance_read_cursor(
    user, conversation_id: int, *, message_id
) -> tuple[ConversationRead, bool]:
    """把本人游标推进到 ``message_id``；返回 ``(游标, 是否本次前进)``。

    * 消息必须属于该会话，否则 400 ``INVALID_READ_CURSOR``（不能拿别的会话的
      ID 试探，否则可以通过响应差异推断其他会话的消息规模）；
    * 游标只进不退：小于当前值 409 ``CURSOR_NOT_ADVANCING``；
      等于当前值是幂等调用，返回 200 且 ``changed=False``；
    * 管理员是只读角色，没有游标，返回 403。
    """
    conversation = Conversation.objects.filter(pk=conversation_id).first()
    role = viewer_role(user, conversation) if conversation is not None else None
    if conversation is None or role is None:
        raise BusinessError(
            "CONVERSATION_NOT_FOUND", "会话不存在", status.HTTP_404_NOT_FOUND
        )
    if role == ROLE_ADMIN:
        raise BusinessError(
            "FORBIDDEN", "管理员只读，没有已读游标", status.HTTP_403_FORBIDDEN
        )

    try:
        target_id = int(message_id)
    except (TypeError, ValueError):
        raise BusinessError(
            "INVALID_READ_CURSOR",
            "message_id 必须是正整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"message_id": "message_id 必须是正整数"},
        )
    if target_id <= 0:
        raise BusinessError(
            "INVALID_READ_CURSOR",
            "message_id 必须是正整数",
            status.HTTP_400_BAD_REQUEST,
            fields={"message_id": "message_id 必须是正整数"},
        )

    if not Message.objects.filter(pk=target_id, conversation=conversation).exists():
        # 不存在与「属于别的会话」同一响应：不泄露其他会话的消息 ID 空间。
        raise BusinessError(
            "INVALID_READ_CURSOR",
            "该消息不属于此会话",
            status.HTTP_400_BAD_REQUEST,
            fields={"message_id": str(target_id)},
        )

    with transaction.atomic():
        try:
            row = ConversationRead.objects.select_for_update().get(
                conversation=conversation, user=user
            )
        except ConversationRead.DoesNotExist:
            try:
                return (
                    ConversationRead.objects.create(
                        conversation=conversation,
                        user=user,
                        last_read_message_id=target_id,
                    ),
                    True,
                )
            except IntegrityError:
                # 并发首次标记：另一个请求已建行，回读后按普通路径比较。
                row = ConversationRead.objects.select_for_update().get(
                    conversation=conversation, user=user
                )

        if target_id < row.last_read_message_id:
            raise BusinessError(
                "CURSOR_NOT_ADVANCING",
                "已读位置不能后退",
                status.HTTP_409_CONFLICT,
                fields={"last_read_message_id": row.last_read_message_id},
            )
        if target_id == row.last_read_message_id:
            return row, False
        row.last_read_message_id = target_id
        row.save(update_fields=["last_read_message_id", "updated_at"])
        return row, True


def close_conversation(user, conversation_id: int) -> tuple[Conversation, bool]:
    """关闭会话；返回 ``(会话, 是否本次关闭)``。

    发起人与已领取客服都能关闭（用户不想再聊、客服处理完都能收尾）；
    重复关闭是幂等调用，返回 200 且 ``changed=False``，不刷新 ``closed_at``，
    否则「关闭时间」会被双击改掉。管理员只读，返回 403。
    """
    conversation = Conversation.objects.filter(pk=conversation_id).first()
    role = viewer_role(user, conversation) if conversation is not None else None
    if conversation is None or role is None:
        raise BusinessError(
            "CONVERSATION_NOT_FOUND", "会话不存在", status.HTTP_404_NOT_FOUND
        )
    if role == ROLE_ADMIN:
        raise BusinessError(
            "FORBIDDEN", "管理员只读，不能关闭会话", status.HTTP_403_FORBIDDEN
        )

    now = timezone.now()
    updated = Conversation.objects.filter(
        pk=conversation.pk,
        status__in=(Conversation.Status.WAITING, Conversation.Status.ACTIVE),
    ).update(
        status=Conversation.Status.CLOSED,
        closed_at=now,
        closed_by=user,
        updated_at=now,
    )
    row = (
        Conversation.objects.select_related("user", "order", "assigned_agent")
        .filter(pk=conversation.pk)
        .first()
    )
    return row or conversation, updated == 1
