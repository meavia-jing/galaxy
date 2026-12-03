"""站内通知、投递 Outbox 与发布切点（I07-T01）。

三条约束贯穿 I07：

1. **业务事务只写源事件**（``orders.OrderEvent`` / ``coupons.CouponEvent``），
   不直接写通知；通知由消费者在业务事务之外生成，因此业务回滚不会留下通知。
2. **幂等靠唯一键**：Outbox 与 Notification 的 ``event_key`` 都唯一；重复扫描、
   重复消费、进程重启都长不出第二条通知。
3. **投递状态与审计日志分离**：重试次数、下次重试时间等只在 Outbox，
   不改 ``OrderEvent`` 这张对账/审计表。

``NotificationCutoff`` 是首次上线时的发布切点：切点之前的历史源事件只归档
（保留在原表、只记录数量），不生成通知，避免上线当天集中打扰用户。
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Notification(models.Model):
    """用户收到的一条站内通知。

    ``order_no`` / ``coupon_no`` 是快照字符串而不是外键：订单或券被清理后，
    通知仍能解释「当时是哪一单 / 哪张券」，点进去则由资源接口重新鉴权。
    """

    class Category(models.TextChoices):
        ORDER = "order", "订单"
        COUPON = "coupon", "优惠券"
        SUPPORT = "support", "客服"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="用户",
    )
    event_key = models.CharField("事件键", max_length=128, unique=True)
    category = models.CharField("分类", max_length=16, choices=Category.choices)
    title = models.CharField("标题", max_length=100)
    body = models.CharField("正文", max_length=300, blank=True, default="")
    link = models.CharField("跳转地址", max_length=200, blank=True, default="")
    order_no = models.CharField("订单号快照", max_length=32, blank=True, default="")
    coupon_no = models.CharField("券号快照", max_length=32, blank=True, default="")
    read_at = models.DateTimeField("已读时间", null=True, blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        db_table = "notifications_notification"
        verbose_name = "站内通知"
        verbose_name_plural = "站内通知"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["user", "read_at", "-id"], name="notif_user_read_idx"),
            models.Index(fields=["user", "-created_at"], name="notif_user_created_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.event_key}"


class NotificationOutbox(models.Model):
    """一条源事件对应的投递任务；状态机在本表，不在源事件表。"""

    class Source(models.TextChoices):
        ORDER = "order", "订单事件"
        COUPON = "coupon", "领券事件"
        CONVERSATION = "conversation", "客服回复"

    class Status(models.TextChoices):
        PENDING = "pending", "待处理"
        PROCESSING = "processing", "处理中"
        DONE = "done", "已完成"
        FAILED = "failed", "已失败"
        SKIPPED = "skipped", "已跳过"

    source_type = models.CharField("事件来源", max_length=16, choices=Source.choices)
    source_id = models.PositiveBigIntegerField("源事件 ID")
    event_key = models.CharField("事件键", max_length=128, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_outbox",
        verbose_name="收件用户",
    )
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.PENDING
    )
    attempts = models.PositiveSmallIntegerField("已尝试次数", default=0)
    next_attempt_at = models.DateTimeField("下次处理时间", default=timezone.now)
    locked_at = models.DateTimeField("抢占时间", null=True, blank=True)
    last_error = models.CharField("最后一次错误", max_length=300, blank=True, default="")
    is_replay = models.BooleanField("人工重放", default=False)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    processed_at = models.DateTimeField("完成时间", null=True, blank=True)

    class Meta:
        db_table = "notifications_outbox"
        verbose_name = "通知投递任务"
        verbose_name_plural = "通知投递任务"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_type", "source_id"], name="notif_outbox_source_uniq"
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"], name="notif_outbox_due_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event_key}:{self.status}"


class NotificationCutoff(models.Model):
    """首次上线的发布切点；正常只有一行，由 ``notifications.0002`` 数据迁移写入。"""

    order_event_max_id = models.PositiveBigIntegerField("订单事件最大 ID", default=0)
    coupon_event_max_id = models.PositiveBigIntegerField("领券事件最大 ID", default=0)
    # I09 新增：客服回复消息的发布切点。support_message 为 I09 新表，
    # 首次写入时该列为 0，历史消息（若有）不会被补发成通知。
    message_max_id = models.PositiveBigIntegerField("客服消息最大 ID", default=0)
    archived_order_events = models.PositiveIntegerField("归档订单事件数", default=0)
    archived_coupon_events = models.PositiveIntegerField("归档领券事件数", default=0)
    captured_at = models.DateTimeField("切点时间", default=timezone.now)
    note = models.CharField("说明", max_length=200, blank=True, default="")

    class Meta:
        db_table = "notifications_cutoff"
        verbose_name = "通知发布切点"
        verbose_name_plural = "通知发布切点"
        ordering = ["pk"]

    def __str__(self) -> str:
        return f"order<={self.order_event_max_id} coupon<={self.coupon_event_max_id}"
