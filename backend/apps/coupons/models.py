"""优惠券模板与用户券（I06）。

两条与金额直接相关的约束：

1. **模板发券后规则冻结**：只要 ``issued_count > 0``，面额、门槛、总量、领取窗口与
   有效天数都不允许再改——否则已领券用户看到的金额会随后台一次编辑漂移。
2. **用户券只有一张状态机**：``unused -> locked -> used``，另有一条 ``unused/locked
   -> expired``。过期不按定时任务判定，而是在每次使用/释放时用服务端当前时间判定，
   避免「定时任务没跑，过期券还能用」。
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


def generate_coupon_no() -> str:
    """券号：时间前缀 + 随机后缀，便于人工按时间检索且不可顺序猜测。"""
    return f"CPN{timezone.now():%Y%m%d%H%M%S}{uuid.uuid4().hex[:6].upper()}"


class CouponTemplate(models.Model):
    """限量满减券模板；领取窗口、总量与面额由运营维护。"""

    name = models.CharField("名称", max_length=100)
    description = models.CharField("说明", max_length=200, blank=True, default="")
    discount_amount = models.DecimalField("优惠金额", max_digits=12, decimal_places=2)
    min_spend = models.DecimalField(
        "使用门槛", max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    total_quantity = models.PositiveIntegerField("发放总量", default=0)
    issued_count = models.PositiveIntegerField("已发放", default=0)
    is_active = models.BooleanField("启用", default=True)
    claim_start = models.DateTimeField("领取开始", null=True, blank=True)
    claim_end = models.DateTimeField("领取截止", null=True, blank=True)
    valid_days = models.PositiveIntegerField("领取后有效天数", default=30)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    # 已发券后不允许再改的字段（``issued_count`` 与 ``is_active`` 不在其中：
    # 前者由领券流程原子累加，后者允许运营随时暂停活动）。
    KEY_RULE_FIELDS = (
        "discount_amount",
        "min_spend",
        "total_quantity",
        "claim_start",
        "claim_end",
        "valid_days",
    )

    class Meta:
        db_table = "coupons_template"
        verbose_name = "优惠券模板"
        verbose_name_plural = "优惠券模板"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_amount__gte=0),
                name="coupon_template_discount_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(min_spend__gte=0),
                name="coupon_template_min_spend_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(issued_count__lte=F("total_quantity")),
                name="coupon_template_issued_lte_total",
            ),
            models.CheckConstraint(
                condition=Q(valid_days__gte=1),
                name="coupon_template_valid_days_positive",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def remaining(self) -> int:
        return max(int(self.total_quantity) - int(self.issued_count), 0)

    def claim_block_reason(self, now=None) -> str:
        """返回不可领取的原因；空字符串表示当前可领。"""
        moment = now or timezone.now()
        if not self.is_active:
            return "活动已停用"
        if self.claim_start is not None and moment < self.claim_start:
            return "活动尚未开始"
        if self.claim_end is not None and moment >= self.claim_end:
            return "活动已结束"
        if self.issued_count >= self.total_quantity:
            return "优惠券已领完"
        return ""

    def save(self, *args, **kwargs):
        if self.pk and self.issued_count:
            stored = (
                type(self)
                .objects.filter(pk=self.pk)
                .values(*self.KEY_RULE_FIELDS)
                .first()
            )
            if stored:
                changed = [
                    field
                    for field in self.KEY_RULE_FIELDS
                    if getattr(self, field) != stored[field]
                ]
                if changed:
                    raise ValidationError(
                        {changed[0]: "模板已发放优惠券，关键规则不可修改"}
                    )
        super().save(*args, **kwargs)


class Coupon(models.Model):
    """用户领到的一张券；``locked_order`` / ``used_order`` 由订单流程维护。"""

    class Status(models.TextChoices):
        UNUSED = "unused", "未使用"
        LOCKED = "locked", "已锁定"
        USED = "used", "已使用"
        EXPIRED = "expired", "已过期"

    coupon_no = models.CharField(
        "券号", max_length=32, unique=True, default=generate_coupon_no
    )
    template = models.ForeignKey(
        CouponTemplate,
        verbose_name="模板",
        on_delete=models.PROTECT,
        related_name="coupons",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="用户",
        on_delete=models.PROTECT,
        related_name="coupons",
    )
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.UNUSED
    )
    valid_from = models.DateTimeField("生效时间", default=timezone.now)
    valid_until = models.DateTimeField("过期时间")
    claimed_at = models.DateTimeField("领取时间", auto_now_add=True)
    locked_order = models.ForeignKey(
        "orders.Order",
        verbose_name="锁定订单",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="locked_coupons",
    )
    locked_at = models.DateTimeField("锁定时间", null=True, blank=True)
    used_order = models.ForeignKey(
        "orders.Order",
        verbose_name="核销订单",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="used_coupons",
    )
    used_at = models.DateTimeField("核销时间", null=True, blank=True)

    class Meta:
        db_table = "coupons_coupon"
        verbose_name = "优惠券"
        verbose_name_plural = "优惠券"
        ordering = ["-claimed_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "template"], name="coupon_user_template_uniq"
            ),
            models.UniqueConstraint(
                fields=["locked_order"], name="coupon_locked_order_uniq"
            ),
            models.UniqueConstraint(fields=["used_order"], name="coupon_used_order_uniq"),
            models.CheckConstraint(
                condition=Q(valid_until__gte=F("valid_from")),
                name="coupon_valid_range",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status"], name="coupon_user_status_idx"),
            models.Index(fields=["valid_until"], name="coupon_valid_until_idx"),
        ]

    def __str__(self) -> str:
        return self.coupon_no

    def is_expired(self, now=None) -> bool:
        return (now or timezone.now()) >= self.valid_until

    @property
    def display_status(self) -> str:
        """列表展示用：未使用/锁定的券到了有效期也显示「已过期」。"""
        if self.status in (self.Status.UNUSED, self.Status.LOCKED) and self.is_expired():
            return self.Status.EXPIRED
        return self.status

    @property
    def display_status_text(self) -> str:
        return dict(self.Status.choices).get(self.display_status, "")
