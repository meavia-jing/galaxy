"""评价路由（I08-T01/T02）。"""
from django.urls import path

from .views import (
    OrderItemReviewCreateView,
    ProductReviewListView,
    ProductReviewSummaryView,
)

urlpatterns = [
    path(
        "orders/<str:order_no>/items/<int:item_id>/reviews/",
        OrderItemReviewCreateView.as_view(),
        name="order-item-review-create",
    ),
    path(
        "products/<int:pk>/reviews/",
        ProductReviewListView.as_view(),
        name="product-review-list",
    ),
    path(
        "products/<int:pk>/review-summary/",
        ProductReviewSummaryView.as_view(),
        name="product-review-summary",
    ),
]
