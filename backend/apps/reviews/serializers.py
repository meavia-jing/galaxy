"""评价接口的输入输出契约（I08-T01）。

请求只接受 ``rating`` 与 ``content``：商品、订单与用户一律由路径和登录态推导，
客户端传 ``user_id`` / ``order_item_id`` / ``product_id`` 不会生效。
"""
from rest_framework import serializers

from .models import REVIEW_CONTENT_MAX_LENGTH


class ReviewCreateRequestSerializer(serializers.Serializer):
    rating = serializers.IntegerField(
        min_value=1,
        max_value=5,
        error_messages={
            "required": "请选择 1 至 5 星",
            "min_value": "星级必须是 1 至 5 的整数",
            "max_value": "星级必须是 1 至 5 的整数",
            "invalid": "星级必须是 1 至 5 的整数",
        },
    )
    content = serializers.CharField(
        max_length=REVIEW_CONTENT_MAX_LENGTH,
        allow_blank=True,
        required=False,
        default="",
        error_messages={
            "max_length": f"评价正文最多 {REVIEW_CONTENT_MAX_LENGTH} 字",
        },
    )


class ReviewSerializer(serializers.Serializer):
    """提交后的评价：状态与拒绝理由都返回，供订单页显示审核进度。"""

    id = serializers.CharField()
    order_no = serializers.CharField()
    order_item_id = serializers.CharField()
    product_id = serializers.CharField(allow_null=True)
    product_title = serializers.CharField()
    sku_code = serializers.CharField()
    rating = serializers.IntegerField()
    content = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    status_display = serializers.CharField()
    reject_reason = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    reviewed_at = serializers.DateTimeField(allow_null=True)


class PublicReviewSerializer(serializers.Serializer):
    """商品页公开评价：**不返回**订单号、用户 ID、拒绝理由与审核人等内部字段。

    ``content`` 按纯文本原样输出（不做 HTML 转义或标签解析），前端用文本插值显示，
    因此 ``<script>`` 只会显示成文字。
    """

    id = serializers.CharField()
    rating = serializers.IntegerField()
    content = serializers.CharField(allow_blank=True)
    product_title = serializers.CharField()
    sku_code = serializers.CharField()
    reviewer = serializers.CharField()
    created_at = serializers.DateTimeField()


class ReviewSummarySerializer(serializers.Serializer):
    """商品评价汇总：只统计已通过项。"""

    rating_average = serializers.DecimalField(max_digits=3, decimal_places=2)
    review_count = serializers.IntegerField()


class PaginatedPublicReviewSerializer(serializers.Serializer):
    """公开评价列表的分页信封（与 ``StandardPagination`` 输出一致）。"""

    items = PublicReviewSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()
