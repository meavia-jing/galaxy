from django.urls import path

from .views import (
    CheckoutOrderView,
    CheckoutQuoteView,
    OrderCancelView,
    OrderDetailView,
    OrderListView,
)

urlpatterns = [
    path("checkout/quote/", CheckoutQuoteView.as_view(), name="checkout-quote"),
    path("checkout/orders/", CheckoutOrderView.as_view(), name="checkout-order"),
    path("orders/", OrderListView.as_view(), name="order-list"),
    path("orders/<str:order_no>/", OrderDetailView.as_view(), name="order-detail"),
    path("orders/<str:order_no>/cancel/", OrderCancelView.as_view(), name="order-cancel"),
]
