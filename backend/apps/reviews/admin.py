"""评价后台（I08-T01/T02）。

评价只能由用户提交、由运营用审核动作迁移状态：

* 后台不提供手工新增/删除入口（会绕开订单资格校验）；
* 「通过」把评价公开；「拒绝」必须填写理由，理由随审计一起留痕；
* 两个动作都调用服务层 ``moderate_review()``，因此与并发、状态机、审计口径完全一致，
  后台只是多了一层确认页面，不重复实现业务判断。
"""
from django import forms
from django.contrib import admin, messages
from django.db.models import QuerySet
from django.shortcuts import redirect, render

from common.exceptions import BusinessError

from .models import REVIEW_REJECT_REASON_MAX_LENGTH, Review
from .services import ACTION_APPROVE, ACTION_REJECT, moderate_review


class RejectReviewForm(forms.Form):
    """拒绝理由：必填，长度与模型字段一致。"""

    reason = forms.CharField(
        label="拒绝理由",
        max_length=REVIEW_REJECT_REASON_MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}),
        help_text=f"最多 {REVIEW_REJECT_REASON_MAX_LENGTH} 字；会写入审计日志，不对外公开",
    )


def _error_code(exc: BusinessError) -> str:
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    return str(detail.get("error", {}).get("code", ""))


def _apply(request, queryset: QuerySet, action: str, reason: str = "") -> tuple[int, int]:
    """逐条审核；已审核过的跳过（并发下另一个运营先点了），其余错误照常抛出。"""
    done = skipped = 0
    for review in queryset:
        try:
            moderate_review(
                review,
                moderator=request.user,
                action=action,
                reason=reason,
                request_id=getattr(request, "request_id", ""),
            )
            done += 1
        except BusinessError as exc:
            if _error_code(exc) == "REVIEW_ALREADY_REVIEWED":
                skipped += 1
                continue
            raise
    return done, skipped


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
    list_select_related = ("user",)
    actions = ("approve_reviews", "reject_reviews")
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

    def has_change_permission(self, request, obj=None):
        # 与 ``moderate_review()`` 的服务层判定同一口径：非运营连列表都进不去。
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_active
            and user.is_staff
            and getattr(user, "is_operator", False)
        )

    @admin.action(
        description="通过选中的评价（在商品页公开显示）", permissions=["change"]
    )
    def approve_reviews(self, request, queryset):
        done, skipped = _apply(request, queryset, ACTION_APPROVE)
        if done:
            self.message_user(request, f"已通过 {done} 条评价，现在对外公开。", messages.SUCCESS)
        if skipped:
            self.message_user(request, f"{skipped} 条已被审核过，已跳过。", messages.WARNING)

    @admin.action(
        description="拒绝选中的评价（必须填写理由，不公开）", permissions=["change"]
    )
    def reject_reviews(self, request, queryset):
        if "apply" in request.POST:
            form = RejectReviewForm(request.POST)
            if form.is_valid():
                done, skipped = _apply(
                    request, queryset, ACTION_REJECT, form.cleaned_data["reason"]
                )
                if done:
                    self.message_user(
                        request, f"已拒绝 {done} 条评价，不会对外公开。", messages.SUCCESS
                    )
                if skipped:
                    self.message_user(
                        request, f"{skipped} 条已被审核过，已跳过。", messages.WARNING
                    )
                return redirect("admin:reviews_review_changelist")
        else:
            form = RejectReviewForm()

        pending = queryset.filter(status=Review.Status.PENDING)
        context = {
            **self.admin_site.each_context(request),
            "title": "拒绝评价",
            "opts": self.model._meta,
            "queryset": pending,
            "skipped": queryset.count() - pending.count(),
            "form": form,
            "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
            "media": self.media + form.media,
        }
        return render(request, "admin/reviews/review/reject_reviews.html", context)
