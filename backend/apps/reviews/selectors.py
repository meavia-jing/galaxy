"""评价公开查询（I08-T02）。

公开路径只有一个出口：**只有 ``approved`` 的评价**会出现在商品页列表与汇总里，
``pending`` / ``rejected`` 既不出现在列表，也不计入平均分与评价数。
任何新增的公开接口都必须经过本模块，禁止在视图里另写 ``Review.objects.filter(...)``。
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Avg, Count

from .models import Review

# 平均分统一保留两位小数，四舍五入；0 条时返回 0.00 而不是 None。
TWO_PLACES = Decimal("0.01")


def public_reviews(product_id: int):
    """商品公开评价：只含已通过，按提交时间倒序（沿用模型 ``ordering``）。"""
    return Review.objects.filter(
        product_id=product_id, status=Review.Status.APPROVED
    ).select_related("user")


def review_summary(product_id: int) -> dict:
    """只统计已通过项的平均分与数量；无通过评价时 ``0.00`` / ``0``。"""
    row = Review.objects.filter(
        product_id=product_id, status=Review.Status.APPROVED
    ).aggregate(total=Count("id"), average=Avg("rating"))
    total = row["total"] or 0
    if not total:
        return {"rating_average": Decimal("0.00"), "review_count": 0}
    # ``Avg`` 在整数列上返回 float，先转字符串再量化，避免二进制浮点尾数。
    average = Decimal(str(row["average"])).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    return {"rating_average": average, "review_count": total}
