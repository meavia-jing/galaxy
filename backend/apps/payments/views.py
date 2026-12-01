"""模拟支付视图（I05-T01）。

端点只接受本人订单，且**必须**带 ``Idempotency-Key``：重复提交同一键返回同一流水，
不会产生第二条成功流水，也不会重复扣库存。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .presenters import payment_payload
from .serializers import MockPaymentRequestSerializer, PaymentAttemptSerializer
from .services import mock_payment

IDEMPOTENCY_HEADER = "Idempotency-Key"


class MockPaymentView(APIView):
    """POST /orders/<order_no>/mock-payments/ — 模拟支付成功 / 失败 / 中止。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=MockPaymentRequestSerializer,
        responses={200: PaymentAttemptSerializer, 201: PaymentAttemptSerializer},
        parameters=[
            OpenApiParameter(
                name=IDEMPOTENCY_HEADER,
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description="幂等键（必填）；同键同参重放返回原流水，同键异参返回 409 IDEMPOTENCY_CONFLICT",
            )
        ],
        summary="模拟支付：成功/失败/中止三选一，金额由订单决定，重复成功只有一个副作用",
        description=(
            "全程不发生资金交易，响应里 is_mock 恒为 true。"
            "result=success 时订单转 paid 并同时扣减 stock_total 与 stock_reserved；"
            "result=failed / cancelled 只写流水，订单仍为 pending_payment、库存不变。"
            "金额只从订单读取，请求体里的 amount 一律忽略。"
            "订单已过期会先被就地关闭并返回 409 ORDER_EXPIRED；"
            "非待支付状态返回 409 ORDER_NOT_PAYABLE；他人订单与不存在的订单同样 404。"
        ),
    )
    def post(self, request: Request, order_no: str) -> Response:
        payload = MockPaymentRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        attempt, replayed = mock_payment(
            request.user,
            order_no,
            result=payload.validated_data["result"],
            idempotency_key=request.headers.get(IDEMPOTENCY_HEADER),
            note=payload.validated_data.get("note", ""),
        )
        return Response(
            PaymentAttemptSerializer(payment_payload(attempt, replayed=replayed)).data,
            status=200 if replayed else 201,
        )
