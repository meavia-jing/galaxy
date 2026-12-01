from django.urls import path

from .views import MockPaymentView

urlpatterns = [
    path(
        "orders/<str:order_no>/mock-payments/",
        MockPaymentView.as_view(),
        name="order-mock-payment",
    ),
]
