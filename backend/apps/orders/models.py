"""订单与订单项（I04-T03）。

三条设计约束：

1. **快照优先**：订单项存下单当时的标题、规格、单价，订单存收货地址副本；
   之后改商品、改地址、甚至删除 SKU 都不影响历史订单的展示与对账。
2. **库存占用账实分离**：``SKU.stock_reserved`` 是「已被订单占用但未出库」的件数，
   可用量 = ``stock_total - stock_reserved``。占用与释放都走 ``F()`` 原子加减，
   且必须持有该 SKU 的行锁（服务层 ``creation.py`` 负责），否则并发会超卖。
3. **幂等靠唯一索引**：``(user, idempotency_key)`` 唯一，``idempotency_key`` 允许
   NULL（重复 NULL 不冲突），所以「不传幂等键」的请求仍然可以多次下单。
   应用层「先查后插」只是快路径，真正兜底的是这条索引。
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from decimal import Decimal


def generate_order_no() -> str:
    """订单号：时间前缀 + 随机后缀，便于人工按时间检索且不会顺序可猜。"""
    return f"{timezone.now():%Y%m%d%H%M%S}{uuid.uuid4().hex[:6].upper()}"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "待支付"
        PAID = "paid", "已支付"
        SHIPPED = "shipped", "已发货"
        COMPLETED = "completed", "已完成"
        CANCELLED = "cancelled", "已取消"
        CLOSED = "closed", "已关闭"

        @classmethod
        def terminal(cls) -> set[str]:
            """不可再迁移的终态；``paid`` / ``shipped`` 仍在流转中。"""
            return {cls.CANCELLED, cls.CLOSED, cls.COMPLETED}

    order_no = models.CharField("订单号", max_length=32, unique=True, default=generate_order_no)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders",
        verbose_name="用户",
    )
    status = models.CharField(
        "状态", max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT
    )

    subtotal = models.DecimalField("商品小计", max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(
        "优惠金额", max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    shipping_amount = models.DecimalField(
        "运费", max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    payable_amount = models.DecimalField("应付金额", max_digits=12, decimal_places=2)

    # 优惠券快照（I06）：券可能被删除/过期，订单展示以这里为准；金额仍只有
    # ``discount_amount`` 与 ``payable_amount`` 两个字段，不另存一份折扣。
    coupon_no = models.CharField("优惠券号快照", max_length=32, blank=True, default="")
    coupon_title = models.CharField("优惠券名称快照", max_length=100, blank=True, default="")

    # 地址是快照，不是外键：地址被删除/修改都不应改变历史订单。
    address_snapshot = models.JSONField("收货地址快照", default=dict)

    idempotency_key = models.CharField(
        "幂等键", max_length=64, null=True, blank=True, default=None
    )
    request_fingerprint = models.CharField("请求指纹", max_length=64, blank=True, default="")

    expires_at = models.DateTimeField("支付截止时间", null=True, blank=True)
    paid_at = models.DateTimeField("支付时间", null=True, blank=True)
    shipped_at = models.DateTimeField("发货时间", null=True, blank=True)
    completed_at = models.DateTimeField("完成时间", null=True, blank=True)
    cancel_reason = models.CharField("取消原因", max_length=120, blank=True, default="")
    cancelled_at = models.DateTimeField("取消时间", null=True, blank=True)
    closed_at = models.DateTimeField("关闭时间", null=True, blank=True)

    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        db_table = "orders_order"
        verbose_name = "订单"
        verbose_name_plural = "订单"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "idempotency_key"], name="order_user_idempotency_uniq"
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="order_user_created_idx"),
            models.Index(fields=["status", "expires_at"], name="order_status_expires_idx"),
        ]

    def __str__(self) -> str:
        return self.order_no

    @property
    def is_open(self) -> bool:
        return self.status == self.Status.PENDING_PAYMENT


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="items", verbose_name="订单"
    )
    # SKU 被删除时置空而不是级联删行，否则历史订单会缺行、金额对不上。
    sku = models.ForeignKey(
        "catalog.SKU",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_items",
        verbose_name="SKU",
    )
    product_title = models.CharField("商品标题快照", max_length=200)
    sku_code = models.CharField("SKU 编码快照", max_length=64)
    attributes = models.JSONField("规格快照", default=dict, blank=True)
    unit_price = models.DecimalField("成交单价", max_digits=12, decimal_places=2)
    quantity = models.PositiveSmallIntegerField("数量")
    line_amount = models.DecimalField("行小计", max_digits=12, decimal_places=2)

    class Meta:
        db_table = "orders_order_item"
        verbose_name = "订单项"
        verbose_name_plural = "订单项"
        ordering = ["id"]
        indexes = [models.Index(fields=["order"], name="order_item_order_idx")]

    def __str__(self) -> str:
        return f"{self.order_id}:{self.sku_code} x{self.quantity}"


class OrderEvent(models.Model):
    """订单状态日志 / 事件基础（I04-T05）。

    三件事同时成立才算合格的事件表：

    1. **随事务落库**：写事件的地方（创建、取消、关闭）都在原事务里，订单回滚事件一起回滚，
       不会出现「订单没建成却有创建事件」；
    2. **``event_key`` 唯一**：键由「订单号 + 事件类型」确定性推导，重复执行（重试、双进程扫批）
       撞到唯一约束会整笔回滚，从库里长不出第二条同一事件；
    3. **可审计**：记下迁移前后的状态与来源（``user`` / ``system``），出问题能还原「谁在什么时候
       把单从哪个状态推到哪个状态」。

    本期只落库，不投递：真正的通知消费者（I07）直接读这张表，不需要再补消息队列。
    """

    class Type(models.TextChoices):
        CREATED = "created", "创建订单"
        PAID = "paid", "支付成功"
        SHIPPED = "shipped", "模拟发货"
        COMPLETED = "completed", "确认收货"
        CANCELLED = "cancelled", "用户取消"
        CLOSED = "closed", "超时关闭"

    class Source(models.TextChoices):
        USER = "user", "用户操作"
        OPERATOR = "operator", "运营操作"
        SYSTEM = "system", "系统任务"

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="events", verbose_name="订单"
    )
    event_key = models.CharField("事件键", max_length=96, unique=True)
    event_type = models.CharField("事件类型", max_length=20, choices=Type.choices)
    from_status = models.CharField("原状态", max_length=20, blank=True, default="")
    to_status = models.CharField("新状态", max_length=20, blank=True, default="")
    source = models.CharField(
        "来源", max_length=16, choices=Source.choices, default=Source.SYSTEM
    )
    payload = models.JSONField("附加信息", default=dict, blank=True)
    created_at = models.DateTimeField("发生时间", auto_now_add=True)

    class Meta:
        db_table = "orders_order_event"
        verbose_name = "订单事件"
        verbose_name_plural = "订单事件"
        ordering = ["id"]
        indexes = [models.Index(fields=["order", "id"], name="order_event_order_idx")]

    def __str__(self) -> str:
        return f"{self.event_key}:{self.from_status}->{self.to_status}"
