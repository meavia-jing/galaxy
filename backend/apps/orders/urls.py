from django.urls import path

from .views import CheckoutOrderView, CheckoutQuoteView, OrderCancelView

urlpatterns = [
    path("checkout/quote/", CheckoutQuoteView.as_view(), name="checkout-quote"),
    path("checkout/orders/", CheckoutOrderView.as_view(), name="checkout-order"),
    path("orders/<str:order_no>/cancel/", OrderCancelView.as_view(), name="order-cancel"),
]
