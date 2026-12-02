"""通知接口的输入输出契约（I07-T03）。

三条口径：

* 列表行用 ``is_read`` 布尔而不是让前端判断 ``read_at is None``；
* 未读数单独一个字段 ``unread_count``，与列表 ``is_read=false`` 同源；
* 批量已读必须显式带 ``through_id``，避免「全部已读」误标并发新通知。
"""
from rest_framework import serializers

from .models import Notification


class NotificationSerializer(serializers.Serializer):
    """单条通知：标题/正文/分类/跳转为快照，``is_read`` 由 ``read_at`` 推导。"""

    id = serializers.CharField()
    event_key = serializers.CharField()
    category = serializers.CharField()
    category_display = serializers.CharField()
    title = serializers.CharField()
    body = serializers.CharField(allow_blank=True)
    link = serializers.CharField(allow_blank=True)
    order_no = serializers.CharField(allow_blank=True)
    coupon_no = serializers.CharField(allow_blank=True)
    is_read = serializers.BooleanField()
    read_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()


class UnreadCountSerializer(serializers.Serializer):
    unread_count = serializers.IntegerField()


class MarkReadSerializer(serializers.Serializer):
    """单条已读的响应：带回通知体与最新未读数，前端不用再算。"""

    id = serializers.CharField()
    changed = serializers.BooleanField()
    unread_count = serializers.IntegerField()
    notification = NotificationSerializer()


class ReadAllRequestSerializer(serializers.Serializer):
    """批量已读请求：``through_id`` 必填，是调用方当前列表的最大 ID。"""

    through_id = serializers.IntegerField(
        min_value=1,
        error_messages={
            "required": "through_id 必填（调用方当前列表的最大 ID）",
            "min_value": "through_id 必须是正整数",
            "invalid": "through_id 必须是正整数",
        },
    )


class ReadAllResponseSerializer(serializers.Serializer):
    marked = serializers.IntegerField()
    unread_count = serializers.IntegerField()
    through_id = serializers.IntegerField()


def notification_payload(notification: Notification) -> dict:
    """通知行 → 响应字段；``is_read`` 只由 ``read_at`` 推导，不额外存列。"""
    return {
        "id": str(notification.pk),
        "event_key": notification.event_key,
        "category": notification.category,
        "category_display": dict(Notification.Category.choices).get(
            notification.category, ""
        ),
        "title": notification.title,
        "body": notification.body,
        "link": notification.link,
        "order_no": notification.order_no,
        "coupon_no": notification.coupon_no,
        "is_read": notification.read_at is not None,
        "read_at": notification.read_at,
        "created_at": notification.created_at,
    }
