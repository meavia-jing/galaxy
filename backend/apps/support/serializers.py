"""客服会话接口的输入输出契约（I09-T01）。

创建请求只接受 ``order_no``：用户、状态、领取人一律由服务端推导，
客户端传 ``user_id`` / ``assigned_agent`` / ``status`` 不会生效。
"""
from rest_framework import serializers


class ConversationCreateRequestSerializer(serializers.Serializer):
    order_no = serializers.CharField(
        max_length=32,
        error_messages={
            "required": "请选择要咨询的订单",
            "blank": "请选择要咨询的订单",
            "max_length": "订单号不合法",
        },
    )


class ConversationOrderSummarySerializer(serializers.Serializer):
    """会话关联订单的脱敏摘要（无地址、无手机号、无用户 ID）。

    类名必须带 ``Conversation`` 前缀：drf-spectacular 按类名生成组件名，
    与 ``orders.serializers.OrderSummarySerializer`` 同名会触发 schema 警告。
    """

    order_no = serializers.CharField()
    status = serializers.CharField()
    status_display = serializers.CharField()
    created_at = serializers.DateTimeField()
    payable_amount = serializers.DecimalField(max_digits=12, decimal_places=2)


class ConversationSerializer(serializers.Serializer):
    id = serializers.CharField()
    status = serializers.CharField()
    status_display = serializers.CharField()
    viewer_role = serializers.CharField()
    order = ConversationOrderSummarySerializer()
    assigned_agent = serializers.CharField(allow_null=True)
    unread_count = serializers.IntegerField()
    last_message_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()
    claimed_at = serializers.DateTimeField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)


class ConversationClaimResponseSerializer(ConversationSerializer):
    """领取结果：``changed=False`` 表示同一客服重复领取，不是错误。"""

    changed = serializers.BooleanField()


class PaginatedConversationSerializer(serializers.Serializer):
    """会话列表分页信封（与 ``StandardPagination`` 输出一致）。"""

    items = ConversationSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()
