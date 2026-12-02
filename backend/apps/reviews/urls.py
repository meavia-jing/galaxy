"""评价路由（I08-T01）。"""
from django.urls import path

from .views import OrderItemReviewCreateView

urlpatterns = [
    path(
        "orders/<str:order_no>/items/<int:item_id>/reviews/",
        OrderItemReviewCreateView.as_view(),
        name="order-item-review-create",
    ),
]
