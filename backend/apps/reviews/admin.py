"""评价后台（I08-T01）。

本批只开放只读查看：评价只能由用户提交、由审核动作迁移状态；
后台手工新增会绕开订单资格校验。通过/拒绝动作在 I08-T02 落地（含拒绝理由与审计）。
"""
from django.contrib import admin

from .models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "product_title",
        "sku_code",
        "user",
        "rating",
        "status",
        "created_at",
        "reviewed_at",
    )
    list_filter = ("status", "rating")
    search_fields = ("product_title", "sku_code", "user__username", "order__order_no")
    readonly_fields = (
        "order_item",
        "order",
        "user",
        "product",
        "product_title",
        "sku_code",
        "rating",
        "content",
        "status",
        "reject_reason",
        "reviewed_by",
        "reviewed_at",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
