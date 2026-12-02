"""优惠券后台：模板与用户券。

模板一旦发过券，关键规则字段改为只读（模型 ``save()`` 也会拒绝修改），
避免后台一次编辑让已领券用户的金额漂移。
"""
from django.contrib import admin

from .models import Coupon, CouponEvent, CouponTemplate


@admin.register(CouponTemplate)
class CouponTemplateAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "discount_amount",
        "min_spend",
        "total_quantity",
        "issued_count",
        "is_active",
        "claim_start",
        "claim_end",
        "valid_days",
    )
    list_filter = ("is_active",)
    search_fields = ("name",)
    readonly_fields = ("issued_count", "created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.issued_count > 0:
            fields.extend(CouponTemplate.KEY_RULE_FIELDS)
        return tuple(fields)


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = (
        "coupon_no",
        "template",
        "user",
        "status",
        "valid_until",
        "locked_order",
        "used_order",
        "claimed_at",
    )
    list_filter = ("status", "template")
    search_fields = ("coupon_no", "user__username", "template__name")
    readonly_fields = (
        "coupon_no",
        "template",
        "user",
        "status",
        "valid_from",
        "valid_until",
        "claimed_at",
        "locked_order",
        "locked_at",
        "used_order",
        "used_at",
    )

    def has_add_permission(self, request):
        # 券只能由领券流程产生，后台手工新增会绕开模板限量与唯一索引。
        return False


@admin.register(CouponEvent)
class CouponEventAdmin(admin.ModelAdmin):
    """领券事件只读：它是通知消费者的输入，后台不得改历史。

    也不允许删除——删掉事件等于让已经发生的领取「没有通知依据」，
    清理演示数据走 ``purge_e2e_data``，而不是在后台逐行操作。
    """

    list_display = ("id", "event_type", "coupon_no", "user", "created_at")
    list_filter = ("event_type",)
    search_fields = ("event_key", "coupon__coupon_no", "user__username")
    readonly_fields = (
        "coupon",
        "user",
        "event_key",
        "event_type",
        "payload",
        "created_at",
    )

    @admin.display(description="券号")
    def coupon_no(self, obj):
        return obj.coupon.coupon_no

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
