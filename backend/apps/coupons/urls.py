"""优惠券路由。"""
from django.urls import path

from .views import CouponClaimView, CouponTemplateListView, MyCouponListView

urlpatterns = [
    path("coupon-templates/", CouponTemplateListView.as_view(), name="coupon-template-list"),
    path(
        "coupon-templates/<int:pk>/claim/",
        CouponClaimView.as_view(),
        name="coupon-template-claim",
    ),
    path("coupons/", MyCouponListView.as_view(), name="coupon-list"),
]
