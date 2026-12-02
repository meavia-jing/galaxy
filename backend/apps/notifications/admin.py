"""站内通知后台：只读查看，不提供手工新增/删除。

通知只能由消费者产生；投递任务只能由命令推进。后台开放写操作会绕开幂等
唯一键与状态机，因此三张表一律只读。
"""
from django.contrib import admin

from .models import Notification, NotificationCutoff, NotificationOutbox


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "category", "title", "read_at", "created_at")
    list_filter = ("category",)
    search_fields = ("event_key", "user__username", "order_no", "coupon_no")
    readonly_fields = (
        "user",
        "event_key",
        "category",
        "title",
        "body",
        "link",
        "order_no",
        "coupon_no",
        "read_at",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NotificationOutbox)
class NotificationOutboxAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "source_type",
        "source_id",
        "user",
        "status",
        "attempts",
        "next_attempt_at",
        "last_error",
    )
    list_filter = ("source_type", "status")
    search_fields = ("event_key", "user__username")
    readonly_fields = (
        "source_type",
        "source_id",
        "event_key",
        "user",
        "status",
        "attempts",
        "next_attempt_at",
        "locked_at",
        "last_error",
        "is_replay",
        "created_at",
        "processed_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NotificationCutoff)
class NotificationCutoffAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "order_event_max_id",
        "coupon_event_max_id",
        "archived_order_events",
        "archived_coupon_events",
        "captured_at",
    )
    readonly_fields = (
        "order_event_max_id",
        "coupon_event_max_id",
        "archived_order_events",
        "archived_coupon_events",
        "captured_at",
        "note",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
