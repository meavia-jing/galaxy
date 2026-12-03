"""客服会话后台（I09-T01）。

后台只读：会话与消息都由用户/客服走接口产生，后台手工改状态会绕开
「订单归属、领取条件更新、只追加」这三条口径，因此只提供查看与检索。
"""
from django.contrib import admin

from .models import Conversation, ConversationRead, Message


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    can_delete = False
    fields = ("id", "sender", "sender_role", "client_message_id", "body", "created_at")
    readonly_fields = fields
    ordering = ("id",)

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "order",
        "status",
        "assigned_agent",
        "created_at",
        "claimed_at",
        "closed_at",
    )
    list_filter = ("status",)
    search_fields = ("user__username", "order__order_no", "assigned_agent__username")
    list_select_related = ("user", "order", "assigned_agent")
    inlines = (MessageInline,)
    readonly_fields = (
        "user",
        "order",
        "assigned_agent",
        "status",
        "claimed_at",
        "closed_at",
        "closed_by",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        # 只读页：保留查看权限，但不给保存入口。
        return False

    def has_view_permission(self, request, obj=None):
        return True


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("id", "conversation", "sender", "sender_role", "created_at")
    list_filter = ("sender_role",)
    search_fields = ("conversation__order__order_no", "sender__username", "body")
    list_select_related = ("conversation", "sender")
    readonly_fields = (
        "conversation",
        "sender",
        "sender_role",
        "client_message_id",
        "body",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return True


@admin.register(ConversationRead)
class ConversationReadAdmin(admin.ModelAdmin):
    list_display = ("id", "conversation", "user", "last_read_message_id", "updated_at")
    search_fields = ("conversation__order__order_no", "user__username")
    list_select_related = ("conversation", "user")
    readonly_fields = ("conversation", "user", "last_read_message_id", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return True
