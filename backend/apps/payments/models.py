"""支付尝试与交易流水（I05-T01）。

一张表同时承担两件事，因此有三条硬约束：

1. **流水金额只能来自订单**：``amount`` 在服务层从 ``Order.payable_amount`` 抄写，
   请求体里的 ``amount`` 连序列化器都不声明，进不了 ``validated_data``。
2. **幂等靠唯一索引**：``(order, idempotency_key)`` 唯一；``idempotency_key`` 允许
   NULL（重复 NULL 不冲突），但支付端点强制要求幂等键，所以正常路径不会出现 NULL。
3. **一单最多一条成功流水**：MariaDB 不支持 partial index，Django 的
   ``UniqueConstraint(condition=Q(result="success"))`` 在该后端会直接报
   ``NotSupportedError``。因此改用「``unique_success_order`` 可空唯一外键」——
   只有成功流水才写这一列，NULL 可以重复，等价于「一单至多一条成功流水」。
   应用层还有订单状态机兜底（``pending_payment`` 只能迁出一次），两层叠加。
"""
from __future__ import annotations

import uuid

from django.db import models
from django.utils import timezone

from apps.orders.models import Order


def generate_attempt_no() -> str:
    """流水号：时间前缀 + 随机后缀，便于按时间检索且不可顺序猜测。"""
    return f"PAY{timezone.now():%Y%m%d%H%M%S}{uuid.uuid4().hex[:6].upper()}"


class PaymentAttempt(models.Model):
    class Result(models.TextChoices):
        SUCCESS = "success", "模拟支付成功"
        FAILED = "failed", "模拟支付失败"
        CANCELLED = "cancelled", "用户中止支付"

    attempt_no = models.CharField("流水号", max_length=32, unique=True, default=generate_attempt_no)
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="payment_attempts",
        verbose_name="订单",
    )
    result = models.CharField("模拟结果", max_length=16, choices=Result.choices)
    # 由订单读取后抄写，便于日后对账；不接受客户端传入。
    amount = models.DecimalField("流水金额", max_digits=12, decimal_places=2)
    is_mock = models.BooleanField("是否模拟支付", default=True)

    idempotency_key = models.CharField(
        "幂等键", max_length=64, null=True, blank=True, default=None
    )
    request_fingerprint = models.CharField("请求指纹", max_length=64, blank=True, default="")
    note = models.CharField("备注", max_length=120, blank=True, default="")

    # 仅成功流水写这一列；唯一约束 = 一单最多一条成功流水（见模块 docstring 第 3 条）。
    unique_success_order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="成功流水所属订单",
    )

    created_at = models.DateTimeField("发生时间", auto_now_add=True)

    class Meta:
        db_table = "payments_attempt"
        verbose_name = "支付尝试"
        verbose_name_plural = "支付尝试"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "idempotency_key"],
                name="payment_order_idempotency_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["order", "-created_at"], name="payment_order_created_idx"),
            models.Index(fields=["result", "-created_at"], name="payment_result_created_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.attempt_no}:{self.result}"

    @property
    def is_success(self) -> bool:
        return self.result == self.Result.SUCCESS
