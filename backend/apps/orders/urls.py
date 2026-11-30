from django.urls import path

from .views import CheckoutQuoteView

urlpatterns = [
    path("checkout/quote/", CheckoutQuoteView.as_view(), name="checkout-quote"),
]
