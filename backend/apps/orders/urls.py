from django.urls import path

from .views import CheckoutOrderView, CheckoutQuoteView

urlpatterns = [
    path("checkout/quote/", CheckoutQuoteView.as_view(), name="checkout-quote"),
    path("checkout/orders/", CheckoutOrderView.as_view(), name="checkout-order"),
]
