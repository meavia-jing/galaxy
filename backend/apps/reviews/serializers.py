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
