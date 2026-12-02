"""用户评价（I08-T01）。

三条与资格、唯一性和审核相关的约束：

1. **评价对象是订单项**：一条 ``OrderItem`` 最多一条评价，由一对一唯一约束兜底。
   应用层「先查后插」只是快路径，并发提交真正靠数据库唯一键拦住。
2. **资格只看订单本身**：只有 ``order.user`` 的 ``completed`` 订单项可评价；
   他人订单与不存在的订单同样 404，未支付/未完成一律 409，不靠前端隐藏入口。
3. **审核状态机只有一条**：``pending -> approved`` / ``pending -> rejected``；
   两条边都只允许运营触发，终态不可再迁，拒绝必须带理由。
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

REVIEW_CONTENT_MAX_LENGTH = 1000
REVIEW_REJECT_REASON_MAX_LENGTH = 200


class Review(models.Model):
    """一条订单项评价；``product`` 用于公开列表聚合，快照字段用于历史展示。"""

    class Status(models.TextChoices):
        PENDING = "pending", "待审核"
        APPROVED = "approved", "已通过"
        REJECTED = "rejected", "已拒绝"

    order_item = models.OneToOneField(
        "orders.OrderItem",
        on_delete=models.CASCADE,
        related_name="review",
        verbose_name="订单项",
    )
    # 冗余订单外键：公开列表要按订单归属做权限兜底，订单详情要一次取出本人评价。
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="订单",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="用户",
    )
    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviews",
        verbose_name="商品",
    )
    # 快照：商品/SKU 之后改名或删除，评价仍能解释「当时买的是什么」。
    product_title = models.CharField("商品标题快照", max_length=200)
    sku_code = models.CharField("SKU 编码快照", max_length=64)
    rating = models.PositiveSmallIntegerField("星级")
    content = models.CharField(
        "评价正文", max_length=REVIEW_CONTENT_MAX_LENGTH, blank=True, default=""
    )
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.PENDING
    )
    reject_reason = models.CharField(
        "拒绝理由", max_length=REVIEW_REJECT_REASON_MAX_LENGTH, blank=True, default=""
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_reviews",
        verbose_name="审核人",
    )
    reviewed_at = models.DateTimeField("审核时间", null=True, blank=True)
    created_at = models.DateTimeField("提交时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        db_table = "reviews_review"
        verbose_name = "用户评价"
        verbose_name_plural = "用户评价"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="review_rating_between_1_and_5",
            ),
        ]
        indexes = [
            models.Index(
                fields=["product", "status", "-created_at"],
                name="review_product_status_idx",
            ),
            models.Index(fields=["user", "-created_at"], name="review_user_created_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.order_id}:{self.sku_code}:{self.rating}"

    @property
    def is_public(self) -> bool:
        return self.status == self.Status.APPROVED
