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


class MessageCreateRequestSerializer(serializers.Serializer):
    """发送消息：只接受这两个字段。

    长度与必填校验刻意留给服务层（``INVALID_MESSAGE_BODY`` /
    ``CLIENT_MESSAGE_ID_REQUIRED``），避免 400 码在序列化器与服务层出现两套口径。
    ``sender`` / ``sender_id`` / ``role`` 即使传了也不会被读取。
    """

    client_message_id = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=False
    )
    body = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=False
    )


class MessageSerializer(serializers.Serializer):
    id = serializers.CharField()
    conversation_id = serializers.CharField()
    sender_role = serializers.CharField()
    sender_display = serializers.CharField()
    body = serializers.CharField(allow_blank=True)
    is_mine = serializers.BooleanField()
    created_at = serializers.DateTimeField()


class MessageSendResponseSerializer(MessageSerializer):
    """发送结果：``deduplicated=true`` 表示命中同一 ``client_message_id`` 的旧消息。"""

    deduplicated = serializers.BooleanField()


class MessagePageSerializer(serializers.Serializer):
    """增量拉取响应：``next_after_id`` 直接作为下一次轮询的 ``after_id``。"""

    items = MessageSerializer(many=True)
    next_after_id = serializers.CharField()
    has_more = serializers.BooleanField()


class ReadCursorRequestSerializer(serializers.Serializer):
    """标记已读：只接受 ``message_id``，游标归属由登录态决定。

    ``message_id`` 用 CharField 接住：类型/范围校验统一交给服务层，
    避免序列化器与服务层各有一套 400 码（``INVALID_REQUEST`` vs
    ``INVALID_READ_CURSOR``），前端只需认后者。
    """

    message_id = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=True
    )


class ReadCursorSerializer(serializers.Serializer):
    last_read_message_id = serializers.IntegerField()
    unread_count = serializers.IntegerField()
    changed = serializers.BooleanField()


class ConversationCloseResponseSerializer(ConversationSerializer):
    """关闭结果：``changed=False`` 表示此前已关闭，不是错误。"""

    changed = serializers.BooleanField()
