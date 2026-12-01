from django.urls import path

from .views import MockPaymentView, PaymentRecordListView

urlpatterns = [
    path(
        "orders/<str:order_no>/mock-payments/",
        MockPaymentView.as_view(),
        name="order-mock-payment",
    ),
    path("payments/", PaymentRecordListView.as_view(), name="payment-record-list"),
]
