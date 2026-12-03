"""客服会话、消息与已读游标（I09-T01）。

三条贯穿整个 I09 的约束：

1. **会话必须挂在本人订单上**：``Conversation.order`` 是必填外键（``PROTECT``），
   创建时由服务层校验归属；他人订单与不存在订单同一 404，不泄露单号是否存在。
2. **同一订单同时只允许一条未关闭会话**：MariaDB 不支持条件唯一索引，
   因此在订单行锁内判定（``select_for_update``），关闭后才允许对同一订单新建。
3. **消息只追加**：``Message`` 没有编辑/撤回入口；``(conversation, sender,
   client_message_id)`` 唯一约束兜住重发，正文按纯文本处理，不解析 HTML。

已读游标 ``ConversationRead.last_read_message_id`` 只前进、不后退，
跨会话引用由服务层拒绝（见 ``services.py``）。
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

MESSAGE_BODY_MAX_LENGTH = 2000
CLIENT_MESSAGE_ID_MAX_LENGTH = 64


class Conversation(models.Model):
    """一段用户与客服的文字会话；``order`` 是会话的业务锚点。"""

    class Status(models.TextChoices):
        WAITING = "waiting", "待领取"
        ACTIVE = "active", "处理中"
        CLOSED = "closed", "已关闭"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="conversations",
        verbose_name="发起用户",
    )
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.PROTECT,
        related_name="conversations",
        verbose_name="关联订单",
    )
    assigned_agent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_conversations",
        verbose_name="领取客服",
    )
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.WAITING
    )
    claimed_at = models.DateTimeField("领取时间", null=True, blank=True)
    closed_at = models.DateTimeField("关闭时间", null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="closed_conversations",
        verbose_name="关闭人",
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        db_table = "support_conversation"
        verbose_name = "客服会话"
        verbose_name_plural = "客服会话"
        ordering = ["-updated_at", "-id"]
        constraints = [
            # 状态与领取人必须自洽：待领取一定没有客服，处理中一定有客服。
            # 关闭可以由任意状态进入，所以 left_agent 在 closed 下不做要求。
            models.CheckConstraint(
                condition=(
                    Q(status="waiting", assigned_agent__isnull=True)
                    | Q(status="active", assigned_agent__isnull=False)
                    | Q(status="closed")
                ),
                name="conversation_status_agent_consistent",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "-updated_at"], name="conv_user_updated_idx"
            ),
            models.Index(
                fields=["status", "-updated_at"], name="conv_status_updated_idx"
            ),
            models.Index(
                fields=["assigned_agent", "-updated_at"], name="conv_agent_updated_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pk}:{self.status}"

    @property
    def is_open(self) -> bool:
        return self.status in {self.Status.WAITING, self.Status.ACTIVE}


class Message(models.Model):
    """一条会话消息；发送者与角色都是服务端写入，请求体不能覆盖。"""

    class SenderRole(models.TextChoices):
        USER = "user", "用户"
        AGENT = "agent", "客服"
        ADMIN = "admin", "管理员"

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name="会话",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="support_messages",
        verbose_name="发送者",
    )
    # 角色快照：发送者之后改角色，历史消息仍能解释「当时是谁在说」。
    sender_role = models.CharField("发送者角色", max_length=16, choices=SenderRole.choices)
    client_message_id = models.CharField(
        "客户端消息 ID", max_length=CLIENT_MESSAGE_ID_MAX_LENGTH
    )
    body = models.CharField("正文", max_length=MESSAGE_BODY_MAX_LENGTH)
    created_at = models.DateTimeField("发送时间", auto_now_add=True)

    class Meta:
        db_table = "support_message"
        verbose_name = "客服消息"
        verbose_name_plural = "客服消息"
        ordering = ["id"]
        constraints = [
            # 同一发送者在一个会话里用同一个 client_message_id 只能落一行；
            # 「同 ID 同正文返回原消息、同 ID 异正文 409」由服务层判定。
            models.UniqueConstraint(
                fields=["conversation", "sender", "client_message_id"],
                name="message_client_id_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["conversation", "id"], name="message_conv_id_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.conversation_id}:{self.pk}"


class ConversationRead(models.Model):
    """每个会话成员一条已读游标；只前进，不后退。"""

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="reads",
        verbose_name="会话",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversation_reads",
        verbose_name="成员",
    )
    last_read_message_id = models.PositiveBigIntegerField("最后已读消息 ID", default=0)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        db_table = "support_conversation_read"
        verbose_name = "会话已读游标"
        verbose_name_plural = "会话已读游标"
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["conversation", "user"], name="conv_read_user_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.conversation_id}:{self.user_id}@{self.last_read_message_id}"
